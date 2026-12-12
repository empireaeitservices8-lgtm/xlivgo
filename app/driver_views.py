import random
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import permissions, status
from rest_framework.authtoken.models import Token
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from .driver_serializers import (
    DriverBankAccountSerializer,
    DriverCashOutSerializer,
    DriverDocumentSerializer,
    DriverIncentiveSerializer,
    DriverPayoutSerializer,
    DriverPersonalDetailsSerializer,
    DriverProfileSerializer,
    DriverRideSerializer,
    DriverStartRideSerializer,
    DriverStatusUpdateSerializer,
    DriverVehicleDetailsSerializer,
)
from .models import (
    Driver,
    DriverBankAccount,
    DriverDocument,
    DriverIncentive,
    DriverPayout,
    EmergencyContact,
    Notification,
    OTPVerification,
    Ride,
    RideMessage,
    SupportTicket,
    User,
    VehicleCategory,
)
from .serializers import (
    NotificationSerializer,
    RideActivityListSerializer,
    RideSerializer,
    SendOTPSerializer,
    SocialLoginSerializer,
    VerifyOTPSerializer,
)
from .firebase_service import (
    send_push_notification,
    sync_driver_location_to_firestore,
    sync_ride_message_to_firestore,
    sync_ride_to_firestore,
)
from .internal_sync import InternalServicePermission
from .utils import estimate_ride_fare, get_driver_actual_rating, haversine_km


def get_driver_for_user(user):
    driver = getattr(user, 'driver_profile', None)
    if not driver and user.phone_number:
        driver = Driver.objects.filter(phone_number=user.phone_number).first()
        if driver and not driver.user:
            driver.user = user
            driver.save(update_fields=['user'])
    return driver


def require_driver(user):
    driver = get_driver_for_user(user)
    if not driver:
        driver = Driver.objects.create(
            user=user,
            full_name=user.full_name,
            country_code=user.country_code,
            phone_number=user.phone_number or f'drv_{user.id}',
            email=user.email,
        )
    return driver


# -------------------------
# 1. DRIVER AUTH (SINGLE NON-EXPIRING TOKEN)
# -------------------------


class DriverSendOTPView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = SendOTPSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        phone_number = serializer.validated_data['phone_number']

        otp_code = f'{random.randint(1000, 9999)}'
        OTPVerification.objects.create(
            phone_number=phone_number,
            otp_code=otp_code,
            expires_at=timezone.now() + timedelta(minutes=5),
        )

        payload = {
            'message': f'4-digit verification code sent to {phone_number}',
            'phone_number': phone_number,
            'resend_in_seconds': 30,
        }
        if settings.DEBUG:
            payload['debug_otp'] = otp_code
        return Response(payload)


class DriverVerifyOTPView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = VerifyOTPSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        phone_number = serializer.validated_data['phone_number']
        otp_code = serializer.validated_data['otp_code']

        otp_record = OTPVerification.objects.filter(
            phone_number=phone_number,
            is_verified=False,
        ).first()

        if not otp_record or otp_record.otp_code != otp_code:
            return Response({'detail': 'Invalid verification code.'}, status=status.HTTP_400_BAD_REQUEST)
        if otp_record.is_expired():
            return Response({'detail': 'Verification code expired.'}, status=status.HTTP_400_BAD_REQUEST)

        otp_record.is_verified = True
        otp_record.save(update_fields=['is_verified'])

        user, _ = User.objects.get_or_create(
            phone_number=phone_number,
            defaults={
                'username': f'driver_{phone_number}',
                'is_phone_verified': True,
                'auth_provider': 'phone',
            },
        )
        driver, created = Driver.objects.get_or_create(
            phone_number=phone_number,
            defaults={
                'user': user,
                'full_name': '',
                'email': '',
                'onboarding_step': 1,
                'approval_status': 'pending',
            },
        )
        if not driver.user:
            driver.user = user
            driver.save(update_fields=['user'])

        fcm_token = serializer.validated_data.get('fcm_token', '').strip()
        if fcm_token:
            driver.fcm_token = fcm_token
            driver.save(update_fields=['fcm_token'])
            user.fcm_token = fcm_token
            user.save(update_fields=['fcm_token'])

        token, _ = Token.objects.get_or_create(user=user)
        is_new_driver = created or driver.onboarding_step < 4 or not driver.full_name

        if is_new_driver:
            driver_data = {
                'id': driver.id,
                'phone_number': driver.phone_number,
                'onboarding_step': driver.onboarding_step,
                'approval_status': driver.approval_status,
            }
            msg = 'OTP verified. Please complete registration.'
            next_step = 'register'
        else:
            driver_data = {
                'id': driver.id,
                'phone_number': driver.phone_number,
                'full_name': driver.full_name,
                'email': driver.email,
                'city': driver.city,
                'profile_photo': driver.profile_photo.url if driver.profile_photo else None,
                'onboarding_step': driver.onboarding_step,
                'approval_status': driver.approval_status,
            }
            msg = 'Login successful.'
            next_step = 'login'

        return Response(
            {
                'message': msg,
                'is_new_driver': is_new_driver,
                'next_step': next_step,
                'token': token.key,
                'driver': driver_data,
            }
        )


class DriverGoogleLoginView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = SocialLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data['email'].lower()
        first_name = serializer.validated_data['first_name']
        last_name = serializer.validated_data['last_name']

        user = User.objects.filter(email__iexact=email).first()
        if not user:
            base = f"drv_{email.split('@')[0]}"
            username = base
            idx = 1
            while User.objects.filter(username=username).exists():
                username = f'{base}_{idx}'
                idx += 1
            user = User.objects.create(
                username=username,
                email=email,
                first_name=first_name,
                last_name=last_name,
                auth_provider='google',
                accepted_terms=True,
            )

        driver = getattr(user, 'driver_profile', None)
        created = False
        if not driver:
            driver = Driver.objects.create(
                user=user,
                full_name=f'{first_name} {last_name}'.strip() or user.username,
                phone_number=f'g_{user.id}',
                email=email,
                onboarding_step=1,
                approval_status='pending',
            )
            created = True

        fcm_token = serializer.validated_data.get('fcm_token', '').strip()
        if fcm_token:
            driver.fcm_token = fcm_token
            driver.save(update_fields=['fcm_token'])
            user.fcm_token = fcm_token
            user.save(update_fields=['fcm_token'])

        token, _ = Token.objects.get_or_create(user=user)
        return Response(
            {
                'message': 'Signed in with Google.',
                'is_new_driver': created or driver.onboarding_step < 4,
                'token': token.key,
                'driver': DriverProfileSerializer(driver).data,
            }
        )


class DriverLogoutView(APIView):
    def post(self, request):
        driver = get_driver_for_user(request.user)
        if driver:
            changed = []
            if driver.is_online:
                driver.is_online = False
                changed.append('is_online')
            if driver.fcm_token:
                driver.fcm_token = ''
                changed.append('fcm_token')
            if changed:
                driver.save(update_fields=changed)
                sync_driver_location_to_firestore(driver)
        Token.objects.filter(user=request.user).delete()
        return Response({'message': 'Logged out successfully.'})


class DriverSaveFCMTokenView(APIView):
    def post(self, request):
        driver = require_driver(request.user)
        fcm_token = str(request.data.get('fcm_token', '')).strip()
        if not fcm_token:
            return Response({'detail': 'fcm_token is required.'}, status=status.HTTP_400_BAD_REQUEST)
        driver.fcm_token = fcm_token
        driver.save(update_fields=['fcm_token'])
        return Response({'message': 'Driver FCM token saved.', 'fcm_token': fcm_token})


# -------------------------
# 2. ONBOARDING (STEPS 1-4 + APPROVAL STATUS)
# -------------------------


class DriverOnboardingPersonalView(APIView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def post(self, request):
        driver = require_driver(request.user)
        data = request.data.copy()
        if 'referral_code_used' not in data and 'referral_code' in data:
            data['referral_code_used'] = data['referral_code']
        serializer = DriverPersonalDetailsSerializer(driver, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        driver = serializer.save(onboarding_step=max(driver.onboarding_step, 2))
        photo_url = request.build_absolute_uri(driver.profile_photo.url) if driver.profile_photo else None
        return Response(
            {
                'message': 'Personal details saved.',
                'driver': {
                    'id': driver.id,
                    'full_name': driver.full_name,
                    'phone_number': driver.phone_number,
                    'email': driver.email,
                    'city': driver.city,
                    'referral_code_used': driver.referral_code_used,
                    'profile_photo': photo_url,
                    'onboarding_step': driver.onboarding_step,
                    'approval_status': driver.approval_status,
                },
            }
        )


class DriverDocumentsView(APIView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    DOC_TYPE_ALIASES = {
        'driving_licence': 'driving_licence',
        'driving_license': 'driving_licence',
        'licence': 'driving_licence',
        'license': 'driving_licence',
        'dl': 'driving_licence',
        'vehicle_rc': 'vehicle_rc',
        'rc': 'vehicle_rc',
        'vehicle_insurance': 'vehicle_insurance',
        'insurance': 'vehicle_insurance',
        'aadhaar_id': 'aadhaar_id',
        'aadhaar': 'aadhaar_id',
        'aadhar': 'aadhaar_id',
        'id_proof': 'aadhaar_id',
        'profile_photo': 'profile_photo',
        'photo': 'profile_photo',
    }

    def get(self, request):
        driver = require_driver(request.user)
        existing = {d.doc_type: d for d in driver.documents.all()}
        checklist = []
        for doc_type, label in DriverDocument.DOC_TYPE_CHOICES:
            if doc_type in existing:
                checklist.append(DriverDocumentSerializer(existing[doc_type], context={'request': request}).data)
            else:
                checklist.append(
                    {
                        'id': None,
                        'doc_type': doc_type,
                        'doc_type_label': label,
                        'document_file': None,
                        'valid_till': None,
                        'status': 'required',
                        'rejection_reason': '',
                        'uploaded_at': None,
                    }
                )
        return Response({'documents': checklist})

    def post(self, request):
        driver = require_driver(request.user)
        raw_type = str(request.data.get('doc_type', '')).strip().lower().replace(' ', '_').replace('/', '_')
        doc_type = self.DOC_TYPE_ALIASES.get(raw_type, raw_type)
        valid_types = [c[0] for c in DriverDocument.DOC_TYPE_CHOICES]
        if doc_type not in valid_types:
            return Response(
                {
                    'detail': f'Invalid document type "{raw_type}". Allowed values: {", ".join(valid_types)}'
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        data = {}
        data['doc_type'] = doc_type
        valid_till = request.data.get('valid_till')
        if valid_till not in (None, ''):
            data['valid_till'] = valid_till
        if 'document_file' in request.FILES:
            data['document_file'] = request.FILES['document_file']

        doc, _ = DriverDocument.objects.get_or_create(driver=driver, doc_type=doc_type)
        serializer = DriverDocumentSerializer(doc, data=data, partial=True, context={'request': request})
        serializer.is_valid(raise_exception=True)
        doc = serializer.save(status='uploaded', rejection_reason='')

        if driver.onboarding_step < 3:
            driver.onboarding_step = 3
            driver.save(update_fields=['onboarding_step'])

        return Response(
            {
                'message': f'{doc.get_doc_type_display()} uploaded.',
                'document': DriverDocumentSerializer(doc, context={'request': request}).data,
            },
            status=status.HTTP_201_CREATED,
        )


class DriverOnboardingVehicleView(APIView):
    def post(self, request):
        driver = require_driver(request.user)
        serializer = DriverVehicleDetailsSerializer(driver, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)

        vtype = serializer.validated_data.get('vehicle_type', driver.vehicle_type)
        category = serializer.validated_data.get('vehicle_category')
        if not category:
            slug_map = {'car': 'go', 'auto': 'auto', 'bike': 'bike'}
            category = VehicleCategory.objects.filter(slug=slug_map.get(vtype, 'go')).first()

        driver = serializer.save(
            vehicle_category=category,
            onboarding_step=max(driver.onboarding_step, 4),
        )
        return Response(
            {
                'message': 'Vehicle details saved.',
                'vehicle': {
                    'vehicle_type': driver.vehicle_type,
                    'vehicle_category': driver.vehicle_category_id,
                    'vehicle_category_name': driver.vehicle_category.name if driver.vehicle_category else '',
                    'vehicle_model': driver.vehicle_model,
                    'vehicle_year': driver.vehicle_year,
                    'vehicle_color': driver.vehicle_color,
                    'plate_number': driver.plate_number,
                    'seats': driver.seats,
                    'onboarding_step': driver.onboarding_step,
                },
            }
        )


class DriverBankAccountView(APIView):
    def get(self, request):
        driver = require_driver(request.user)
        accounts = driver.bank_accounts.all()
        return Response(DriverBankAccountSerializer(accounts, many=True).data)

    def post(self, request):
        driver = require_driver(request.user)
        serializer = DriverBankAccountSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        is_primary = serializer.validated_data.get('is_primary', True)
        if is_primary:
            driver.bank_accounts.update(is_primary=False)
        account = serializer.save(driver=driver, is_primary=is_primary)

        if driver.approval_status == 'pending':
            driver.approval_status = 'under_review'
        driver.onboarding_step = 4
        driver.save(update_fields=['approval_status', 'onboarding_step'])

        return Response(
            {
                'message': 'Bank details saved and application submitted for review.',
                'bank_account': DriverBankAccountSerializer(account).data,
                'approval_status': driver.approval_status,
            },
            status=status.HTTP_201_CREATED,
        )


class DriverApprovalStatusView(APIView):
    def get(self, request):
        driver = require_driver(request.user)
        return Response(
            {
                'approval_status': driver.approval_status,
                'documents_verified': driver.documents_verified,
                'background_check_completed': driver.background_check_completed,
                'vehicle_inspection_status': driver.vehicle_inspection_status,
                'vehicle_inspection_date': driver.vehicle_inspection_date,
                'signup_bonus': {
                    'title': 'Sign-up bonus unlocked',
                    'description': 'Earn ₹1,000 after your first 20 trips',
                    'target_trips': 20,
                    'completed_trips': driver.total_trips,
                    'bonus_amount': '1000.00',
                },
            }
        )


# -------------------------
# 3. HOME, STATUS & LIVE RIDES
# -------------------------


class DriverHomeView(APIView):
    def get(self, request):
        driver = require_driver(request.user)
        if driver.approval_status != 'approved':
            return Response(
                {
                    'detail': 'Your account must be approved by admin before accessing driver home.',
                    'approval_status': driver.approval_status,
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        today = timezone.localdate()
        today_rides = Ride.objects.filter(
            driver=driver, status='completed', completed_at__date=today
        )
        today_earnings = today_rides.aggregate(total=Sum('total_fare'))['total'] or Decimal('0.00')
        trips_today = today_rides.count()
        active_ride = Ride.objects.filter(
            driver=driver, status__in=['accepted', 'arriving', 'in_progress']
        ).select_related('vehicle_category', 'user', 'promo_offer').first()
        unread_inbox = Notification.objects.filter(user=request.user, is_read=False).count()
        pending_requests_count = Ride.objects.filter(status='searching').count()
        surge_zones = [
            {
                'area_name': 'City Mall',
                'multiplier': '1.4',
                'demand_level': 'high',
                'latitude': '11.262500',
                'longitude': '75.778200',
                'radius_meters': 900,
            },
            {
                'area_name': 'Tech Park',
                'multiplier': '1.2',
                'demand_level': 'medium',
                'latitude': '11.254000',
                'longitude': '75.786500',
                'radius_meters': 750,
            },
        ]

        actual_rating = get_driver_actual_rating(driver)
        home_payload = {
            'is_online': driver.is_online,
            'today_earnings': str(today_earnings),
            'trips_today': trips_today,
            'online_hours_today': str(driver.online_hours_today),
            'unread_inbox_count': unread_inbox,
            'pending_requests_count': pending_requests_count,
            'demand_banner': 'High demand near City Mall · 1.4x',
            'surge_zones': surge_zones,
            'active_ride': DriverRideSerializer(active_ride).data if active_ride else None,
        }
        if actual_rating is not None:
            home_payload['rating'] = actual_rating
        return Response(home_payload)


class DriverSurgeZonesView(APIView):
    def get(self, request):
        zones = [
            {
                'id': 1,
                'area_name': 'City Mall',
                'multiplier': '1.4',
                'demand_level': 'high',
                'latitude': '11.262500',
                'longitude': '75.778200',
                'radius_meters': 900,
                'banner_text': 'High demand near City Mall · 1.4x',
            },
            {
                'id': 2,
                'area_name': 'Tech Park',
                'multiplier': '1.2',
                'demand_level': 'medium',
                'latitude': '11.254000',
                'longitude': '75.786500',
                'radius_meters': 750,
                'banner_text': 'Moderate demand near Tech Park · 1.2x',
            },
        ]
        return Response({'top_banner': zones[0]['banner_text'], 'zones': zones})


class DriverStatusToggleView(APIView):
    def post(self, request):
        driver = require_driver(request.user)
        serializer = DriverStatusUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        if data['is_online'] and driver.approval_status != 'approved':
            return Response(
                {'detail': 'Your account must be approved by admin before going online.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        driver.is_online = data['is_online']
        driver.is_available = data['is_online']
        if 'latitude' in data:
            driver.current_lat = data['latitude']
        if 'longitude' in data:
            driver.current_lng = data['longitude']
        if 'heading' in data:
            driver.heading = data['heading']
        driver.save()
        sync_driver_location_to_firestore(driver)

        return Response(
            {
                'message': "You're online" if driver.is_online else "You're offline",
                'is_online': driver.is_online,
                'current_lat': driver.current_lat,
                'current_lng': driver.current_lng,
            }
        )


class DriverCreateRideRequestView(APIView):
    def post(self, request):
        category_id = request.data.get('vehicle_category_id')
        if category_id:
            category = get_object_or_404(VehicleCategory, id=category_id, is_active=True)
        else:
            category = VehicleCategory.objects.filter(is_active=True).first()
            if not category:
                return Response({'detail': 'No active vehicle category found.'}, status=status.HTTP_400_BAD_REQUEST)

        pickup_address = request.data.get('pickup_address', 'Central Mall')
        pickup_lat = Decimal(str(request.data.get('pickup_lat', '9.974200')))
        pickup_lng = Decimal(str(request.data.get('pickup_lng', '76.283600')))
        dropoff_address = request.data.get('dropoff_address', 'Tech Park')
        dropoff_lat = Decimal(str(request.data.get('dropoff_lat', '10.010400')))
        dropoff_lng = Decimal(str(request.data.get('dropoff_lng', '76.361900')))
        payment_method_type = request.data.get('payment_method_type', 'wallet')

        rider = User.objects.filter(username='alex_morgan').first() or request.user
        distance_km = haversine_km(pickup_lat, pickup_lng, dropoff_lat, dropoff_lng)
        duration_min = max(int(float(distance_km) * 3), 5)
        base_fare, discount_amount, total_fare = estimate_ride_fare(category, distance_km, duration_min)

        ride = Ride.objects.create(
            user=rider,
            driver=None,
            vehicle_category=category,
            pickup_address=pickup_address,
            pickup_lat=pickup_lat,
            pickup_lng=pickup_lng,
            dropoff_address=dropoff_address,
            dropoff_lat=dropoff_lat,
            dropoff_lng=dropoff_lng,
            status='searching',
            distance_km=distance_km,
            duration_min=duration_min,
            base_fare=base_fare,
            discount_amount=discount_amount,
            total_fare=total_fare,
            payment_method_type=payment_method_type,
        )
        return Response(DriverRideSerializer(ride).data, status=status.HTTP_201_CREATED)


class DriverRideRequestsView(APIView):
    def get(self, request):
        driver = require_driver(request.user)
        if driver.approval_status != 'approved':
            return Response(
                {
                    'detail': 'Your account must be approved by admin before receiving ride requests.',
                    'approval_status': driver.approval_status,
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        if not driver.is_online or not driver.is_available:
            return Response([])
        all_searching = Ride.objects.filter(status='searching', driver__isnull=True).select_related(
            'vehicle_category', 'user'
        )
        if driver.vehicle_category:
            matched = all_searching.filter(vehicle_category=driver.vehicle_category)
            if matched.exists():
                return Response(DriverRideSerializer(matched[:15], many=True).data)
        return Response(DriverRideSerializer(all_searching[:15], many=True).data)


class DriverAcceptRideView(APIView):
    @transaction.atomic
    def post(self, request, pk):
        driver = require_driver(request.user)
        if driver.approval_status != 'approved':
            return Response(
                {
                    'detail': 'Your account must be approved by admin before accepting rides.',
                    'approval_status': driver.approval_status,
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        if not driver.is_online:
            return Response(
                {'detail': 'You must be online to accept a ride.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not driver.is_available:
            return Response(
                {'detail': 'You already have an active ride.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        ride = Ride.objects.select_for_update().filter(pk=pk).first()
        if not ride:
            return Response({'detail': 'Ride not found.'}, status=status.HTTP_404_NOT_FOUND)
        if ride.status != 'searching' or ride.driver_id is not None:
            return Response(
                {'detail': 'This ride was already accepted by another driver.'},
                status=status.HTTP_409_CONFLICT,
            )

        ride.driver = driver
        ride.status = 'accepted'
        ride.save(update_fields=['driver', 'status', 'updated_at'])
        driver.is_available = False
        driver.save(update_fields=['is_available'])
        sync_ride_to_firestore(ride)
        sync_driver_location_to_firestore(driver)
        send_push_notification(
            ride.user.fcm_token,
            title='Driver Accepted!',
            body=f'{driver.full_name} ({driver.plate_number or ""}) is on the way. PIN: {ride.ride_pin}',
            data={'ride_id': ride.id, 'status': 'accepted'},
        )
        return Response(DriverRideSerializer(ride).data)


class DriverArrivedPickupView(APIView):
    def post(self, request, pk):
        driver = require_driver(request.user)
        ride = get_object_or_404(Ride, pk=pk, driver=driver, status='accepted')
        ride.status = 'arriving'
        ride.save(update_fields=['status', 'updated_at'])
        sync_ride_to_firestore(ride)
        send_push_notification(
            ride.user.fcm_token,
            title='Driver Arrived',
            body=f'{driver.full_name} has arrived at {ride.pickup_address}. Share PIN {ride.ride_pin} to start.',
            data={'ride_id': ride.id, 'status': 'arriving'},
        )
        return Response(DriverRideSerializer(ride).data)


class DriverCancelRideView(APIView):
    @transaction.atomic
    def post(self, request, pk):
        driver = require_driver(request.user)
        ride = get_object_or_404(Ride, pk=pk, driver=driver)
        if ride.status in ('completed', 'cancelled'):
            return Response(
                {'detail': f'Cannot cancel a ride that is already {ride.status}.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        reason = str(request.data.get('reason', 'Cancelled by driver')).strip() or 'Cancelled by driver'
        ride.status = 'cancelled'
        ride.cancellation_reason = reason
        ride.save(update_fields=['status', 'cancellation_reason', 'updated_at'])

        driver.is_available = driver.is_online
        driver.save(update_fields=['is_available'])
        sync_ride_to_firestore(ride)
        sync_driver_location_to_firestore(driver)
        send_push_notification(
            ride.user.fcm_token,
            title='Ride Cancelled',
            body='Your driver had to cancel the ride. Please request another ride.',
            data={'ride_id': ride.id, 'status': 'cancelled'},
        )
        return Response(DriverRideSerializer(ride).data)


class DriverStartRideView(APIView):
    def post(self, request, pk):
        driver = require_driver(request.user)
        ride = get_object_or_404(Ride, pk=pk, driver=driver, status__in=['accepted', 'arriving'])
        serializer = DriverStartRideSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if serializer.validated_data['ride_pin'] != ride.ride_pin:
            return Response({'detail': 'Invalid rider PIN.'}, status=status.HTTP_400_BAD_REQUEST)
        ride.status = 'in_progress'
        ride.started_at = timezone.now()
        ride.save(update_fields=['status', 'started_at', 'updated_at'])
        sync_ride_to_firestore(ride)
        send_push_notification(
            ride.user.fcm_token,
            title='Trip Started',
            body=f'Your ride to {ride.dropoff_address} has started.',
            data={'ride_id': ride.id, 'status': 'in_progress'},
        )
        return Response(DriverRideSerializer(ride).data)


class DriverCompleteRideView(APIView):
    def _build_payment_summary(self, ride, driver):
        total = ride.total_fare.quantize(Decimal('0.01'))
        booking_fee = Decimal('10.00') if total >= Decimal('30.00') else Decimal('0.00')
        taxes_gst = (total * Decimal('0.0833')).quantize(Decimal('0.01'))
        trip_fare = max(total - booking_fee - taxes_gst, Decimal('0.00')).quantize(Decimal('0.01'))
        commission = (total * Decimal('0.15')).quantize(Decimal('0.01'))
        your_earnings = max(total - commission, Decimal('0.00')).quantize(Decimal('0.01'))
        return {
            'message': 'Trip completed and fare added to your wallet.',
            'ride_id': ride.id,
            'status': ride.status,
            'route': f'{ride.pickup_address} to {ride.dropoff_address}',
            'total_fare': str(total),
            'fare_breakdown': {
                'trip_fare': str(trip_fare),
                'booking_fee': str(booking_fee),
                'taxes_gst': str(taxes_gst),
                'commission': str(commission),
                'your_earnings': str(your_earnings),
            },
            'payment_method': ride.get_payment_method_type_display(),
            'rider_name': ride.user.full_name or ride.user.phone_number or ride.user.username,
            'wallet_balance': str(driver.wallet_balance),
        }

    @transaction.atomic
    def post(self, request, pk):
        driver = require_driver(request.user)
        ride = get_object_or_404(Ride.objects.select_related('user'), pk=pk, driver=driver)
        if ride.status == 'completed':
            return Response(self._build_payment_summary(ride, driver))

        ride.status = 'completed'
        ride.completed_at = timezone.now()
        ride.payment_status = 'paid'
        ride.save(update_fields=['status', 'completed_at', 'payment_status', 'updated_at'])

        commission = (ride.total_fare * Decimal('0.15')).quantize(Decimal('0.01'))
        driver_earning = max(ride.total_fare - commission, Decimal('0.00')).quantize(Decimal('0.01'))

        driver.total_trips += 1
        driver.wallet_balance += driver_earning
        driver.is_available = driver.is_online
        driver.save(update_fields=['total_trips', 'wallet_balance', 'is_available'])
        sync_ride_to_firestore(ride)
        sync_driver_location_to_firestore(driver)
        send_push_notification(
            ride.user.fcm_token,
            title='Trip Completed',
            body=f'Total fare: ₹{ride.total_fare}. Thanks for riding with XlivGo!',
            data={'ride_id': ride.id, 'status': 'completed'},
        )

        return Response(self._build_payment_summary(ride, driver))


class DriverRateRiderView(APIView):
    @transaction.atomic
    def post(self, request, pk):
        from django.db.models import Avg
        from .utils import format_rating_value

        driver = require_driver(request.user)
        ride = get_object_or_404(Ride.objects.select_related('user'), pk=pk, driver=driver)

        raw_rating = request.data.get('rating')
        try:
            rating_val = int(raw_rating)
        except (TypeError, ValueError):
            return Response(
                {'detail': 'rating must be an integer between 1 and 5.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if rating_val < 1 or rating_val > 5:
            return Response(
                {'detail': 'rating must be between 1 and 5.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_tags = request.data.get('tags', [])
        if isinstance(raw_tags, list):
            tags_list = [str(t).strip() for t in raw_tags if str(t).strip()]
        elif isinstance(raw_tags, str):
            tags_list = [t.strip() for t in raw_tags.split(',') if t.strip()]
        else:
            tags_list = []

        feedback = str(request.data.get('feedback', '')).strip()

        ride.driver_rating_given = rating_val
        ride.driver_tags = ', '.join(tags_list)
        ride.driver_feedback = feedback
        ride.save(update_fields=['driver_rating_given', 'driver_tags', 'driver_feedback', 'updated_at'])

        avg = Ride.objects.filter(
            user=ride.user, driver_rating_given__isnull=False
        ).aggregate(avg=Avg('driver_rating_given'))['avg']
        rider_rating_str = format_rating_value(avg)
        if avg is not None:
            ride.user.rating = Decimal(str(avg)).quantize(Decimal('0.01'))
            ride.user.save(update_fields=['rating'])

        payload = {
            'message': 'Thanks for rating your rider!',
            'ride_id': ride.id,
            'rating': ride.driver_rating_given,
            'rider_rating': rider_rating_str,
        }
        if tags_list:
            payload['tags'] = tags_list
        if feedback:
            payload['feedback'] = feedback
        return Response(payload)


class DriverRideMessagesView(APIView):
    QUICK_REPLIES = ['On my way', 'Reached pickup', 'Waiting near gate']

    def _fmt(self, msg):
        return {
            'id': msg.id,
            'sender': msg.sender,
            'message': msg.message,
            'is_seen': msg.is_seen,
            'time': timezone.localtime(msg.created_at).strftime('%I:%M %p').lstrip('0'),
        }

    def get(self, request, pk):
        driver = require_driver(request.user)
        ride = get_object_or_404(Ride.objects.select_related('user'), pk=pk, driver=driver)
        RideMessage.objects.filter(ride=ride, sender='user', is_seen=False).update(is_seen=True)
        msgs = RideMessage.objects.filter(ride=ride)
        return Response(
            {
                'ride_id': ride.id,
                'rider': {
                    'name': ride.user.full_name,
                    'phone_number': ride.user.phone_number,
                },
                'quick_replies': self.QUICK_REPLIES,
                'messages': [self._fmt(m) for m in msgs],
            }
        )

    def post(self, request, pk):
        driver = require_driver(request.user)
        ride = get_object_or_404(Ride.objects.select_related('user'), pk=pk, driver=driver)
        text = str(request.data.get('message', '')).strip()
        if not text:
            return Response({'detail': 'message is required.'}, status=status.HTTP_400_BAD_REQUEST)

        msg = RideMessage.objects.create(ride=ride, sender='driver', message=text)
        sync_ride_message_to_firestore(msg)
        if ride.user.fcm_token:
            send_push_notification(
                ride.user.fcm_token,
                title=f'Message from {driver.full_name or "Driver"}',
                body=text,
                data={'ride_id': ride.id, 'type': 'ride_chat'},
            )
        return Response(self._fmt(msg), status=status.HTTP_201_CREATED)


# -------------------------
# 4. EARNINGS, INCENTIVES, WALLET, INBOX & PROFILE
# -------------------------


class DriverEarningsView(APIView):
    def get(self, request):
        driver = require_driver(request.user)
        period = request.query_params.get('period', 'week').lower()
        now = timezone.now()
        if period == 'day':
            since = now.replace(hour=0, minute=0, second=0, microsecond=0)
        elif period == 'month':
            since = now - timedelta(days=30)
        else:
            since = now - timedelta(days=7)

        rides = Ride.objects.filter(
            driver=driver, status='completed', completed_at__gte=since
        ).select_related('vehicle_category')
        total_earnings = rides.aggregate(total=Sum('total_fare'))['total'] or Decimal('0.00')
        cash_total = (
            rides.filter(payment_method_type='cash').aggregate(total=Sum('total_fare'))['total']
            or Decimal('0.00')
        )
        online_total = total_earnings - cash_total

        day_names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
        daily_map = {d: Decimal('0.00') for d in day_names}
        for r in rides:
            if r.completed_at:
                daily_map[day_names[r.completed_at.weekday()]] += r.total_fare

        return Response(
            {
                'period': period,
                'total_earnings': str(total_earnings),
                'trips_count': rides.count(),
                'online_hours': str(driver.online_hours_today),
                'tips': str(driver.tips_total),
                'cash_earnings': str(cash_total),
                'online_earnings': str(online_total),
                'daily_breakdown': [{'day': k, 'amount': str(v)} for k, v in daily_map.items()],
                'recent_trips': RideActivityListSerializer(rides[:15], many=True).data,
            }
        )


class DriverIncentivesView(APIView):
    def get(self, request):
        driver = require_driver(request.user)
        incentives = DriverIncentive.objects.filter(is_active=True)
        quests = incentives.filter(incentive_type='weekly_quest')
        peak_hours = incentives.filter(incentive_type__in=['peak_hour', 'streak'])

        since = timezone.now() - timedelta(days=7)
        weekly_trips = Ride.objects.filter(
            driver=driver, status='completed', completed_at__gte=since
        ).count()

        quest_list = []
        for q in quests:
            item = DriverIncentiveSerializer(q).data
            item['completed_trips'] = min(weekly_trips, q.target_trips)
            quest_list.append(item)

        return Response(
            {
                'weekly_quests': quest_list,
                'peak_hours': DriverIncentiveSerializer(peak_hours, many=True).data,
            }
        )


class DriverWalletView(APIView):
    def get(self, request):
        driver = require_driver(request.user)
        primary_bank = driver.bank_accounts.filter(is_primary=True).first() or driver.bank_accounts.first()
        payouts = driver.payouts.all()[:20]
        return Response(
            {
                'available_balance': str(driver.wallet_balance),
                'currency': 'INR',
                'auto_payout_day': 'Monday',
                'bank_account': DriverBankAccountSerializer(primary_bank).data if primary_bank else None,
                'recent_payouts': DriverPayoutSerializer(payouts, many=True).data,
            }
        )


class DriverCashOutView(APIView):
    @transaction.atomic
    def post(self, request):
        driver = require_driver(request.user)
        serializer = DriverCashOutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        amount = serializer.validated_data['amount']

        if amount > driver.wallet_balance:
            return Response(
                {'detail': 'Insufficient wallet balance for cash out.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        bank_id = serializer.validated_data.get('bank_account_id')
        if bank_id:
            bank = get_object_or_404(DriverBankAccount, pk=bank_id, driver=driver)
        else:
            bank = driver.bank_accounts.filter(is_primary=True).first() or driver.bank_accounts.first()
        if not bank:
            return Response(
                {'detail': 'Please add a bank account before requesting cash out.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        driver.wallet_balance -= amount
        driver.save(update_fields=['wallet_balance'])

        payout = DriverPayout.objects.create(
            driver=driver,
            bank_account=bank,
            payout_type='instant',
            amount=amount,
            status='pending',
        )
        return Response(
            {
                'message': f'Cash out request for ₹{amount} submitted.',
                'available_balance': str(driver.wallet_balance),
                'payout': DriverPayoutSerializer(payout).data,
            },
            status=status.HTTP_201_CREATED,
        )


class DriverInboxView(APIView):
    def get(self, request):
        notifications = Notification.objects.filter(user=request.user)
        return Response(
            {
                'unread_count': notifications.filter(is_read=False).count(),
                'messages': NotificationSerializer(notifications, many=True).data,
            }
        )


class DriverInboxReadView(APIView):
    def post(self, request, pk):
        notif = get_object_or_404(Notification, pk=pk, user=request.user)
        notif.is_read = True
        notif.save(update_fields=['is_read'])
        return Response(NotificationSerializer(notif).data)


class DriverProfileView(APIView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request):
        driver = require_driver(request.user)
        return Response(DriverProfileSerializer(driver, context={'request': request}).data)

    def patch(self, request):
        driver = require_driver(request.user)
        serializer = DriverProfileSerializer(driver, data=request.data, partial=True, context={'request': request})
        serializer.is_valid(raise_exception=True)
        driver = serializer.save()
        return Response(DriverProfileSerializer(driver, context={'request': request}).data)


class DriverRatingsView(APIView):
    def get(self, request):
        driver = require_driver(request.user)
        rated_rides = Ride.objects.filter(
            driver=driver, user_rating_given__isnull=False
        ).select_related('user').order_by('-completed_at', '-updated_at')

        star_counts = {str(s): 0 for s in range(5, 0, -1)}
        for r in rated_rides:
            key = str(r.user_rating_given)
            if key in star_counts:
                star_counts[key] += 1

        recent_feedback = []
        for r in rated_rides[:15]:
            item = {
                'ride_id': r.id,
                'rider_name': r.user.first_name or r.user.full_name or r.user.phone_number or 'Rider',
                'rating': r.user_rating_given,
            }
            if r.user_feedback:
                item['feedback'] = r.user_feedback
            recent_feedback.append(item)

        payload = {
            'total_trips': driver.total_trips,
            'rated_trips_count': rated_rides.count(),
            'star_breakdown': star_counts,
            'recent_feedback': recent_feedback,
        }
        actual_rating = get_driver_actual_rating(driver)
        if actual_rating is not None:
            payload['rating'] = actual_rating
        return Response(payload)


class DriverSafetyContactsView(APIView):
    def _serialize(self, c):
        digits = ''.join(ch for ch in c.phone_number if ch.isdigit())
        masked = f'+91 {digits[:2]}xxx xx{digits[-3:]}' if len(digits) >= 5 else c.phone_number
        return {
            'id': c.id,
            'name': c.name,
            'relationship': c.relationship,
            'phone_number': c.phone_number,
            'masked_phone': masked,
        }

    def get(self, request):
        contacts = EmergencyContact.objects.filter(user=request.user)
        return Response(
            {
                'auto_share_trips': request.user.auto_share_trips,
                'contacts': [self._serialize(c) for c in contacts],
            }
        )

    def post(self, request):
        name = str(request.data.get('name', '')).strip()
        phone_number = str(request.data.get('phone_number', '')).strip()
        relationship = str(request.data.get('relationship', '')).strip()
        if not name or not phone_number:
            return Response(
                {'detail': 'name and phone_number are required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        contact = EmergencyContact.objects.create(
            user=request.user,
            name=name,
            phone_number=phone_number,
            relationship=relationship,
        )
        return Response(self._serialize(contact), status=status.HTTP_201_CREATED)


class DriverSafetyContactDeleteView(APIView):
    def delete(self, request, pk):
        contact = get_object_or_404(EmergencyContact, pk=pk, user=request.user)
        contact.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class DriverSafetySOSView(APIView):
    def post(self, request):
        driver = require_driver(request.user)
        lat = request.data.get('latitude') or str(driver.current_lat)
        lng = request.data.get('longitude') or str(driver.current_lng)
        contacts_count = EmergencyContact.objects.filter(user=request.user).count()
        Notification.objects.create(
            user=request.user,
            notification_type='general',
            title='Emergency SOS triggered',
            body=f'Live location ({lat}, {lng}) shared with 24/7 safety team and {contacts_count} trusted contacts.',
        )
        return Response(
            {
                'message': 'Emergency SOS alert triggered.',
                'emergency_number': '112',
                'contacts_notified': contacts_count,
                'latitude': str(lat),
                'longitude': str(lng),
            }
        )


class DriverHelpCenterView(APIView):
    POPULAR_TOPICS = [
        {'id': 'earnings_payouts', 'title': 'Earnings & payouts'},
        {'id': 'trips_ratings', 'title': 'Trips & ratings'},
        {'id': 'documents_vehicle', 'title': 'Documents & vehicle'},
        {'id': 'safety_incidents', 'title': 'Safety & incidents'},
        {'id': 'account_profile', 'title': 'Account & profile'},
    ]

    def get(self, request):
        driver = require_driver(request.user)
        q = request.query_params.get('q', '').strip().lower()
        topics = [t for t in self.POPULAR_TOPICS if not q or q in t['title'].lower()]
        last_ride = Ride.objects.filter(driver=driver, status='completed').first()
        last_trip = None
        if last_ride:
            commission = (last_ride.total_fare * Decimal('0.15')).quantize(Decimal('0.01'))
            earning = max(last_ride.total_fare - commission, Decimal('0.00')).quantize(Decimal('0.01'))
            last_trip = {
                'id': last_ride.id,
                'route': f'{last_ride.pickup_address} to {last_ride.dropoff_address}',
                'earnings': str(earning),
            }
        return Response({'popular_topics': topics, 'last_trip': last_trip})


class DriverSupportTicketView(APIView):
    def get(self, request):
        tickets = SupportTicket.objects.filter(user=request.user)
        return Response(
            [
                {
                    'id': t.id,
                    'ride_id': t.ride_id,
                    'subject': t.subject,
                    'message': t.message,
                    'status': t.status,
                }
                for t in tickets
            ]
        )

    def post(self, request):
        subject = str(request.data.get('subject', '')).strip()
        message_text = str(request.data.get('message', '')).strip()
        if not subject or not message_text:
            return Response(
                {'detail': 'subject and message are required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        ride_id = request.data.get('ride') or request.data.get('ride_id')
        ride = Ride.objects.filter(pk=ride_id).first() if ride_id else None
        ticket = SupportTicket.objects.create(
            user=request.user,
            ride=ride,
            subject=subject,
            message=message_text,
        )
        return Response(
            {
                'id': ticket.id,
                'subject': ticket.subject,
                'message': ticket.message,
                'status': ticket.status,
            },
            status=status.HTTP_201_CREATED,
        )


class DriverSettingsView(APIView):
    def _serialize(self, user):
        return {
            'ride_request_sound': user.push_notifications_enabled,
            'night_mode': user.dark_mode_enabled,
            'auto_navigation': user.location_sharing_enabled,
            'language': user.language or 'English',
            'navigation_app': 'XlivGo Maps',
            'terms_url': 'https://xlivgodriver.pythonanywhere.com/terms/',
        }

    def get(self, request):
        return Response(self._serialize(request.user))

    def patch(self, request):
        user = request.user
        changed = []
        mapping = {
            'ride_request_sound': 'push_notifications_enabled',
            'night_mode': 'dark_mode_enabled',
            'auto_navigation': 'location_sharing_enabled',
            'language': 'language',
        }
        for key, attr in mapping.items():
            if key in request.data:
                setattr(user, attr, request.data[key])
                changed.append(attr)
        if changed:
            changed.append('updated_at')
            user.save(update_fields=changed)
        return Response(self._serialize(user))


class DriverReferralView(APIView):
    def get(self, request):
        driver = require_driver(request.user)
        base = (driver.full_name.split()[0] if driver.full_name else f'DRV{driver.id}').upper()
        clean = ''.join(ch for ch in base if ch.isalnum())[:10] or f'DRV{driver.id}'
        code = f'DRIVE-{clean}'
        referrals_count = Driver.objects.filter(referral_code_used__iexact=code).count()
        return Response(
            {
                'referral_code': code,
                'reward_amount': '1000.00',
                'currency': 'INR',
                'target_trips': 20,
                'referrals_count': referrals_count,
                'share_message': f'Drive with XlivGo using my code {code} and earn ₹1,000 after completing 20 trips!',
            }
        )


# -------------------------
# 5. INTERNAL SERVER-TO-SERVER ADMIN APIs (ACCOUNT 1 -> ACCOUNT 2)
# -------------------------


def _serialize_internal_driver(driver: Driver, request) -> dict:
    photo_url = request.build_absolute_uri(driver.profile_photo.url) if driver.profile_photo else None
    cat_data = (
        {
            'id': driver.vehicle_category_id,
            'name': driver.vehicle_category.name,
            'slug': driver.vehicle_category.slug,
        }
        if driver.vehicle_category
        else None
    )
    return {
        'id': driver.id,
        'full_name': driver.full_name,
        'phone_number': driver.phone_number,
        'email': driver.email,
        'city': driver.city,
        'vehicle_category': cat_data,
        'vehicle_type': driver.vehicle_type,
        'vehicle_type_display': driver.get_vehicle_type_display(),
        'vehicle_model': driver.vehicle_model,
        'vehicle_year': driver.vehicle_year,
        'vehicle_color': driver.vehicle_color,
        'plate_number': driver.plate_number,
        'seats': driver.seats,
        'onboarding_step': driver.onboarding_step,
        'approval_status': driver.approval_status,
        'approval_status_display': driver.get_approval_status_display(),
        'documents_verified': driver.documents_verified,
        'background_check_completed': driver.background_check_completed,
        'vehicle_inspection_status': driver.vehicle_inspection_status,
        'rating': get_driver_actual_rating(driver),
        'wallet_balance': str(driver.wallet_balance),
        'is_online': driver.is_online,
        'is_available': driver.is_available,
        'profile_photo_url': photo_url,
        'created_at': driver.created_at.isoformat() if driver.created_at else None,
    }


def _notify_driver_status_change(driver: Driver, new_status: str, rejection_reason: str = '') -> None:
    if new_status == 'approved':
        title = "You're approved!"
        body = 'Your driver profile has been approved. You can now go online.'
    elif new_status == 'rejected':
        title = 'Application update'
        body = (
            f'Your driver application was rejected. Reason: {rejection_reason}'
            if rejection_reason
            else 'Your driver application was rejected. Please update your details.'
        )
    else:
        title = 'Application update'
        body = f'Your driver application status is now {driver.get_approval_status_display()}.'

    if driver.user:
        Notification.objects.create(
            user=driver.user,
            notification_type='general',
            title=title,
            body=body,
        )
    if driver.fcm_token:
        send_push_notification(
            driver.fcm_token,
            title,
            body,
            data={'type': 'approval_status', 'approval_status': new_status},
        )


class InternalDriverBaseAPIView(APIView):
    authentication_classes = []
    permission_classes = [InternalServicePermission]


class InternalDriverListCreateView(InternalDriverBaseAPIView):
    def get(self, request):
        status_filter = request.query_params.get('status', 'all').strip()
        q = request.query_params.get('q', '').strip()

        all_drivers = Driver.objects.select_related('vehicle_category', 'user').order_by('-created_at')
        counts = {
            'all': all_drivers.count(),
            'pending': all_drivers.filter(approval_status='pending').count(),
            'under_review': all_drivers.filter(approval_status='under_review').count(),
            'approved': all_drivers.filter(approval_status='approved').count(),
            'rejected': all_drivers.filter(approval_status='rejected').count(),
            'online': all_drivers.filter(is_online=True).count(),
        }

        drivers = all_drivers
        if status_filter in ('pending', 'under_review', 'approved', 'rejected'):
            drivers = drivers.filter(approval_status=status_filter)
        if q:
            drivers = drivers.filter(
                Q(full_name__icontains=q)
                | Q(phone_number__icontains=q)
                | Q(email__icontains=q)
                | Q(plate_number__icontains=q)
                | Q(city__icontains=q)
            )

        categories = list(
            VehicleCategory.objects.filter(is_active=True).values('id', 'name', 'slug')
        )
        return Response(
            {
                'counts': counts,
                'categories': categories,
                'drivers': [_serialize_internal_driver(d, request) for d in drivers],
            }
        )

    def post(self, request):
        phone_number = str(request.data.get('phone_number', '')).strip()
        full_name = str(request.data.get('full_name', '')).strip()
        plate_number = str(request.data.get('plate_number', '')).strip().upper() or None
        if not phone_number or not full_name:
            return Response(
                {'detail': 'full_name and phone_number are required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if Driver.objects.filter(phone_number=phone_number).exists():
            return Response(
                {'detail': f'Driver with phone {phone_number} already exists.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if plate_number and Driver.objects.filter(plate_number=plate_number).exists():
            return Response(
                {'detail': f'Driver with plate {plate_number} already exists.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        cat = None
        cat_slug = request.data.get('vehicle_category_slug')
        cat_id = request.data.get('vehicle_category')
        if cat_slug:
            cat = VehicleCategory.objects.filter(slug=cat_slug, is_active=True).first()
        if not cat and cat_id:
            cat = VehicleCategory.objects.filter(id=cat_id, is_active=True).first()
        if not cat:
            cat = VehicleCategory.objects.filter(is_active=True).first()

        driver = Driver.objects.create(
            full_name=full_name,
            phone_number=phone_number,
            city=str(request.data.get('city', '')).strip(),
            vehicle_category=cat,
            vehicle_model=str(request.data.get('vehicle_model', '')).strip(),
            vehicle_color=str(request.data.get('vehicle_color', 'White')).strip() or 'White',
            plate_number=plate_number,
            approval_status='approved',
            documents_verified=True,
            background_check_completed=True,
            is_available=True,
        )
        return Response(_serialize_internal_driver(driver, request), status=status.HTTP_201_CREATED)


class InternalDriverDetailView(InternalDriverBaseAPIView):
    def get(self, request, pk):
        driver = get_object_or_404(Driver.objects.select_related('vehicle_category', 'user'), pk=pk)
        docs = [
            {
                'id': doc.id,
                'doc_type': doc.doc_type,
                'doc_type_display': doc.get_doc_type_display(),
                'document_file_url': request.build_absolute_uri(doc.document_file.url)
                if doc.document_file
                else None,
                'valid_till': doc.valid_till.isoformat() if doc.valid_till else None,
                'status': doc.status,
                'status_display': doc.get_status_display(),
                'rejection_reason': doc.rejection_reason,
            }
            for doc in driver.documents.all()
        ]
        banks = [
            {
                'id': b.id,
                'masked_account': b.masked_account,
                'account_holder_name': b.account_holder_name,
                'bank_name': b.bank_name,
                'ifsc_code': b.ifsc_code,
                'upi_id': b.upi_id,
                'is_primary': b.is_primary,
            }
            for b in driver.bank_accounts.all()
        ]
        payouts = [
            {
                'id': p.id,
                'payout_type': p.payout_type,
                'payout_type_display': p.get_payout_type_display(),
                'amount': str(p.amount),
                'status': p.status,
                'status_display': p.get_status_display(),
            }
            for p in driver.payouts.all()[:10]
        ]
        return Response(
            {
                'driver': _serialize_internal_driver(driver, request),
                'documents': docs,
                'bank_accounts': banks,
                'payouts': payouts,
            }
        )


class InternalDriverApproveView(InternalDriverBaseAPIView):
    @transaction.atomic
    def post(self, request, pk):
        driver = get_object_or_404(Driver.objects.select_related('vehicle_category', 'user'), pk=pk)
        driver.approval_status = 'approved'
        driver.is_available = True
        driver.save(update_fields=['approval_status', 'is_available'])
        _notify_driver_status_change(driver, 'approved')
        return Response(
            {
                'message': f'{driver.full_name or driver.phone_number} marked as Approved.',
                'driver': _serialize_internal_driver(driver, request),
            }
        )


class InternalDriverRejectView(InternalDriverBaseAPIView):
    @transaction.atomic
    def post(self, request, pk):
        driver = get_object_or_404(Driver.objects.select_related('vehicle_category', 'user'), pk=pk)
        rejection_reason = str(request.data.get('rejection_reason', '')).strip()
        driver.approval_status = 'rejected'
        driver.is_online = False
        driver.is_available = False
        driver.save(update_fields=['approval_status', 'is_online', 'is_available'])
        if rejection_reason:
            driver.documents.exclude(status='verified').update(rejection_reason=rejection_reason)
        sync_driver_location_to_firestore(driver)
        _notify_driver_status_change(driver, 'rejected', rejection_reason=rejection_reason)
        return Response(
            {
                'message': f'{driver.full_name or driver.phone_number} marked as Rejected.',
                'driver': _serialize_internal_driver(driver, request),
            }
        )


class InternalDriverStatusView(InternalDriverBaseAPIView):
    @transaction.atomic
    def post(self, request, pk):
        driver = get_object_or_404(Driver.objects.select_related('vehicle_category', 'user'), pk=pk)
        if driver.approval_status != 'approved':
            return Response(
                {'detail': 'Only approved drivers can be switched online.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if 'is_online' in request.data and request.data.get('is_online') is not None:
            new_online = bool(request.data.get('is_online'))
        else:
            new_online = not driver.is_online
        driver.is_online = new_online
        driver.is_available = new_online
        driver.save(update_fields=['is_online', 'is_available'])
        sync_driver_location_to_firestore(driver)
        return Response(
            {
                'message': f'{driver.full_name or driver.phone_number} is now {"Online" if driver.is_online else "Offline"}.',
                'driver': _serialize_internal_driver(driver, request),
            }
        )


class InternalDriverVerificationView(InternalDriverBaseAPIView):
    @transaction.atomic
    def post(self, request, pk):
        driver = get_object_or_404(Driver.objects.select_related('vehicle_category', 'user'), pk=pk)
        action = str(request.data.get('action', '')).strip()
        if action == 'update_doc':
            doc = get_object_or_404(DriverDocument, pk=request.data.get('doc_id'), driver=driver)
            new_doc_status = str(request.data.get('doc_status', doc.status)).strip()
            valid_doc_statuses = {k for k, _ in DriverDocument.STATUS_CHOICES}
            if new_doc_status not in valid_doc_statuses:
                return Response({'detail': 'Invalid document status.'}, status=status.HTTP_400_BAD_REQUEST)
            doc.status = new_doc_status
            doc.rejection_reason = str(request.data.get('rejection_reason', '')).strip()
            doc.save(update_fields=['status', 'rejection_reason'])
            all_verified = driver.documents.exists() and not driver.documents.exclude(status='verified').exists()
            driver.documents_verified = all_verified
            driver.save(update_fields=['documents_verified'])
            return Response(
                {
                    'message': f'{doc.get_doc_type_display()} updated to {doc.get_status_display()}.',
                    'driver': _serialize_internal_driver(driver, request),
                }
            )
        elif action == 'update_verification':
            valid_approvals = {k for k, _ in Driver.APPROVAL_STATUS_CHOICES}
            valid_inspections = {k for k, _ in Driver.INSPECTION_STATUS_CHOICES}
            new_status = str(request.data.get('approval_status', driver.approval_status)).strip()
            new_inspection = str(
                request.data.get('vehicle_inspection_status', driver.vehicle_inspection_status)
            ).strip()
            if new_status not in valid_approvals or new_inspection not in valid_inspections:
                return Response({'detail': 'Invalid verification status.'}, status=status.HTTP_400_BAD_REQUEST)
            driver.approval_status = new_status
            driver.documents_verified = bool(request.data.get('documents_verified', False))
            driver.background_check_completed = bool(request.data.get('background_check_completed', False))
            driver.vehicle_inspection_status = new_inspection
            if new_status == 'approved':
                driver.is_available = True
            elif new_status == 'rejected':
                driver.is_online = False
                driver.is_available = False
            driver.save(
                update_fields=[
                    'approval_status',
                    'documents_verified',
                    'background_check_completed',
                    'vehicle_inspection_status',
                    'is_online',
                    'is_available',
                ]
            )
            if new_status in ('approved', 'rejected'):
                _notify_driver_status_change(driver, new_status)
            return Response(
                {
                    'message': f'Verification updated for {driver.full_name or driver.phone_number}.',
                    'driver': _serialize_internal_driver(driver, request),
                }
            )
        return Response({'detail': 'Unsupported verification action.'}, status=status.HTTP_400_BAD_REQUEST)

