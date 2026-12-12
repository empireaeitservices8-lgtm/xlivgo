import logging
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)

_firebase_app = None
_firestore_client = None


def _resolve_credentials_path():
    configured = getattr(settings, 'FIREBASE_CREDENTIALS_PATH', None)
    candidates = []
    if configured:
        candidates.append(Path(configured))
    base = Path(settings.BASE_DIR)
    candidates.extend([
        base / 'firebase_service_account.json',
        base / 'firebase_user.json',
        base / 'firebase_driver.json',
    ])
    for path in candidates:
        if path.exists():
            return path
    return None


def get_firebase_app():
    global _firebase_app
    if getattr(settings, 'DISABLE_FIREBASE', False):
        return None
    if _firebase_app is not None:
        return _firebase_app

    try:
        import firebase_admin
        from firebase_admin import credentials
    except ImportError:
        logger.warning('firebase-admin is not installed; skipping Firebase initialization.')
        return None

    if firebase_admin._apps:
        _firebase_app = firebase_admin.get_app()
        return _firebase_app

    cred_path = _resolve_credentials_path()
    if not cred_path:
        logger.warning('Firebase service account JSON not found.')
        return None

    try:
        cred = credentials.Certificate(str(cred_path))
        _firebase_app = firebase_admin.initialize_app(cred)
        return _firebase_app
    except Exception as exc:
        logger.error('Failed to initialize Firebase: %s', exc)
        return None


def get_firestore_client():
    global _firestore_client
    if _firestore_client is not None:
        return _firestore_client
    if not get_firebase_app():
        return None
    try:
        from firebase_admin import firestore
        _firestore_client = firestore.client()
        return _firestore_client
    except Exception as exc:
        logger.error('Failed to initialize Firestore: %s', exc)
        return None


def send_push_notification(token: str, title: str, body: str, data: dict = None) -> bool:
    if not token or not get_firebase_app():
        return False
    try:
        from firebase_admin import messaging
        str_data = {str(k): str(v) for k, v in (data or {}).items()}
        msg = messaging.Message(
            notification=messaging.Notification(title=title, body=body),
            data=str_data,
            token=token,
        )
        messaging.send(msg)
        return True
    except Exception as exc:
        logger.warning('FCM push failed: %s', exc)
        return False


def send_multicast_push(tokens: list, title: str, body: str, data: dict = None) -> int:
    clean_tokens = [t for t in tokens if t]
    if not clean_tokens or not get_firebase_app():
        return 0
    try:
        from firebase_admin import messaging
        str_data = {str(k): str(v) for k, v in (data or {}).items()}
        msg = messaging.MulticastMessage(
            notification=messaging.Notification(title=title, body=body),
            data=str_data,
            tokens=clean_tokens[:500],
        )
        resp = messaging.send_each_for_multicast(msg)
        return resp.success_count
    except Exception as exc:
        logger.warning('FCM multicast push failed: %s', exc)
        return 0


def sync_ride_to_firestore(ride) -> bool:
    db = get_firestore_client()
    if not db:
        return False
    try:
        doc_data = {
            'id': ride.id,
            'user_id': ride.user_id,
            'driver_id': ride.driver_id,
            'driver_name': ride.driver.full_name if ride.driver else None,
            'driver_plate': ride.driver.plate_number if ride.driver else None,
            'vehicle_category': ride.vehicle_category.name if ride.vehicle_category else None,
            'pickup_address': ride.pickup_address,
            'pickup_lat': float(ride.pickup_lat),
            'pickup_lng': float(ride.pickup_lng),
            'dropoff_address': ride.dropoff_address,
            'dropoff_lat': float(ride.dropoff_lat),
            'dropoff_lng': float(ride.dropoff_lng),
            'status': ride.status,
            'total_fare': str(ride.total_fare),
            'ride_pin': ride.ride_pin,
            'payment_method_type': ride.payment_method_type,
            'payment_status': ride.payment_status,
        }
        db.collection('rides').document(str(ride.id)).set(doc_data, merge=True)
        return True
    except Exception as exc:
        logger.warning('Firestore ride sync failed: %s', exc)
        return False


def sync_driver_location_to_firestore(driver) -> bool:
    db = get_firestore_client()
    if not db:
        return False
    try:
        doc_data = {
            'id': driver.id,
            'full_name': driver.full_name,
            'vehicle_category': driver.vehicle_category.name if driver.vehicle_category else None,
            'plate_number': driver.plate_number,
            'is_online': driver.is_online,
            'is_available': driver.is_available,
            'latitude': float(driver.current_lat),
            'longitude': float(driver.current_lng),
            'heading': float(driver.heading),
        }
        db.collection('drivers').document(str(driver.id)).set(doc_data, merge=True)
        return True
    except Exception as exc:
        logger.warning('Firestore driver sync failed: %s', exc)
        return False


def sync_ride_message_to_firestore(ride_message) -> bool:
    db = get_firestore_client()
    if not db:
        return False
    try:
        doc_data = {
            'id': ride_message.id,
            'ride_id': ride_message.ride_id,
            'sender': ride_message.sender,
            'message': ride_message.message,
            'is_seen': ride_message.is_seen,
            'created_at': ride_message.created_at.isoformat(),
        }
        (
            db.collection('rides')
            .document(str(ride_message.ride_id))
            .collection('messages')
            .document(str(ride_message.id))
            .set(doc_data)
        )
        return True
    except Exception as exc:
        logger.warning('Firestore ride message sync failed: %s', exc)
        return False

