import random
import string
import uuid
from decimal import Decimal

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


def generate_referral_code():
    suffix = ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
    return f'ZIPO{suffix}'


def generate_ride_pin():
    return ''.join(random.choices(string.digits, k=4))


class User(AbstractUser):
    AUTH_PROVIDER_CHOICES = [
        ('phone', 'Phone'),
        ('google', 'Google'),
        ('apple', 'Apple'),
    ]

    country_code = models.CharField(max_length=8, default='+91')
    phone_number = models.CharField(max_length=20, unique=True, null=True, blank=True)
    profile_photo = models.ImageField(upload_to='profiles/', null=True, blank=True)
    rating = models.DecimalField(max_digits=3, decimal_places=2, default=Decimal('5.00'))

    is_phone_verified = models.BooleanField(default=False)
    is_profile_completed = models.BooleanField(default=False)
    accepted_terms = models.BooleanField(default=False)
    auth_provider = models.CharField(max_length=20, choices=AUTH_PROVIDER_CHOICES, default='phone')

    location_permission_granted = models.BooleanField(default=False)
    current_lat = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    current_lng = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)

    referral_code = models.CharField(max_length=16, unique=True, default=generate_referral_code)
    referred_by = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True, related_name='referrals'
    )

    is_zipo_one_member = models.BooleanField(default=False)
    zipo_one_plan = models.CharField(max_length=20, blank=True, default='')
    zipo_one_expires_at = models.DateTimeField(null=True, blank=True)
    auto_share_trips = models.BooleanField(default=True)

    push_notifications_enabled = models.BooleanField(default=True)
    promo_notifications_enabled = models.BooleanField(default=True)
    dark_mode_enabled = models.BooleanField(default=False)
    location_sharing_enabled = models.BooleanField(default=True)
    language = models.CharField(max_length=30, default='English')
    fcm_token = models.CharField(max_length=255, blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def full_name(self):
        return f'{self.first_name} {self.last_name}'.strip()

    def __str__(self):
        return f'{self.full_name} ({self.phone_number or self.username})'


class OTPVerification(models.Model):
    country_code = models.CharField(max_length=8, default='+91')
    phone_number = models.CharField(max_length=20, db_index=True)
    otp_code = models.CharField(max_length=4)
    is_verified = models.BooleanField(default=False)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def is_expired(self):
        return timezone.now() > self.expires_at

    def __str__(self):
        return f'{self.country_code} {self.phone_number} - {self.otp_code}'


class VehicleCategory(models.Model):
    name = models.CharField(max_length=50, unique=True)
    slug = models.SlugField(max_length=50, unique=True)
    description = models.CharField(max_length=150, blank=True)
    icon_name = models.CharField(max_length=50, default='car')
    base_fare = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('40.00'))
    per_km_rate = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('14.00'))
    per_min_rate = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('2.00'))
    minimum_fare = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('50.00'))
    capacity = models.PositiveSmallIntegerField(default=4)
    eta_minutes = models.PositiveSmallIntegerField(default=3)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'id']
        verbose_name_plural = 'Vehicle categories'

    def __str__(self):
        return self.name


class Driver(models.Model):
    VEHICLE_TYPE_CHOICES = [
        ('car', 'Car'),
        ('auto', 'Auto'),
        ('bike', 'Bike'),
    ]

    APPROVAL_STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('under_review', 'Under Review'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]

    INSPECTION_STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('scheduled', 'Scheduled'),
        ('completed', 'Completed'),
    ]

    user = models.OneToOneField(
        User, on_delete=models.CASCADE, null=True, blank=True, related_name='driver_profile'
    )
    full_name = models.CharField(max_length=100, blank=True, default='')
    country_code = models.CharField(max_length=8, default='+91')
    phone_number = models.CharField(max_length=20, unique=True)
    email = models.EmailField(blank=True)
    city = models.CharField(max_length=100, blank=True)
    referral_code_used = models.CharField(max_length=30, blank=True)
    profile_photo = models.ImageField(upload_to='drivers/', null=True, blank=True)
    rating = models.DecimalField(max_digits=3, decimal_places=2, default=Decimal('4.90'))
    total_trips = models.PositiveIntegerField(default=0)

    vehicle_category = models.ForeignKey(
        VehicleCategory, on_delete=models.PROTECT, null=True, blank=True, related_name='drivers'
    )
    vehicle_type = models.CharField(max_length=20, choices=VEHICLE_TYPE_CHOICES, default='car')
    vehicle_model = models.CharField(max_length=100, blank=True)
    vehicle_year = models.PositiveSmallIntegerField(null=True, blank=True)
    vehicle_color = models.CharField(max_length=40, default='White')
    plate_number = models.CharField(max_length=25, unique=True, null=True, blank=True)
    seats = models.CharField(max_length=10, default='4')

    onboarding_step = models.PositiveSmallIntegerField(default=1)
    approval_status = models.CharField(
        max_length=20, choices=APPROVAL_STATUS_CHOICES, default='pending'
    )
    documents_verified = models.BooleanField(default=False)
    background_check_completed = models.BooleanField(default=False)
    vehicle_inspection_status = models.CharField(
        max_length=20, choices=INSPECTION_STATUS_CHOICES, default='pending'
    )
    vehicle_inspection_date = models.DateTimeField(null=True, blank=True)

    wallet_balance = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    online_hours_today = models.DecimalField(max_digits=4, decimal_places=1, default=Decimal('0.0'))
    tips_total = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))

    current_lat = models.DecimalField(max_digits=9, decimal_places=6, default=Decimal('9.931233'))
    current_lng = models.DecimalField(max_digits=9, decimal_places=6, default=Decimal('76.267304'))
    heading = models.FloatField(default=0.0)
    is_online = models.BooleanField(default=False)
    is_available = models.BooleanField(default=True)
    fcm_token = models.CharField(max_length=255, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.full_name} ({self.plate_number or self.phone_number})'

    @property
    def actual_rating(self):
        from .utils import get_driver_actual_rating
        return get_driver_actual_rating(self)


class DriverDocument(models.Model):
    DOC_TYPE_CHOICES = [
        ('driving_licence', 'Driving Licence'),
        ('vehicle_rc', 'Vehicle RC'),
        ('vehicle_insurance', 'Vehicle Insurance'),
        ('aadhaar_id', 'Aadhaar / ID Proof'),
        ('profile_photo', 'Profile Photo'),
    ]

    STATUS_CHOICES = [
        ('required', 'Required'),
        ('uploaded', 'Uploaded'),
        ('verified', 'Verified'),
        ('rejected', 'Rejected'),
    ]

    driver = models.ForeignKey(Driver, on_delete=models.CASCADE, related_name='documents')
    doc_type = models.CharField(max_length=30, choices=DOC_TYPE_CHOICES)
    document_file = models.FileField(upload_to='driver_docs/', null=True, blank=True)
    valid_till = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='uploaded')
    rejection_reason = models.CharField(max_length=255, blank=True)
    uploaded_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('driver', 'doc_type')

    def __str__(self):
        return f'{self.driver.full_name} - {self.get_doc_type_display()} ({self.status})'


class DriverBankAccount(models.Model):
    driver = models.ForeignKey(Driver, on_delete=models.CASCADE, related_name='bank_accounts')
    account_holder_name = models.CharField(max_length=120)
    bank_name = models.CharField(max_length=100, default='HDFC Bank')
    account_number = models.CharField(max_length=32)
    ifsc_code = models.CharField(max_length=20)
    upi_id = models.CharField(max_length=100, blank=True)
    is_primary = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def masked_account(self):
        digits = ''.join(ch for ch in self.account_number if ch.isdigit())
        return f'{self.bank_name} •••• {digits[-4:]}' if len(digits) >= 4 else self.bank_name

    def __str__(self):
        return f'{self.driver.full_name} - {self.masked_account}'


class DriverPayout(models.Model):
    PAYOUT_TYPE_CHOICES = [
        ('weekly', 'Weekly payout'),
        ('instant', 'Instant cash out'),
    ]

    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('processing', 'Processing'),
        ('paid', 'Paid'),
        ('failed', 'Failed'),
    ]

    driver = models.ForeignKey(Driver, on_delete=models.CASCADE, related_name='payouts')
    bank_account = models.ForeignKey(
        DriverBankAccount, on_delete=models.SET_NULL, null=True, blank=True
    )
    payout_type = models.CharField(max_length=20, choices=PAYOUT_TYPE_CHOICES, default='instant')
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.driver.full_name} - ₹{self.amount} ({self.status})'


class DriverIncentive(models.Model):
    INCENTIVE_TYPE_CHOICES = [
        ('weekly_quest', 'Weekly Quest'),
        ('peak_hour', 'Peak Hour'),
        ('streak', 'Trip Streak'),
    ]

    title = models.CharField(max_length=120)
    subtitle = models.CharField(max_length=200, blank=True)
    incentive_type = models.CharField(max_length=20, choices=INCENTIVE_TYPE_CHOICES, default='weekly_quest')
    target_trips = models.PositiveIntegerField(default=20)
    bonus_amount = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0.00'))
    multiplier = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    time_window = models.CharField(max_length=80, blank=True)
    valid_until = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['incentive_type', '-created_at']

    def __str__(self):
        return f'{self.title} ({self.get_incentive_type_display()})'


class SavedPlace(models.Model):
    PLACE_TYPE_CHOICES = [
        ('home', 'Home'),
        ('work', 'Work'),
        ('saved', 'Saved'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='saved_places')
    label = models.CharField(max_length=60)
    place_type = models.CharField(max_length=20, choices=PLACE_TYPE_CHOICES, default='saved')
    address = models.CharField(max_length=255)
    latitude = models.DecimalField(max_digits=9, decimal_places=6)
    longitude = models.DecimalField(max_digits=9, decimal_places=6)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['place_type', '-created_at']

    def __str__(self):
        return f'{self.user.full_name} - {self.label}'


class PromoOffer(models.Model):
    DISCOUNT_TYPE_CHOICES = [
        ('percentage', 'Percentage'),
        ('flat', 'Flat Amount'),
    ]

    code = models.CharField(max_length=30, unique=True)
    title = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    discount_type = models.CharField(max_length=20, choices=DISCOUNT_TYPE_CHOICES, default='percentage')
    discount_value = models.DecimalField(max_digits=8, decimal_places=2)
    max_discount = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    min_ride_fare = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0.00'))
    max_uses_per_user = models.PositiveIntegerField(default=3)
    valid_from = models.DateTimeField(default=timezone.now)
    valid_until = models.DateTimeField()
    is_active = models.BooleanField(default=True)
    is_featured = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-is_featured', '-created_at']

    def is_valid_now(self):
        now = timezone.now()
        return self.is_active and self.valid_from <= now <= self.valid_until

    def calculate_discount(self, fare: Decimal) -> Decimal:
        if fare < self.min_ride_fare:
            return Decimal('0.00')
        if self.discount_type == 'percentage':
            discount = (fare * self.discount_value / Decimal('100')).quantize(Decimal('0.01'))
            if self.max_discount is not None:
                discount = min(discount, self.max_discount)
        else:
            discount = min(self.discount_value, fare)
        return discount

    def __str__(self):
        return f'{self.code} - {self.title}'


class Ride(models.Model):
    STATUS_CHOICES = [
        ('scheduled', 'Scheduled'),
        ('searching', 'Searching Driver'),
        ('accepted', 'Driver Accepted'),
        ('arriving', 'Driver Arriving'),
        ('in_progress', 'In Progress'),
        ('completed', 'Completed'),
        ('cancelled', 'Cancelled'),
    ]

    PAYMENT_METHOD_CHOICES = [
        ('wallet', 'Zipo Cash'),
        ('card', 'Card'),
        ('upi', 'UPI'),
        ('cash', 'Cash'),
    ]

    PAYMENT_STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('paid', 'Paid'),
        ('refunded', 'Refunded'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='rides')
    driver = models.ForeignKey(Driver, on_delete=models.SET_NULL, null=True, blank=True, related_name='rides')
    vehicle_category = models.ForeignKey(VehicleCategory, on_delete=models.PROTECT, related_name='rides')

    pickup_address = models.CharField(max_length=255)
    pickup_lat = models.DecimalField(max_digits=9, decimal_places=6)
    pickup_lng = models.DecimalField(max_digits=9, decimal_places=6)

    dropoff_address = models.CharField(max_length=255)
    dropoff_lat = models.DecimalField(max_digits=9, decimal_places=6)
    dropoff_lng = models.DecimalField(max_digits=9, decimal_places=6)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='searching')
    scheduled_at = models.DateTimeField(null=True, blank=True)

    distance_km = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal('5.00'))
    duration_min = models.PositiveIntegerField(default=15)
    base_fare = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0.00'))
    discount_amount = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0.00'))
    tip_amount = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0.00'))
    total_fare = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0.00'))

    promo_offer = models.ForeignKey(PromoOffer, on_delete=models.SET_NULL, null=True, blank=True)
    payment_method_type = models.CharField(max_length=20, choices=PAYMENT_METHOD_CHOICES, default='wallet')
    payment_status = models.CharField(max_length=20, choices=PAYMENT_STATUS_CHOICES, default='pending')

    ride_pin = models.CharField(max_length=4, default=generate_ride_pin)
    user_rating_given = models.PositiveSmallIntegerField(null=True, blank=True)
    user_feedback = models.TextField(blank=True)
    driver_rating_given = models.PositiveSmallIntegerField(null=True, blank=True)
    driver_tags = models.CharField(max_length=255, blank=True, default='')
    driver_feedback = models.TextField(blank=True, default='')
    cancellation_reason = models.CharField(max_length=255, blank=True)

    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'Ride #{self.id} - {self.user.full_name} to {self.dropoff_address} ({self.status})'


class Wallet(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='wallet')
    balance = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    currency = models.CharField(max_length=10, default='INR')
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'{self.user.full_name} Wallet - ₹{self.balance}'


class WalletTransaction(models.Model):
    TRANSACTION_TYPE_CHOICES = [
        ('credit', 'Credit'),
        ('debit', 'Debit'),
    ]

    wallet = models.ForeignKey(Wallet, on_delete=models.CASCADE, related_name='transactions')
    ride = models.ForeignKey(Ride, on_delete=models.SET_NULL, null=True, blank=True, related_name='wallet_transactions')
    title = models.CharField(max_length=120)
    transaction_type = models.CharField(max_length=10, choices=TRANSACTION_TYPE_CHOICES)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    reference_id = models.CharField(max_length=64, default=uuid.uuid4)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        sign = '+' if self.transaction_type == 'credit' else '-'
        return f'{self.title} ({sign}₹{self.amount})'


class PaymentMethod(models.Model):
    METHOD_TYPE_CHOICES = [
        ('card', 'Card'),
        ('upi', 'UPI'),
        ('cash', 'Cash'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='payment_methods')
    method_type = models.CharField(max_length=20, choices=METHOD_TYPE_CHOICES)
    brand = models.CharField(max_length=40, blank=True)
    last4 = models.CharField(max_length=4, blank=True)
    expiry_month = models.PositiveSmallIntegerField(null=True, blank=True)
    expiry_year = models.PositiveSmallIntegerField(null=True, blank=True)
    card_holder_name = models.CharField(max_length=100, blank=True)
    upi_id = models.CharField(max_length=100, blank=True)
    is_default = models.BooleanField(default=False)
    is_verified = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-is_default', '-created_at']

    @property
    def display_label(self):
        if self.method_type == 'card':
            return f'{self.brand or "Card"} •••• {self.last4}'
        if self.method_type == 'upi':
            return f'UPI · {self.upi_id}'
        return 'Cash'

    def __str__(self):
        return f'{self.user.full_name} - {self.display_label}'


class Notification(models.Model):
    NOTIFICATION_TYPE_CHOICES = [
        ('receipt', 'Receipt'),
        ('promo', 'Promo'),
        ('safety', 'Safety'),
        ('referral', 'Referral'),
        ('payment', 'Payment'),
        ('ride', 'Ride'),
        ('general', 'General'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notifications')
    notification_type = models.CharField(max_length=20, choices=NOTIFICATION_TYPE_CHOICES, default='general')
    title = models.CharField(max_length=150)
    body = models.TextField()
    is_read = models.BooleanField(default=False)
    related_ride = models.ForeignKey(Ride, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.user.full_name} - {self.title}'


class EmergencyContact(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='emergency_contacts')
    name = models.CharField(max_length=100)
    phone_number = models.CharField(max_length=20)
    relationship = models.CharField(max_length=50, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name} ({self.phone_number})'


class SupportTicket(models.Model):
    STATUS_CHOICES = [
        ('open', 'Open'),
        ('in_progress', 'In Progress'),
        ('resolved', 'Resolved'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='support_tickets')
    ride = models.ForeignKey(Ride, on_delete=models.SET_NULL, null=True, blank=True)
    subject = models.CharField(max_length=150)
    message = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='open')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'Ticket #{self.id} - {self.subject}'


class SupportMessage(models.Model):
    SENDER_CHOICES = [
        ('user', 'User'),
        ('support', 'Support'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='support_messages')
    sender = models.CharField(max_length=10, choices=SENDER_CHOICES, default='user')
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'{self.user.full_name} ({self.sender}): {self.message[:40]}'


class RideMessage(models.Model):
    SENDER_CHOICES = [
        ('user', 'User'),
        ('driver', 'Driver'),
    ]

    ride = models.ForeignKey(Ride, on_delete=models.CASCADE, related_name='messages')
    sender = models.CharField(max_length=10, choices=SENDER_CHOICES)
    message = models.TextField()
    is_seen = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'Ride #{self.ride_id} ({self.sender}): {self.message[:40]}'
