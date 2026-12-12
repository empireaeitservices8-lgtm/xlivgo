from decimal import Decimal
from rest_framework import serializers

from .models import (
    Driver,
    EmergencyContact,
    Notification,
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


from .utils import get_driver_actual_rating, get_user_actual_rating


class SendOTPSerializer(serializers.Serializer):
    phone_number = serializers.CharField(max_length=20)

    def validate_phone_number(self, value):
        cleaned = ''.join(ch for ch in value if ch.isdigit())
        if len(cleaned) < 8 or len(cleaned) > 15:
            raise serializers.ValidationError('Enter a valid mobile number.')
        return cleaned


class VerifyOTPSerializer(serializers.Serializer):
    phone_number = serializers.CharField(max_length=20)
    otp_code = serializers.CharField(min_length=4, max_length=4)
    fcm_token = serializers.CharField(max_length=255, required=False, allow_blank=True, default='')

    def validate_phone_number(self, value):
        return ''.join(ch for ch in value if ch.isdigit())


class SocialLoginSerializer(serializers.Serializer):
    provider = serializers.ChoiceField(choices=['google', 'apple'])
    email = serializers.EmailField()
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default='')
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default='')
    provider_token = serializers.CharField(required=False, allow_blank=True, default='')
    fcm_token = serializers.CharField(max_length=255, required=False, allow_blank=True, default='')


class CompleteProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['first_name', 'last_name', 'email', 'profile_photo', 'accepted_terms', 'fcm_token']

    def validate_accepted_terms(self, value):
        if not value:
            raise serializers.ValidationError('You must agree to the Terms of Service and Privacy Policy.')
        return value


class UserProfileSerializer(serializers.ModelSerializer):
    full_name = serializers.ReadOnlyField()
    rating = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id',
            'first_name',
            'last_name',
            'full_name',
            'phone_number',
            'email',
            'profile_photo',
            'rating',
            'is_zipo_one_member',
        ]
        read_only_fields = [
            'id',
            'phone_number',
            'rating',
            'is_zipo_one_member',
        ]

    def get_rating(self, obj):
        return get_user_actual_rating(obj)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if data.get('rating') is None:
            data.pop('rating', None)
        return data


class LocationUpdateSerializer(serializers.Serializer):
    latitude = serializers.DecimalField(max_digits=9, decimal_places=6, required=False)
    longitude = serializers.DecimalField(max_digits=9, decimal_places=6, required=False)
    location_permission_granted = serializers.BooleanField(default=True)


class VehicleCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = VehicleCategory
        fields = ['id', 'name', 'description', 'capacity', 'eta_minutes']


class DriverSerializer(serializers.ModelSerializer):
    rating = serializers.SerializerMethodField()

    class Meta:
        model = Driver
        fields = [
            'id',
            'full_name',
            'phone_number',
            'rating',
            'vehicle_model',
            'vehicle_color',
            'plate_number',
            'current_lat',
            'current_lng',
            'heading',
        ]

    def get_rating(self, obj):
        return get_driver_actual_rating(obj)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if data.get('rating') is None:
            data.pop('rating', None)
        return data


class SavedPlaceSerializer(serializers.ModelSerializer):
    class Meta:
        model = SavedPlace
        fields = ['id', 'label', 'place_type', 'address', 'latitude', 'longitude']
        read_only_fields = ['id']


class PromoOfferSerializer(serializers.ModelSerializer):
    class Meta:
        model = PromoOffer
        fields = ['id', 'code', 'title', 'description', 'discount_type', 'discount_value']


class RideEstimateSerializer(serializers.Serializer):
    pickup_lat = serializers.DecimalField(max_digits=9, decimal_places=6)
    pickup_lng = serializers.DecimalField(max_digits=9, decimal_places=6)
    dropoff_lat = serializers.DecimalField(max_digits=9, decimal_places=6)
    dropoff_lng = serializers.DecimalField(max_digits=9, decimal_places=6)
    promo_code = serializers.CharField(max_length=30, required=False, allow_blank=True)


class RideCreateSerializer(serializers.Serializer):
    vehicle_category_id = serializers.IntegerField()
    pickup_address = serializers.CharField(max_length=255)
    pickup_lat = serializers.DecimalField(max_digits=9, decimal_places=6)
    pickup_lng = serializers.DecimalField(max_digits=9, decimal_places=6)
    dropoff_address = serializers.CharField(max_length=255)
    dropoff_lat = serializers.DecimalField(max_digits=9, decimal_places=6)
    dropoff_lng = serializers.DecimalField(max_digits=9, decimal_places=6)
    scheduled_at = serializers.DateTimeField(required=False, allow_null=True)
    promo_code = serializers.CharField(max_length=30, required=False, allow_blank=True)
    payment_method_type = serializers.ChoiceField(
        choices=['wallet', 'card', 'upi', 'cash'], default='wallet'
    )


class RideSerializer(serializers.ModelSerializer):
    category = serializers.SerializerMethodField()
    driver = serializers.SerializerMethodField()
    promo_code = serializers.SerializerMethodField()

    class Meta:
        model = Ride
        fields = [
            'id',
            'status',
            'ride_pin',
            'category',
            'driver',
            'pickup_address',
            'pickup_lat',
            'pickup_lng',
            'dropoff_address',
            'dropoff_lat',
            'dropoff_lng',
            'distance_km',
            'duration_min',
            'discount_amount',
            'total_fare',
            'promo_code',
            'payment_method_type',
            'scheduled_at',
            'user_rating_given',
            'user_feedback',
            'cancellation_reason',
        ]

    def get_promo_code(self, obj):
        return obj.promo_offer.code if obj.promo_offer else None

    def get_category(self, obj):
        return obj.vehicle_category.name if obj.vehicle_category else None

    def get_driver(self, obj):
        if not obj.driver:
            return None
        drv_data = {
            'id': obj.driver_id,
            'name': obj.driver.full_name,
            'phone_number': obj.driver.phone_number,
            'vehicle': f'{obj.driver.vehicle_color} {obj.driver.vehicle_model}'.strip(),
            'plate_number': obj.driver.plate_number,
        }
        actual_rating = get_driver_actual_rating(obj.driver)
        if actual_rating is not None:
            drv_data['rating'] = actual_rating
        return drv_data

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if data.get('discount_amount') in (None, '0.00', '0'):
            data.pop('discount_amount', None)
        for opt in ('driver', 'promo_code', 'scheduled_at', 'user_rating_given', 'user_feedback', 'cancellation_reason'):
            if data.get(opt) in (None, ''):
                data.pop(opt, None)
        return data


class RideActivityListSerializer(serializers.ModelSerializer):
    destination = serializers.CharField(source='dropoff_address', read_only=True)
    date_time = serializers.SerializerMethodField()
    category = serializers.CharField(source='vehicle_category.name', read_only=True)
    fare = serializers.DecimalField(source='total_fare', max_digits=8, decimal_places=2, read_only=True)

    class Meta:
        model = Ride
        fields = ['id', 'destination', 'date_time', 'category', 'fare', 'status']

    def get_date_time(self, obj):
        dt = obj.scheduled_at or obj.completed_at or obj.created_at
        if not dt:
            return ''
        from django.utils import timezone
        local_dt = timezone.localtime(dt)
        return local_dt.strftime('%d %b · %I:%M %p').lstrip('0').replace(' · 0', ' · ')


class RideTripDetailSerializer(serializers.ModelSerializer):
    date = serializers.SerializerMethodField()
    fare = serializers.DecimalField(source='total_fare', max_digits=8, decimal_places=2, read_only=True)
    payment_method = serializers.SerializerMethodField()
    driver = serializers.SerializerMethodField()

    class Meta:
        model = Ride
        fields = [
            'id',
            'date',
            'status',
            'ride_pin',
            'pickup_address',
            'pickup_lat',
            'pickup_lng',
            'dropoff_address',
            'dropoff_lat',
            'dropoff_lng',
            'driver',
            'fare',
            'payment_method',
            'distance_km',
            'duration_min',
        ]

    def get_date(self, obj):
        dt = obj.scheduled_at or obj.completed_at or obj.created_at
        if not dt:
            return ''
        from django.utils import timezone
        return timezone.localtime(dt).strftime('%d %b').lstrip('0')

    def get_driver(self, obj):
        if not obj.driver:
            return None
        vehicle_parts = [p for p in [f'{obj.driver.vehicle_color} {obj.driver.vehicle_model}'.strip(), obj.driver.plate_number] if p]
        drv_data = {
            'name': obj.driver.full_name,
            'phone_number': obj.driver.phone_number,
            'total_trips': obj.driver.total_trips,
            'vehicle': ' · '.join(vehicle_parts),
            'latitude': str(obj.driver.current_lat),
            'longitude': str(obj.driver.current_lng),
        }
        actual_rating = get_driver_actual_rating(obj.driver)
        if actual_rating is not None:
            drv_data['rating'] = actual_rating
        if obj.user_rating_given is not None:
            drv_data['rating_given'] = obj.user_rating_given
        return drv_data

    def get_payment_method(self, obj):
        if obj.payment_method_type in ('card', 'upi'):
            pm = PaymentMethod.objects.filter(
                user=obj.user, method_type=obj.payment_method_type
            ).first()
            if pm:
                return pm.display_label
        return obj.get_payment_method_type_display()


class RideRateSerializer(serializers.Serializer):
    rating = serializers.IntegerField(min_value=1, max_value=5)
    feedback = serializers.CharField(required=False, allow_blank=True, default='')


class RideCancelSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, default='Cancelled by rider')


class WalletTransactionSerializer(serializers.ModelSerializer):
    date = serializers.SerializerMethodField()

    class Meta:
        model = WalletTransaction
        fields = ['id', 'title', 'date', 'transaction_type', 'amount']

    def get_date(self, obj):
        from django.utils import timezone
        return timezone.localtime(obj.created_at).strftime('%d %b').lstrip('0')


class WalletSerializer(serializers.ModelSerializer):
    class Meta:
        model = Wallet
        fields = ['balance', 'currency']


class WalletTopUpSerializer(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal('10.00'))
    payment_method_id = serializers.IntegerField(required=False, allow_null=True)


class PaymentMethodSerializer(serializers.ModelSerializer):
    display_label = serializers.ReadOnlyField()
    card_number = serializers.CharField(write_only=True, required=False, allow_blank=True)
    expiry = serializers.CharField(write_only=True, required=False, allow_blank=True)
    cvv = serializers.CharField(write_only=True, required=False, allow_blank=True)
    name_on_card = serializers.CharField(write_only=True, required=False, allow_blank=True)

    class Meta:
        model = PaymentMethod
        fields = [
            'id',
            'method_type',
            'brand',
            'last4',
            'expiry_month',
            'expiry_year',
            'card_holder_name',
            'card_number',
            'expiry',
            'cvv',
            'name_on_card',
            'upi_id',
            'display_label',
            'is_default',
        ]
        read_only_fields = ['id']
        extra_kwargs = {
            'method_type': {'required': False, 'default': 'card'},
            'brand': {'write_only': True, 'required': False},
            'last4': {'write_only': True, 'required': False},
            'expiry_month': {'write_only': True, 'required': False},
            'expiry_year': {'write_only': True, 'required': False},
            'card_holder_name': {'write_only': True, 'required': False},
            'upi_id': {'write_only': True, 'required': False},
        }

    def validate(self, attrs):
        card_number = ''.join(ch for ch in attrs.pop('card_number', '') if ch.isdigit())
        expiry = attrs.pop('expiry', '').strip()
        attrs.pop('cvv', None)
        name_on_card = attrs.pop('name_on_card', '').strip()

        if card_number and not attrs.get('method_type'):
            attrs['method_type'] = 'card'

        method_type = attrs.get('method_type', 'card')
        attrs['method_type'] = method_type

        if method_type == 'card':
            if card_number:
                if len(card_number) < 12:
                    raise serializers.ValidationError({'card_number': 'Enter a valid card number.'})
                attrs['last4'] = card_number[-4:]
                if not attrs.get('brand'):
                    if card_number.startswith('4'):
                        attrs['brand'] = 'Visa'
                    elif card_number.startswith(('5', '2')):
                        attrs['brand'] = 'Mastercard'
                    elif card_number.startswith('6'):
                        attrs['brand'] = 'RuPay'
                    elif card_number.startswith('3'):
                        attrs['brand'] = 'Amex'
                    else:
                        attrs['brand'] = 'Card'
            if expiry and '/' in expiry:
                parts = expiry.split('/', 1)
                if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                    attrs['expiry_month'] = int(parts[0])
                    yr = int(parts[1])
                    attrs['expiry_year'] = 2000 + yr if yr < 100 else yr
            if name_on_card and not attrs.get('card_holder_name'):
                attrs['card_holder_name'] = name_on_card
            if not attrs.get('last4'):
                raise serializers.ValidationError({'last4': 'Card number or last4 is required for card.'})

        if method_type == 'upi' and not attrs.get('upi_id'):
            raise serializers.ValidationError({'upi_id': 'UPI ID is required for UPI payment method.'})
        return attrs


class NotificationSerializer(serializers.ModelSerializer):
    type = serializers.CharField(source='notification_type', read_only=True)
    time_label = serializers.SerializerMethodField()

    class Meta:
        model = Notification
        fields = ['id', 'type', 'title', 'body', 'time_label', 'is_read']

    def get_time_label(self, obj):
        from django.utils import timezone
        local_dt = timezone.localtime(obj.created_at)
        today = timezone.localdate()
        delta_days = (today - local_dt.date()).days
        if delta_days == 0:
            return local_dt.strftime('%I:%M %p').lstrip('0')
        if delta_days == 1:
            return 'Yesterday'
        return local_dt.strftime('%d %b').lstrip('0')


class EmergencyContactSerializer(serializers.ModelSerializer):
    masked_phone = serializers.SerializerMethodField()

    class Meta:
        model = EmergencyContact
        fields = ['id', 'name', 'relationship', 'phone_number', 'masked_phone']
        read_only_fields = ['id', 'masked_phone']

    def get_masked_phone(self, obj):
        digits = ''.join(ch for ch in obj.phone_number if ch.isdigit())
        if len(digits) >= 10:
            local = digits[-10:]
            return f'+91 {local[:2]}xxx xx{local[-3:]}'
        return obj.phone_number


class SupportTicketSerializer(serializers.ModelSerializer):
    class Meta:
        model = SupportTicket
        fields = ['id', 'ride', 'subject', 'message', 'status']
        read_only_fields = ['id', 'status']

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if data.get('ride') is None:
            data.pop('ride', None)
        return data

