import random
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, permissions, status
from rest_framework.authtoken.models import Token
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import (
    Driver,
    EmergencyContact,
    Notification,
    OTPVerification,
    PaymentMethod,
    PromoOffer,
    Ride,
    RideMessage,
    SavedPlace,
    SupportMessage,
    SupportTicket,
    User,
    VehicleCategory,
    Wallet,
    WalletTransaction,
)
from .serializers import (
    CompleteProfileSerializer,
    DriverSerializer,
    EmergencyContactSerializer,
    LocationUpdateSerializer,
    NotificationSerializer,
    PaymentMethodSerializer,
    PromoOfferSerializer,
    RideActivityListSerializer,
    RideCancelSerializer,
    RideCreateSerializer,
    RideEstimateSerializer,
    RideRateSerializer,
    RideSerializer,
    RideTripDetailSerializer,
    SavedPlaceSerializer,
    SendOTPSerializer,
    SocialLoginSerializer,
    SupportTicketSerializer,
    UserProfileSerializer,
    VehicleCategorySerializer,
    VerifyOTPSerializer,
    WalletSerializer,
    WalletTopUpSerializer,
    WalletTransactionSerializer,
)
from .firebase_service import (
    send_multicast_push,
    send_push_notification,
    sync_ride_message_to_firestore,
    sync_ride_to_firestore,
)
from .utils import estimate_ride_fare, haversine_km


def get_user_token(user):
    token, _ = Token.objects.get_or_create(user=user)
    return token.key


def ensure_wallet(user):
    wallet, _ = Wallet.objects.get_or_create(user=user)
    return wallet


# -------------------------
# 1. AUTH & ONBOARDING
# -------------------------


class SendOTPView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = SendOTPSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        phone_number = serializer.validated_data['phone_number']

        otp_code = f'{random.randint(1000, 9999)}'
        expires_at = timezone.now() + timedelta(minutes=5)

        OTPVerification.objects.create(
            phone_number=phone_number,
            otp_code=otp_code,
            expires_at=expires_at,
        )

        payload = {
            'message': f'4-digit verification code sent to {phone_number}',
            'phone_number': phone_number,
            'resend_in_seconds': 30,
        }
        if settings.DEBUG:
            payload['debug_otp'] = otp_code
        return Response(payload, status=status.HTTP_200_OK)


class VerifyOTPView(APIView):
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
            return Response(
                {'detail': 'Invalid verification code.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if otp_record.is_expired():
            return Response(
                {'detail': 'Verification code has expired. Please request a new one.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        otp_record.is_verified = True
        otp_record.save(update_fields=['is_verified'])

        user, created = User.objects.get_or_create(
            phone_number=phone_number,
            defaults={
                'username': f'user_{phone_number}',
                'is_phone_verified': True,
                'auth_provider': 'phone',
            },
        )
        if not created and not user.is_phone_verified:
            user.is_phone_verified = True
            user.save(update_fields=['is_phone_verified'])

        fcm_token = serializer.validated_data.get('fcm_token', '').strip()
        if fcm_token:
            user.fcm_token = fcm_token
            user.save(update_fields=['fcm_token'])

        ensure_wallet(user)
        is_new_user = created or not user.is_profile_completed

        if is_new_user:
            return Response(
                {
                    'message': 'OTP verified. Please complete registration.',
                    'is_new_user': True,
                    'next_step': 'register',
                    'user': {
                        'id': user.id,
                        'phone_number': user.phone_number,
                        'is_phone_verified': user.is_phone_verified,
                        'is_profile_completed': False,
                    },
                },
                status=status.HTTP_200_OK,
            )

        token = get_user_token(user)
        return Response(
            {
                'message': 'Login successful.',
                'is_new_user': False,
                'next_step': 'login',
                'token': token,
                'user': {
                    'id': user.id,
                    'phone_number': user.phone_number,
                    'first_name': user.first_name,
                    'last_name': user.last_name,
                    'full_name': user.full_name,
                    'email': user.email,
                    'profile_photo': user.profile_photo.url if user.profile_photo else None,
                    'is_phone_verified': user.is_phone_verified,
                    'is_profile_completed': True,
                },
            },
            status=status.HTTP_200_OK,
        )


class SocialLoginView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = SocialLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        provider = serializer.validated_data['provider']
        email = serializer.validated_data['email'].lower()
        first_name = serializer.validated_data['first_name']
        last_name = serializer.validated_data['last_name']

        user = User.objects.filter(email__iexact=email).first()
        created = False
        if not user:
            base_username = email.split('@')[0]
            username = base_username
            counter = 1
            while User.objects.filter(username=username).exists():
                username = f'{base_username}_{counter}'
                counter += 1
            user = User.objects.create(
                username=username,
                email=email,
                first_name=first_name,
                last_name=last_name,
                auth_provider=provider,
                is_profile_completed=bool(first_name),
                accepted_terms=True,
            )
            created = True

        fcm_token = serializer.validated_data.get('fcm_token', '').strip()
        if fcm_token:
            user.fcm_token = fcm_token
            user.save(update_fields=['fcm_token'])

        ensure_wallet(user)
        token = get_user_token(user)
        return Response(
            {
                'message': f'Signed in with {provider.title()}.',
                'is_new_user': created or not user.is_profile_completed,
                'token': token,
                'user': UserProfileSerializer(user).data,
            },
            status=status.HTTP_200_OK,
        )


class CompleteProfileView(APIView):
    permission_classes = [permissions.AllowAny]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def post(self, request):
        if request.user and request.user.is_authenticated:
            target_user = request.user
        else:
            user_id = request.data.get('user_id')
            phone_raw = str(request.data.get('phone_number', '')).strip()
            phone_clean = ''.join(ch for ch in phone_raw if ch.isdigit())

            target_user = None
            if user_id:
                target_user = User.objects.filter(id=user_id, is_phone_verified=True).first()
            elif phone_clean:
                target_user = User.objects.filter(phone_number=phone_clean, is_phone_verified=True).first()
            else:
                target_user = (
                    User.objects.filter(is_phone_verified=True, is_profile_completed=False)
                    .order_by('-updated_at')
                    .first()
                )

            if not target_user:
                return Response(
                    {'detail': 'No verified pending registration found. Please verify OTP first.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        data = request.data.copy()
        if 'profile_photo' not in data and 'profile_image' in request.FILES:
            data['profile_photo'] = request.FILES['profile_image']

        serializer = CompleteProfileSerializer(target_user, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        user = serializer.save(is_profile_completed=True)
        ensure_wallet(user)
        token = get_user_token(user)
        photo_url = request.build_absolute_uri(user.profile_photo.url) if user.profile_photo else None
        return Response(
            {
                'message': 'Profile setup completed.',
                'token': token,
                'user': {
                    'id': user.id,
                    'phone_number': user.phone_number,
                    'first_name': user.first_name,
                    'last_name': user.last_name,
                    'full_name': user.full_name,
                    'email': user.email,
                    'profile_photo': photo_url,
                    'is_phone_verified': user.is_phone_verified,
                    'is_profile_completed': True,
                },
            },
            status=status.HTTP_200_OK,
        )


class LogoutView(APIView):
    def post(self, request):
        if request.user.fcm_token:
            request.user.fcm_token = ''
            request.user.save(update_fields=['fcm_token'])
        Token.objects.filter(user=request.user).delete()
        return Response({'message': 'Logged out successfully.'}, status=status.HTTP_200_OK)


class SaveFCMTokenView(APIView):
    def post(self, request):
        fcm_token = str(request.data.get('fcm_token', '')).strip()
        if not fcm_token:
            return Response({'detail': 'fcm_token is required.'}, status=status.HTTP_400_BAD_REQUEST)
        request.user.fcm_token = fcm_token
        request.user.save(update_fields=['fcm_token', 'updated_at'])
        return Response({'message': 'FCM token saved.', 'fcm_token': fcm_token})


# -------------------------
# 2. HOME, LOCATION & DRIVERS
# -------------------------


class LocationUpdateView(APIView):
    def post(self, request):
        serializer = LocationUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = request.user
        user.location_permission_granted = serializer.validated_data['location_permission_granted']
        if 'latitude' in serializer.validated_data:
            user.current_lat = serializer.validated_data['latitude']
        if 'longitude' in serializer.validated_data:
            user.current_lng = serializer.validated_data['longitude']
        user.save(
            update_fields=['location_permission_granted', 'current_lat', 'current_lng', 'updated_at']
        )
        return Response(
            {
                'message': 'Location updated.',
                'location_permission_granted': user.location_permission_granted,
                'current_lat': user.current_lat,
                'current_lng': user.current_lng,
            },
            status=status.HTTP_200_OK,
        )


class HomeDashboardView(APIView):
    def get(self, request):
        categories = VehicleCategory.objects.filter(is_active=True)
        nearby_drivers = Driver.objects.filter(is_online=True, is_available=True).select_related(
            'vehicle_category'
        )[:15]
        saved_places = SavedPlace.objects.filter(user=request.user)
        now = timezone.now()
        featured_promo = PromoOffer.objects.filter(
            is_active=True, is_featured=True, valid_from__lte=now, valid_until__gte=now
        ).first()
        unread_notifications = Notification.objects.filter(user=request.user, is_read=False).count()

        return Response(
            {
                'user': {
                    'full_name': request.user.full_name,
                    'is_zipo_one_member': request.user.is_zipo_one_member,
                },
                'unread_notifications_count': unread_notifications,
                'saved_places': SavedPlaceSerializer(saved_places, many=True).data,
                'vehicle_categories': VehicleCategorySerializer(categories, many=True).data,
                'nearby_drivers': DriverSerializer(nearby_drivers, many=True).data,
                'featured_promo': PromoOfferSerializer(featured_promo).data if featured_promo else None,
            }
        )


class VehicleCategoryListView(generics.ListAPIView):
    permission_classes = [permissions.AllowAny]
    queryset = VehicleCategory.objects.filter(is_active=True)
    serializer_class = VehicleCategorySerializer


class PlaceSearchView(APIView):
    POPULAR_PLACES = [
        {'name': 'Central Mall', 'subtitle': 'Downtown, Main Road', 'latitude': '9.974200', 'longitude': '76.283600'},
        {'name': 'Tech Park, Block B', 'subtitle': 'Industrial Area', 'latitude': '10.010400', 'longitude': '76.361900'},
        {'name': 'City Hospital', 'subtitle': 'Medical Avenue', 'latitude': '9.981000', 'longitude': '76.290100'},
        {'name': 'Railway Station', 'subtitle': 'Station Road', 'latitude': '9.969000', 'longitude': '76.290500'},
        {'name': 'Beach Road', 'subtitle': 'Seafront', 'latitude': '9.965800', 'longitude': '76.242100'},
        {'name': 'International Airport', 'subtitle': 'Airport Road', 'latitude': '10.152000', 'longitude': '76.401900'},
    ]

    def get(self, request):
        q = request.query_params.get('q', '').strip().lower()
        ref_lat = request.query_params.get('lat') or request.user.current_lat or Decimal('9.931233')
        ref_lng = request.query_params.get('lng') or request.user.current_lng or Decimal('76.267304')

        results = []
        seen = set()

        def add_item(name, subtitle, lat, lng, item_type):
            key = name.strip().lower()
            if not key or key in seen:
                return
            if q and q not in key and q not in subtitle.lower():
                return
            seen.add(key)
            dist = haversine_km(ref_lat, ref_lng, lat, lng)
            results.append(
                {
                    'name': name,
                    'subtitle': subtitle,
                    'type': item_type,
                    'latitude': str(lat),
                    'longitude': str(lng),
                    'distance_km': f'{dist} km',
                }
            )

        for r in Ride.objects.filter(user=request.user).order_by('-created_at')[:10]:
            add_item(r.dropoff_address, r.pickup_address, r.dropoff_lat, r.dropoff_lng, 'recent')

        for sp in SavedPlace.objects.filter(user=request.user):
            add_item(sp.label, sp.address, sp.latitude, sp.longitude, 'saved')

        for p in self.POPULAR_PLACES:
            add_item(p['name'], p['subtitle'], p['latitude'], p['longitude'], 'place')

        return Response({'results': results[:15]})


class NearbyDriversView(APIView):
    def get(self, request):
        category_id = request.query_params.get('category_id')
        drivers = Driver.objects.filter(is_online=True, is_available=True).select_related(
            'vehicle_category'
        )
        if category_id:
            drivers = drivers.filter(vehicle_category_id=category_id)
        return Response(DriverSerializer(drivers[:20], many=True).data)


# -------------------------
# 3. RIDES & ACTIVITY
# -------------------------


class RideEstimateView(APIView):
    def post(self, request):
        serializer = RideEstimateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        distance_km = haversine_km(
            data['pickup_lat'], data['pickup_lng'], data['dropoff_lat'], data['dropoff_lng']
        )
        duration_min = max(int(float(distance_km) * 3), 5)

        promo_offer = None
        promo_code = data.get('promo_code', '').strip().upper()
        if promo_code:
            promo_offer = PromoOffer.objects.filter(code__iexact=promo_code, is_active=True).first()
            if not promo_offer or not promo_offer.is_valid_now():
                return Response(
                    {'detail': 'Invalid or expired promo code.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        categories = VehicleCategory.objects.filter(is_active=True)
        estimates = []
        for cat in categories:
            base_fare, discount, total_fare = estimate_ride_fare(
                cat, distance_km, duration_min, user=request.user, promo_offer=promo_offer
            )
            estimates.append(
                {
                    'vehicle_category': VehicleCategorySerializer(cat).data,
                    'base_fare': str(base_fare),
                    'discount_amount': str(discount),
                    'total_fare': str(total_fare),
                }
            )

        return Response(
            {
                'distance_km': str(distance_km),
                'duration_min': duration_min,
                'promo_applied': promo_offer.code if promo_offer else None,
                'zipo_one_discount_applied': request.user.is_zipo_one_member,
                'estimates': estimates,
            }
        )


class RideListCreateView(APIView):
    def get(self, request):
        tab = request.query_params.get('tab', 'all').lower()
        rides = Ride.objects.filter(user=request.user).select_related(
            'vehicle_category', 'driver', 'promo_offer'
        )
        if tab == 'past':
            rides = rides.filter(status__in=['completed', 'cancelled'])
        elif tab == 'upcoming':
            rides = rides.filter(
                status__in=['scheduled', 'searching', 'accepted', 'arriving', 'in_progress']
            )
        return Response(RideActivityListSerializer(rides, many=True).data)

    def post(self, request):
        serializer = RideCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        category = get_object_or_404(VehicleCategory, id=data['vehicle_category_id'], is_active=True)
        distance_km = haversine_km(
            data['pickup_lat'], data['pickup_lng'], data['dropoff_lat'], data['dropoff_lng']
        )
        duration_min = max(int(float(distance_km) * 3), 5)

        promo_offer = None
        promo_code = data.get('promo_code', '').strip().upper()
        if promo_code:
            promo_offer = PromoOffer.objects.filter(code__iexact=promo_code, is_active=True).first()
            if not promo_offer or not promo_offer.is_valid_now():
                return Response(
                    {'detail': 'Invalid or expired promo code.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        base_fare, discount_amount, total_fare = estimate_ride_fare(
            category, distance_km, duration_min, user=request.user, promo_offer=promo_offer
        )

        scheduled_at = data.get('scheduled_at')
        ride_status = 'scheduled' if scheduled_at else 'searching'
        driver = None

        ride = Ride.objects.create(
            user=request.user,
            driver=driver,
            vehicle_category=category,
            pickup_address=data['pickup_address'],
            pickup_lat=data['pickup_lat'],
            pickup_lng=data['pickup_lng'],
            dropoff_address=data['dropoff_address'],
            dropoff_lat=data['dropoff_lat'],
            dropoff_lng=data['dropoff_lng'],
            status=ride_status,
            scheduled_at=scheduled_at,
            distance_km=distance_km,
            duration_min=duration_min,
            base_fare=base_fare,
            discount_amount=discount_amount,
            total_fare=total_fare,
            promo_offer=promo_offer,
            payment_method_type=data['payment_method_type'],
        )

        sync_ride_to_firestore(ride)
        driver_tokens = list(
            Driver.objects.filter(is_online=True, is_available=True)
            .exclude(fcm_token='')
            .values_list('fcm_token', flat=True)
        )
        if driver_tokens:
            send_multicast_push(
                driver_tokens,
                title='New Ride Request',
                body=f'{ride.pickup_address} → {ride.dropoff_address} · ₹{ride.total_fare}',
                data={'ride_id': ride.id, 'type': 'new_ride_request'},
            )

        return Response(RideSerializer(ride).data, status=status.HTTP_201_CREATED)


class RideDetailView(generics.RetrieveAPIView):
    serializer_class = RideTripDetailSerializer

    def get_queryset(self):
        return Ride.objects.filter(user=self.request.user).select_related(
            'vehicle_category', 'driver'
        )


class RideRebookView(APIView):
    def post(self, request, pk):
        old_ride = get_object_or_404(Ride, pk=pk, user=request.user)
        base_fare, discount_amount, total_fare = estimate_ride_fare(
            old_ride.vehicle_category,
            old_ride.distance_km,
            old_ride.duration_min,
            user=request.user,
        )
        driver = Driver.objects.filter(
            vehicle_category=old_ride.vehicle_category, is_online=True, is_available=True
        ).first() or Driver.objects.filter(is_online=True, is_available=True).first()

        new_ride = Ride.objects.create(
            user=request.user,
            driver=driver,
            vehicle_category=old_ride.vehicle_category,
            pickup_address=old_ride.pickup_address,
            pickup_lat=old_ride.pickup_lat,
            pickup_lng=old_ride.pickup_lng,
            dropoff_address=old_ride.dropoff_address,
            dropoff_lat=old_ride.dropoff_lat,
            dropoff_lng=old_ride.dropoff_lng,
            status='accepted' if driver else 'searching',
            distance_km=old_ride.distance_km,
            duration_min=old_ride.duration_min,
            base_fare=base_fare,
            discount_amount=discount_amount,
            total_fare=total_fare,
            payment_method_type=old_ride.payment_method_type,
        )
        return Response(RideSerializer(new_ride).data, status=status.HTTP_201_CREATED)


class RideCancelView(APIView):
    def post(self, request, pk):
        ride = get_object_or_404(Ride, pk=pk, user=request.user)
        if ride.status in ['completed', 'cancelled']:
            return Response(
                {'detail': f'Cannot cancel a ride that is already {ride.status}.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        serializer = RideCancelSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ride.status = 'cancelled'
        ride.cancellation_reason = serializer.validated_data['reason']
        ride.save(update_fields=['status', 'cancellation_reason', 'updated_at'])
        return Response(RideSerializer(ride).data)


class RideCompleteView(APIView):
    @transaction.atomic
    def post(self, request, pk):
        ride = get_object_or_404(Ride, pk=pk, user=request.user)
        if ride.status == 'completed':
            return Response(RideSerializer(ride).data)

        ride.status = 'completed'
        ride.completed_at = timezone.now()
        ride.payment_status = 'paid'
        ride.save(update_fields=['status', 'completed_at', 'payment_status', 'updated_at'])

        if ride.payment_method_type == 'wallet':
            wallet = ensure_wallet(request.user)
            if wallet.balance >= ride.total_fare:
                wallet.balance -= ride.total_fare
                wallet.save(update_fields=['balance', 'updated_at'])
                WalletTransaction.objects.create(
                    wallet=wallet,
                    ride=ride,
                    title=f'Ride to {ride.dropoff_address}',
                    transaction_type='debit',
                    amount=ride.total_fare,
                )

        Notification.objects.create(
            user=request.user,
            notification_type='receipt',
            title='Your receipt is ready',
            body=f'₹{ride.total_fare:.0f} · {ride.pickup_address} to {ride.dropoff_address}',
            related_ride=ride,
        )

        return Response(RideSerializer(ride).data)


class RideRateView(APIView):
    @transaction.atomic
    def post(self, request, pk):
        from django.db.models import Avg
        from .utils import format_rating_value

        ride = get_object_or_404(Ride.objects.select_related('driver'), pk=pk, user=request.user)
        serializer = RideRateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ride.user_rating_given = serializer.validated_data['rating']
        ride.user_feedback = serializer.validated_data['feedback']
        ride.save(update_fields=['user_rating_given', 'user_feedback', 'updated_at'])

        payload = {
            'message': 'Thanks for rating your ride!',
            'ride_id': ride.id,
            'rating': ride.user_rating_given,
        }
        if ride.user_feedback:
            payload['feedback'] = ride.user_feedback

        if ride.driver:
            avg = Ride.objects.filter(
                driver=ride.driver, user_rating_given__isnull=False
            ).aggregate(avg=Avg('user_rating_given'))['avg']
            if avg is not None:
                ride.driver.rating = Decimal(str(avg)).quantize(Decimal('0.01'))
                ride.driver.save(update_fields=['rating'])
                payload['driver_rating'] = format_rating_value(avg)

        return Response(payload)


class RideMessagesView(APIView):
    QUICK_REPLIES = ["I'm here", 'Wait 2 min', 'On my way']

    def _fmt(self, msg):
        return {
            'id': msg.id,
            'sender': msg.sender,
            'message': msg.message,
            'is_seen': msg.is_seen,
            'time': timezone.localtime(msg.created_at).strftime('%I:%M %p').lstrip('0'),
        }

    def get(self, request, pk):
        ride = get_object_or_404(Ride.objects.select_related('driver'), pk=pk, user=request.user)
        RideMessage.objects.filter(ride=ride, sender='driver', is_seen=False).update(is_seen=True)
        msgs = RideMessage.objects.filter(ride=ride)
        driver_info = None
        if ride.driver:
            vehicle = f'{ride.driver.vehicle_color} {ride.driver.vehicle_model}'.strip()
            driver_info = {
                'name': ride.driver.full_name,
                'phone_number': ride.driver.phone_number,
                'vehicle': f'{vehicle} · {ride.driver.plate_number}' if ride.driver.plate_number else vehicle,
            }
        return Response(
            {
                'ride_id': ride.id,
                'driver': driver_info,
                'quick_replies': self.QUICK_REPLIES,
                'messages': [self._fmt(m) for m in msgs],
            }
        )

    def post(self, request, pk):
        ride = get_object_or_404(Ride.objects.select_related('driver'), pk=pk, user=request.user)
        text = str(request.data.get('message', '')).strip()
        if not text:
            return Response({'detail': 'message is required.'}, status=status.HTTP_400_BAD_REQUEST)

        msg = RideMessage.objects.create(ride=ride, sender='user', message=text)
        sync_ride_message_to_firestore(msg)
        if ride.driver and ride.driver.fcm_token:
            send_push_notification(
                ride.driver.fcm_token,
                title=f'Message from {request.user.full_name or "Rider"}',
                body=text,
                data={'ride_id': ride.id, 'type': 'ride_chat'},
            )
        return Response(self._fmt(msg), status=status.HTTP_201_CREATED)


class RideTipView(APIView):
    @transaction.atomic
    def post(self, request, pk):
        ride = get_object_or_404(Ride.objects.select_related('driver'), pk=pk, user=request.user)
        raw_tip = request.data.get('tip_amount')
        if raw_tip is None:
            return Response({'detail': 'tip_amount is required.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            tip_amount = Decimal(str(raw_tip)).quantize(Decimal('0.01'))
        except Exception:
            return Response({'detail': 'Invalid tip_amount.'}, status=status.HTTP_400_BAD_REQUEST)
        if tip_amount <= 0:
            return Response({'detail': 'tip_amount must be greater than 0.'}, status=status.HTTP_400_BAD_REQUEST)

        comment = str(request.data.get('comment', '')).strip()
        ride.tip_amount += tip_amount
        if comment:
            ride.user_feedback = comment
        ride.save(update_fields=['tip_amount', 'user_feedback', 'updated_at'])

        if ride.driver:
            ride.driver.tips_total += tip_amount
            ride.driver.wallet_balance += tip_amount
            ride.driver.save(update_fields=['tips_total', 'wallet_balance'])

        if ride.payment_method_type == 'wallet':
            wallet = ensure_wallet(request.user)
            if wallet.balance >= tip_amount:
                wallet.balance -= tip_amount
                wallet.save(update_fields=['balance', 'updated_at'])
                WalletTransaction.objects.create(
                    wallet=wallet,
                    ride=ride,
                    title=f'Tip for {ride.driver.full_name}' if ride.driver else 'Driver tip',
                    transaction_type='debit',
                    amount=tip_amount,
                )

        driver_name = ride.driver.full_name if ride.driver else 'driver'
        return Response(
            {
                'message': f'₹{tip_amount} tip added for {driver_name}!',
                'ride_id': ride.id,
                'tip_amount': str(ride.tip_amount),
                'comment': ride.user_feedback,
            }
        )


class RideReceiptView(APIView):
    def get(self, request, pk):
        ride = get_object_or_404(
            Ride.objects.select_related('promo_offer', 'driver'), pk=pk, user=request.user
        )
        booking_fee = Decimal('10.00') if ride.base_fare >= Decimal('30.00') else Decimal('0.00')
        taxes_gst = (ride.base_fare * Decimal('0.05')).quantize(Decimal('0.01'))
        trip_fare = max(ride.base_fare - booking_fee - taxes_gst, Decimal('0.00')).quantize(
            Decimal('0.01')
        )
        total_paid = (ride.total_fare + ride.tip_amount).quantize(Decimal('0.01'))

        pm_label = ride.get_payment_method_type_display()
        if ride.payment_method_type in ('card', 'upi'):
            pm = PaymentMethod.objects.filter(
                user=ride.user, method_type=ride.payment_method_type
            ).first()
            if pm:
                pm_label = pm.display_label

        dt = ride.completed_at or ride.created_at
        local_dt = timezone.localtime(dt)
        date_time = local_dt.strftime('%d %b %Y · %I:%M %p').lstrip('0').replace(' · 0', ' · ')

        breakdown = {
            'trip_fare': str(trip_fare),
            'booking_fee': str(booking_fee),
            'taxes_gst': str(taxes_gst),
            'promo_code': ride.promo_offer.code if ride.promo_offer else None,
            'promo_discount': str(ride.discount_amount),
        }
        if ride.tip_amount > 0:
            breakdown['tip'] = str(ride.tip_amount)

        return Response(
            {
                'ride_id': ride.id,
                'total_fare': str(total_paid),
                'payment_status': ride.get_payment_status_display(),
                'pickup_address': ride.pickup_address,
                'dropoff_address': ride.dropoff_address,
                'fare_breakdown': breakdown,
                'payment_method': pm_label,
                'date_time': date_time,
            }
        )


# -------------------------
# 4. WALLET & PAYMENT METHODS
# -------------------------


class WalletDashboardView(APIView):
    def get(self, request):
        wallet = ensure_wallet(request.user)
        payment_methods = PaymentMethod.objects.filter(user=request.user)
        transactions = wallet.transactions.all()[:20]

        pm_list = [
            {
                'id': pm.id,
                'method_type': pm.method_type,
                'label': pm.display_label,
                'status': 'Default' if pm.is_default else 'Linked',
                'is_default': pm.is_default,
            }
            for pm in payment_methods
        ]
        txn_list = [
            {
                'id': t.id,
                'title': t.title,
                'date': timezone.localtime(t.created_at).strftime('%d %b').lstrip('0'),
                'transaction_type': t.transaction_type,
                'amount': str(t.amount),
            }
            for t in transactions
        ]

        return Response(
            {
                'balance': str(wallet.balance),
                'currency': wallet.currency,
                'payment_methods': pm_list,
                'recent_transactions': txn_list,
            }
        )


class WalletTopUpView(APIView):
    @transaction.atomic
    def post(self, request):
        serializer = WalletTopUpSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        amount = serializer.validated_data['amount']

        wallet = ensure_wallet(request.user)
        wallet.balance += amount
        wallet.save(update_fields=['balance', 'updated_at'])

        txn = WalletTransaction.objects.create(
            wallet=wallet,
            title='Wallet top-up',
            transaction_type='credit',
            amount=amount,
        )
        return Response(
            {
                'message': f'₹{amount} added to XlivGo Wallet.',
                'balance': str(wallet.balance),
                'currency': wallet.currency,
                'transaction': {
                    'id': txn.id,
                    'title': txn.title,
                    'date': timezone.localtime(txn.created_at).strftime('%d %b').lstrip('0'),
                    'transaction_type': txn.transaction_type,
                    'amount': str(txn.amount),
                },
            },
            status=status.HTTP_200_OK,
        )


class WalletTransactionListView(generics.ListAPIView):
    serializer_class = WalletTransactionSerializer

    def get_queryset(self):
        wallet = ensure_wallet(self.request.user)
        return wallet.transactions.all()


class PaymentMethodListCreateView(generics.ListCreateAPIView):
    serializer_class = PaymentMethodSerializer

    def get_queryset(self):
        return PaymentMethod.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        is_default = serializer.validated_data.get('is_default', False)
        if is_default or not PaymentMethod.objects.filter(user=self.request.user).exists():
            PaymentMethod.objects.filter(user=self.request.user).update(is_default=False)
            is_default = True
        pm = serializer.save(user=self.request.user, is_default=is_default)
        if is_default:
            Notification.objects.create(
                user=self.request.user,
                notification_type='payment',
                title='Payment method updated',
                body=f'{pm.display_label} is now default',
            )


class PaymentMethodDetailView(generics.DestroyAPIView):
    serializer_class = PaymentMethodSerializer

    def get_queryset(self):
        return PaymentMethod.objects.filter(user=self.request.user)


class PaymentMethodSetDefaultView(APIView):
    def post(self, request, pk):
        pm = get_object_or_404(PaymentMethod, pk=pk, user=request.user)
        PaymentMethod.objects.filter(user=request.user).update(is_default=False)
        pm.is_default = True
        pm.save(update_fields=['is_default'])
        Notification.objects.create(
            user=request.user,
            notification_type='payment',
            title='Payment method updated',
            body=f'{pm.display_label} is now default',
        )
        return Response(PaymentMethodSerializer(pm).data)


# -------------------------
# 5. NOTIFICATIONS
# -------------------------


class NotificationListView(APIView):
    def get(self, request):
        notifications = Notification.objects.filter(user=request.user)
        unread_count = notifications.filter(is_read=False).count()
        return Response(
            {
                'unread_count': unread_count,
                'notifications': NotificationSerializer(notifications, many=True).data,
            }
        )


class NotificationMarkReadView(APIView):
    def post(self, request, pk):
        notif = get_object_or_404(Notification, pk=pk, user=request.user)
        notif.is_read = True
        notif.save(update_fields=['is_read'])
        return Response(NotificationSerializer(notif).data)


class NotificationMarkAllReadView(APIView):
    def post(self, request):
        Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
        return Response({'message': 'All notifications marked as read.'})


# -------------------------
# 6. ACCOUNT, SAVED PLACES, OFFERS, ZIPO ONE, REFERRAL, SAFETY, HELP
# -------------------------


class AccountProfileView(generics.RetrieveUpdateAPIView):
    serializer_class = UserProfileSerializer
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get_object(self):
        return self.request.user


class AccountSettingsView(APIView):
    def _serialize(self, user):
        return {
            'push_notifications_enabled': user.push_notifications_enabled,
            'dark_mode_enabled': user.dark_mode_enabled,
            'location_sharing_enabled': user.location_sharing_enabled,
            'language': user.language,
            'privacy_policy_url': 'https://xlivgouser.pythonanywhere.com/privacy/',
            'terms_url': 'https://xlivgouser.pythonanywhere.com/terms/',
        }

    def get(self, request):
        return Response(self._serialize(request.user))

    def patch(self, request):
        user = request.user
        updatable = [
            'push_notifications_enabled',
            'dark_mode_enabled',
            'location_sharing_enabled',
            'language',
        ]
        changed = []
        for field in updatable:
            if field in request.data:
                setattr(user, field, request.data[field])
                changed.append(field)
        if changed:
            changed.append('updated_at')
            user.save(update_fields=changed)
        return Response(self._serialize(user))


ZIPO_ONE_PLANS = [
    {
        'id': 'monthly',
        'name': 'Monthly',
        'price': '149.00',
        'period': 'per month',
        'duration_days': 30,
        'badge': None,
        'savings': None,
    },
    {
        'id': 'yearly',
        'name': 'Yearly',
        'price': '999.00',
        'period': 'per year',
        'duration_days': 365,
        'badge': 'Best value',
        'savings': 'save 44%',
    },
]

ZIPO_ONE_BENEFITS = [
    '10% off all rides',
    'Priority pickup & fewer cancellations',
    'Free delivery on partner orders',
]


def _zipo_one_status(user):
    if user.is_zipo_one_member and user.zipo_one_expires_at and user.zipo_one_expires_at < timezone.now():
        user.is_zipo_one_member = False
        user.save(update_fields=['is_zipo_one_member', 'updated_at'])
    return {
        'is_member': user.is_zipo_one_member,
        'current_plan': user.zipo_one_plan or None if user.is_zipo_one_member else None,
        'expires_on': (
            timezone.localtime(user.zipo_one_expires_at).strftime('%d %b %Y').lstrip('0')
            if user.is_zipo_one_member and user.zipo_one_expires_at
            else None
        ),
    }


class ZipoOneView(APIView):
    def get(self, request):
        plans = [{k: v for k, v in p.items() if k != 'duration_days'} for p in ZIPO_ONE_PLANS]
        return Response(
            {
                'title': 'XlivGo One',
                'subtitle': 'Save more on every ride and delivery',
                'benefits': ZIPO_ONE_BENEFITS,
                'plans': plans,
                'footer_note': 'Cancel anytime · Free 7-day trial',
                **_zipo_one_status(request.user),
            }
        )


class JoinZipoOneView(APIView):
    def post(self, request):
        plan_id = str(request.data.get('plan', 'monthly')).strip().lower()
        plan = next((p for p in ZIPO_ONE_PLANS if p['id'] == plan_id), None)
        if not plan:
            return Response(
                {'detail': 'Invalid plan. Allowed values: monthly, yearly.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user = request.user
        user.is_zipo_one_member = True
        user.zipo_one_plan = plan['id']
        user.zipo_one_expires_at = timezone.now() + timedelta(days=plan['duration_days'])
        user.save(update_fields=['is_zipo_one_member', 'zipo_one_plan', 'zipo_one_expires_at', 'updated_at'])
        Notification.objects.create(
            user=user,
            notification_type='promo',
            title='Welcome to XlivGo One!',
            body=f'Your {plan["name"]} plan is active. Enjoy 10% off all rides.',
        )
        return Response(
            {
                'message': f'Welcome to XlivGo One! {plan["name"]} plan activated.',
                **_zipo_one_status(user),
            }
        )


class CancelZipoOneView(APIView):
    def post(self, request):
        user = request.user
        user.is_zipo_one_member = False
        user.zipo_one_plan = ''
        user.zipo_one_expires_at = None
        user.save(update_fields=['is_zipo_one_member', 'zipo_one_plan', 'zipo_one_expires_at', 'updated_at'])
        return Response({'message': 'XlivGo One membership cancelled.', **_zipo_one_status(user)})


class ReferralInfoView(APIView):
    def get(self, request):
        user = request.user
        referrals_count = user.referrals.count()
        return Response(
            {
                'referral_code': user.referral_code,
                'reward_amount': '100.00',
                'currency': 'INR',
                'referrals_count': referrals_count,
                'share_message': f'Join XlivGo using my code {user.referral_code} and we both earn ₹100!',
            }
        )


class SavedPlaceListCreateView(generics.ListCreateAPIView):
    serializer_class = SavedPlaceSerializer

    def get_queryset(self):
        return SavedPlace.objects.filter(user=self.request.user)

    def list(self, request, *args, **kwargs):
        saved = SavedPlaceSerializer(self.get_queryset(), many=True).data
        recent_rides = Ride.objects.filter(user=request.user).order_by('-created_at')[:15]
        seen = set()
        recent_places = []
        for r in recent_rides:
            key = r.dropoff_address.strip().lower()
            if key and key not in seen:
                seen.add(key)
                recent_places.append(
                    {
                        'name': r.dropoff_address,
                        'latitude': str(r.dropoff_lat),
                        'longitude': str(r.dropoff_lng),
                    }
                )
            if len(recent_places) >= 5:
                break
        return Response({'saved_places': saved, 'recent_places': recent_places})

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class SavedPlaceDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = SavedPlaceSerializer

    def get_queryset(self):
        return SavedPlace.objects.filter(user=self.request.user)


class PromoOfferListView(generics.ListAPIView):
    serializer_class = PromoOfferSerializer

    def get_queryset(self):
        now = timezone.now()
        return PromoOffer.objects.filter(is_active=True, valid_from__lte=now, valid_until__gte=now)


class ValidatePromoView(APIView):
    def post(self, request):
        code = request.data.get('code', '').strip().upper()
        fare = Decimal(str(request.data.get('fare', '200.00')))
        offer = PromoOffer.objects.filter(code__iexact=code, is_active=True).first()
        if not offer or not offer.is_valid_now():
            return Response({'valid': False, 'detail': 'Invalid or expired promo code.'}, status=400)
        discount = offer.calculate_discount(fare)
        return Response(
            {
                'valid': True,
                'offer': PromoOfferSerializer(offer).data,
                'discount_amount': str(discount),
                'final_fare': str(max(fare - discount, Decimal('0.00'))),
            }
        )


class EmergencyContactListCreateView(generics.ListCreateAPIView):
    serializer_class = EmergencyContactSerializer

    def get_queryset(self):
        return EmergencyContact.objects.filter(user=self.request.user)

    def list(self, request, *args, **kwargs):
        return Response(
            {
                'auto_share_trips': request.user.auto_share_trips,
                'contacts': EmergencyContactSerializer(self.get_queryset(), many=True).data,
            }
        )

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class AutoShareTripsView(APIView):
    def patch(self, request):
        if 'auto_share_trips' not in request.data:
            return Response({'detail': 'auto_share_trips is required.'}, status=status.HTTP_400_BAD_REQUEST)
        value = request.data.get('auto_share_trips')
        if isinstance(value, str):
            value = value.strip().lower() in ('true', '1', 'yes', 'on')
        request.user.auto_share_trips = bool(value)
        request.user.save(update_fields=['auto_share_trips', 'updated_at'])
        return Response({'auto_share_trips': request.user.auto_share_trips})


class EmergencyContactDetailView(generics.DestroyAPIView):
    serializer_class = EmergencyContactSerializer

    def get_queryset(self):
        return EmergencyContact.objects.filter(user=self.request.user)


class SafetySOSView(APIView):
    def post(self, request):
        lat = request.data.get('latitude', request.user.current_lat)
        lng = request.data.get('longitude', request.user.current_lng)
        contacts_count = EmergencyContact.objects.filter(user=request.user).count()
        Notification.objects.create(
            user=request.user,
            notification_type='safety',
            title='SOS Alert Triggered',
            body=f'Emergency alert sent with your location ({lat}, {lng}) to {contacts_count} contact(s) and XlivGo Safety Team.',
        )
        return Response(
            {
                'message': 'SOS alert triggered. XlivGo Safety Team and your emergency contacts have been notified.',
                'notified_contacts': contacts_count,
            }
        )


class HelpCenterView(APIView):
    TOPICS = [
        {'id': 'trip_issues', 'title': 'Trip issues & refunds', 'icon': 'car'},
        {'id': 'payments_promos', 'title': 'Payments & promos', 'icon': 'card'},
        {'id': 'account_profile', 'title': 'Account & profile', 'icon': 'user'},
        {'id': 'safety_incidents', 'title': 'Safety & incidents', 'icon': 'shield'},
        {'id': 'lost_item', 'title': 'Lost an item', 'icon': 'pin'},
    ]

    def get(self, request):
        q = request.query_params.get('q', '').strip().lower()
        topics = [t for t in self.TOPICS if not q or q in t['title'].lower()]
        last_ride = Ride.objects.filter(user=request.user).order_by('-created_at').first()
        last_trip = None
        if last_ride:
            last_trip = {
                'id': last_ride.id,
                'route': f'{last_ride.pickup_address} to {last_ride.dropoff_address}',
                'fare': str(last_ride.total_fare),
            }
        return Response({'popular_topics': topics, 'last_trip': last_trip})


class SupportTicketListCreateView(generics.ListCreateAPIView):
    serializer_class = SupportTicketSerializer

    def get_queryset(self):
        return SupportTicket.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class SupportChatView(APIView):
    QUICK_REPLIES = ['Get a refund', 'Talk to agent']

    def _fmt(self, msg):
        local_dt = timezone.localtime(msg.created_at)
        return {
            'id': msg.id,
            'sender': msg.sender,
            'message': msg.message,
            'time': local_dt.strftime('%I:%M %p').lstrip('0'),
        }

    def _auto_reply(self, text: str) -> str:
        lower = text.lower()
        if any(k in lower for k in ['refund', 'charged', 'overcharged', 'twice', 'money']):
            return 'Sorry about that! Which trip was it?'
        if any(k in lower for k in ['agent', 'human', 'call', 'talk']):
            return 'Connecting you to a live support agent now. Replies in minutes.'
        return 'Thanks for reaching out! Our support team has received your message and will reply shortly.'

    def get(self, request):
        msgs = SupportMessage.objects.filter(user=request.user)
        if not msgs.exists():
            name = request.user.first_name or 'there'
            SupportMessage.objects.create(
                user=request.user,
                sender='support',
                message=f'Hi {name}, how can we help today?',
            )
            msgs = SupportMessage.objects.filter(user=request.user)

        return Response(
            {
                'support_name': 'XlivGo Support',
                'status': 'Online · replies in minutes',
                'quick_replies': self.QUICK_REPLIES,
                'messages': [self._fmt(m) for m in msgs],
            }
        )

    def post(self, request):
        text = str(request.data.get('message', '')).strip()
        if not text:
            return Response({'detail': 'message is required.'}, status=status.HTTP_400_BAD_REQUEST)

        user_msg = SupportMessage.objects.create(user=request.user, sender='user', message=text)
        bot_msg = SupportMessage.objects.create(
            user=request.user, sender='support', message=self._auto_reply(text)
        )
        return Response(
            {
                'user_message': self._fmt(user_msg),
                'reply': self._fmt(bot_msg),
            },
            status=status.HTTP_201_CREATED,
        )
