import hmac
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

from django.conf import settings
from rest_framework import permissions


INTERNAL_HEADER_NAME = 'X-Internal-Service-Key'


class InternalServicePermission(permissions.BasePermission):
    """Validates server-to-server shared secret from environment variables."""

    message = 'Invalid or missing internal service credentials.'

    def has_permission(self, request, view):
        expected = getattr(settings, 'INTERNAL_SERVICE_SECRET', '') or ''
        provided = request.headers.get(INTERNAL_HEADER_NAME, '') or ''
        if not expected or not provided:
            return False
        return hmac.compare_digest(provided.encode('utf-8'), expected.encode('utf-8'))


def is_remote_driver_backend_enabled() -> bool:
    base_url = getattr(settings, 'DRIVER_BACKEND_URL', '') or ''
    secret = getattr(settings, 'INTERNAL_SERVICE_SECRET', '') or ''
    return bool(base_url and secret)


class DriverBackendError(Exception):
    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class RemoteObject:
    """Attribute wrapper so existing Django dashboard templates work unchanged."""

    def __init__(self, data: dict):
        for k, v in data.items():
            setattr(self, k, v)


def wrap_remote_driver(d: dict) -> RemoteObject:
    cat = RemoteObject(d['vehicle_category']) if d.get('vehicle_category') else None
    photo = RemoteObject({'url': d['profile_photo_url']}) if d.get('profile_photo_url') else None
    return RemoteObject(
        {
            'id': d['id'],
            'full_name': d.get('full_name') or '',
            'phone_number': d.get('phone_number') or '',
            'email': d.get('email') or '',
            'city': d.get('city') or '',
            'vehicle_category': cat,
            'vehicle_type': d.get('vehicle_type') or 'car',
            'get_vehicle_type_display': d.get('vehicle_type_display') or 'Car',
            'vehicle_model': d.get('vehicle_model') or '',
            'vehicle_year': d.get('vehicle_year'),
            'vehicle_color': d.get('vehicle_color') or 'White',
            'plate_number': d.get('plate_number') or '',
            'seats': d.get('seats') or '4',
            'onboarding_step': d.get('onboarding_step', 1),
            'approval_status': d.get('approval_status') or 'pending',
            'get_approval_status_display': d.get('approval_status_display') or 'Pending',
            'documents_verified': bool(d.get('documents_verified', False)),
            'background_check_completed': bool(d.get('background_check_completed', False)),
            'vehicle_inspection_status': d.get('vehicle_inspection_status') or 'pending',
            'rating': d.get('rating'),
            'actual_rating': d.get('rating'),
            'wallet_balance': d.get('wallet_balance') or '0.00',
            'is_online': bool(d.get('is_online', False)),
            'is_available': bool(d.get('is_available', True)),
            'profile_photo': photo,
        }
    )


def wrap_remote_document(doc: dict) -> RemoteObject:
    valid_till_val = None
    if doc.get('valid_till'):
        try:
            valid_till_val = date.fromisoformat(doc['valid_till'])
        except ValueError:
            valid_till_val = None
    doc_file = (
        RemoteObject({'url': doc['document_file_url']})
        if doc.get('document_file_url')
        else None
    )
    return RemoteObject(
        {
            'id': doc['id'],
            'doc_type': doc.get('doc_type') or '',
            'get_doc_type_display': doc.get('doc_type_display') or doc.get('doc_type') or '',
            'document_file': doc_file,
            'valid_till': valid_till_val,
            'status': doc.get('status') or 'uploaded',
            'get_status_display': doc.get('status_display') or 'Uploaded',
            'rejection_reason': doc.get('rejection_reason') or '',
        }
    )


def wrap_remote_bank_account(b: dict) -> RemoteObject:
    return RemoteObject(
        {
            'id': b['id'],
            'masked_account': b.get('masked_account') or b.get('bank_name') or '',
            'account_holder_name': b.get('account_holder_name') or '',
            'bank_name': b.get('bank_name') or '',
            'ifsc_code': b.get('ifsc_code') or '',
            'upi_id': b.get('upi_id') or '',
            'is_primary': bool(b.get('is_primary', False)),
        }
    )


def wrap_remote_payout(p: dict) -> RemoteObject:
    return RemoteObject(
        {
            'id': p['id'],
            'payout_type': p.get('payout_type') or 'instant',
            'get_payout_type_display': p.get('payout_type_display') or 'Instant cash out',
            'amount': p.get('amount') or '0.00',
            'status': p.get('status') or 'pending',
            'get_status_display': p.get('status_display') or 'Pending',
        }
    )


class DriverBackendClient:
    """Server-to-server HTTP client from Account 2 (Admin) to Account 1 (Driver Backend)."""

    def __init__(self, base_url: str | None = None, secret: str | None = None, timeout: int = 15):
        self.base_url = (base_url if base_url is not None else settings.DRIVER_BACKEND_URL).rstrip('/')
        self.secret = secret if secret is not None else settings.INTERNAL_SERVICE_SECRET
        self.timeout = timeout

    def _request(self, method: str, path: str, payload: dict | None = None, params: dict | None = None) -> dict:
        if not self.base_url or not self.secret:
            raise DriverBackendError('Driver backend integration is not configured.', status_code=500)

        url = f'{self.base_url}{path}'
        if params:
            clean_params = {k: v for k, v in params.items() if v not in (None, '')}
            if clean_params:
                url = f'{url}?{urllib.parse.urlencode(clean_params)}'

        headers = {
            INTERNAL_HEADER_NAME: self.secret,
            'Accept': 'application/json',
        }
        body_bytes = None
        if payload is not None:
            body_bytes = json.dumps(payload).encode('utf-8')
            headers['Content-Type'] = 'application/json'

        req = urllib.request.Request(url=url, data=body_bytes, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode('utf-8')
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            detail = f'Driver backend returned HTTP {exc.code}.'
            try:
                err_body = exc.read().decode('utf-8')
                parsed = json.loads(err_body)
                if isinstance(parsed, dict) and parsed.get('detail'):
                    detail = str(parsed['detail'])
            except Exception:
                pass
            raise DriverBackendError(detail, status_code=exc.code) from exc
        except urllib.error.URLError as exc:
            raise DriverBackendError(f'Unable to reach Driver Backend: {exc.reason}', status_code=502) from exc

    def list_drivers(self, status_filter: str = 'all', q: str = '') -> dict:
        return self._request(
            'GET',
            '/api/driver/internal/drivers/',
            params={'status': status_filter, 'q': q},
        )

    def create_driver(self, payload: dict) -> dict:
        return self._request('POST', '/api/driver/internal/drivers/', payload=payload)

    def get_driver_detail(self, pk: int) -> dict:
        return self._request('GET', f'/api/driver/internal/drivers/{pk}/')

    def approve_driver(self, pk: int) -> dict:
        return self._request('POST', f'/api/driver/internal/drivers/{pk}/approve/', payload={})

    def reject_driver(self, pk: int, rejection_reason: str = '') -> dict:
        return self._request(
            'POST',
            f'/api/driver/internal/drivers/{pk}/reject/',
            payload={'rejection_reason': rejection_reason},
        )

    def update_driver_status(self, pk: int, is_online: bool | None = None) -> dict:
        payload = {} if is_online is None else {'is_online': bool(is_online)}
        return self._request('POST', f'/api/driver/internal/drivers/{pk}/status/', payload=payload)

    def update_driver_verification(self, pk: int, payload: dict) -> dict:
        return self._request('POST', f'/api/driver/internal/drivers/{pk}/verification/', payload=payload)

