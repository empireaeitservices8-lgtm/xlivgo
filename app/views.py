import random
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from .models import (
    Driver,
    EmergencyContact,
    Notification,
    OTPVerification,
    PaymentMethod,
    PromoOffer,
    Ride,
    SavedPlace,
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
    RideCancelSerializer,
    RideCreateSerializer,
    RideEstimateSerializer,
    RideRateSerializer,
    RideSerializer,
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
from .utils import estimate_ride_fare, haversine_km


def get_tokens_for_user(user):
    refresh = RefreshToken.for_user(user)
    return {
        'refresh': str(refresh),
        'access': str(refresh.access_token),
    }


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
        country_code = serializer.validated_data['country_code']
        phone_number = serializer.validated_data['phone_number']

        otp_code = f'{random.randint(1000, 9999)}'
        expires_at = timezone.now() + timedelta(minutes=5)

        OTPVerification.objects.create(
            country_code=country_code,
            phone_number=phone_number,
            otp_code=otp_code,
            expires_at=expires_at,
        )

        payload = {
            'message': f'4-digit verification code sent to {country_code} {phone_number}',
            'country_code': country_code,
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
        country_code = serializer.validated_data['country_code']
        phone_number = serializer.validated_data['phone_number']
        otp_code = serializer.validated_data['otp_code']

        otp_record = OTPVerification.objects.filter(
            country_code=country_code,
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
                'country_code': country_code,
                'is_phone_verified': True,
                'auth_provider': 'phone',
            },
        )
        if not created and not user.is_phone_verified:
            user.is_phone_verified = True
            user.save(update_fields=['is_phone_verified'])

        ensure_wallet(user)
        tokens = get_tokens_for_user(user)
        return Response(
            {
                'message': 'Phone number verified successfully.',
                'is_new_user': created or not user.is_profile_completed,
                'tokens': tokens,
                'user': UserProfileSerializer(user).data,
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

        ensure_wallet(user)
        tokens = get_tokens_for_user(user)
        return Response(
            {
                'message': f'Signed in with {provider.title()}.',
                'is_new_user': created or not user.is_profile_completed,
                'tokens': tokens,
                'user': UserProfileSerializer(user).data,
            },
            status=status.HTTP_200_OK,
        )


class CompleteProfileView(APIView):
    def post(self, request):
        serializer = CompleteProfileSerializer(request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        user = serializer.save(is_profile_completed=True)
        ensure_wallet(user)
        return Response(
            {
                'message': 'Profile setup completed.',
                'user': UserProfileSerializer(user).data,
            },
            status=status.HTTP_200_OK,
        )


class LogoutView(APIView):
    def post(self, request):
        return Response({'message': 'Logged out successfully.'}, status=status.HTTP_200_OK)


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
                    'current_lat': request.user.current_lat,
                    'current_lng': request.user.current_lng,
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
                    'distance_km': str(distance_km),
                    'duration_min': duration_min,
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
        return Response(RideSerializer(rides, many=True).data)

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
        if scheduled_at:
            ride_status = 'scheduled'
            driver = None
        else:
            driver = Driver.objects.filter(
                vehicle_category=category, is_online=True, is_available=True
            ).first()
            if not driver:
                driver = Driver.objects.filter(is_online=True, is_available=True).first()
            ride_status = 'accepted' if driver else 'searching'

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

        return Response(RideSerializer(ride).data, status=status.HTTP_201_CREATED)


class RideDetailView(generics.RetrieveAPIView):
    serializer_class = RideSerializer

    def get_queryset(self):
        return Ride.objects.filter(user=self.request.user).select_related(
            'vehicle_category', 'driver', 'promo_offer'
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
    def post(self, request, pk):
        ride = get_object_or_404(Ride, pk=pk, user=request.user)
        serializer = RideRateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ride.user_rating_given = serializer.validated_data['rating']
        ride.user_feedback = serializer.validated_data['feedback']
        ride.save(update_fields=['user_rating_given', 'user_feedback', 'updated_at'])
        return Response(
            {'message': 'Thanks for rating your ride!', 'ride': RideSerializer(ride).data}
        )


# -------------------------
# 4. WALLET & PAYMENT METHODS
# -------------------------


class WalletDashboardView(APIView):
    def get(self, request):
        wallet = ensure_wallet(request.user)
        payment_methods = PaymentMethod.objects.filter(user=request.user)
        transactions = wallet.transactions.all()[:20]
        return Response(
            {
                'wallet': WalletSerializer(wallet).data,
                'payment_methods': PaymentMethodSerializer(payment_methods, many=True).data,
                'recent_transactions': WalletTransactionSerializer(transactions, many=True).data,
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
                'message': f'₹{amount} added to Zipo Cash.',
                'wallet': WalletSerializer(wallet).data,
                'transaction': WalletTransactionSerializer(txn).data,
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

    def get_object(self):
        return self.request.user


class JoinZipoOneView(APIView):
    def post(self, request):
        user = request.user
        user.is_zipo_one_member = True
        user.zipo_one_expires_at = timezone.now() + timedelta(days=30)
        user.save(update_fields=['is_zipo_one_member', 'zipo_one_expires_at', 'updated_at'])
        Notification.objects.create(
            user=user,
            notification_type='promo',
            title='Welcome to Zipo One!',
            body='You now save 10% on every ride for the next 30 days.',
        )
        return Response(
            {
                'message': 'Welcome to Zipo One! Save 10% on every ride.',
                'is_zipo_one_member': user.is_zipo_one_member,
                'zipo_one_expires_at': user.zipo_one_expires_at,
            }
        )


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
                'share_message': f'Join Zipo using my code {user.referral_code} and we both earn ₹100!',
            }
        )


class SavedPlaceListCreateView(generics.ListCreateAPIView):
    serializer_class = SavedPlaceSerializer

    def get_queryset(self):
        return SavedPlace.objects.filter(user=self.request.user)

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

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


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
            body=f'Emergency alert sent with your location ({lat}, {lng}) to {contacts_count} contact(s) and Zipo Safety Team.',
        )
        return Response(
            {
                'message': 'SOS alert triggered. Zipo Safety Team and your emergency contacts have been notified.',
                'notified_contacts': contacts_count,
            }
        )


class SupportTicketListCreateView(generics.ListCreateAPIView):
    serializer_class = SupportTicketSerializer

    def get_queryset(self):
        return SupportTicket.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)
