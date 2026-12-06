from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.utils import timezone

from app.models import (
    Driver,
    EmergencyContact,
    Notification,
    PaymentMethod,
    PromoOffer,
    Ride,
    SavedPlace,
    User,
    VehicleCategory,
    Wallet,
    WalletTransaction,
)


class Command(BaseCommand):
    help = 'Seed initial Zipo User data and admin credentials'

    def handle(self, *args, **options):
        # 1. Superuser for Admin Panel
        admin_user, created = User.objects.get_or_create(
            username='admin',
            defaults={
                'email': 'admin@zipo.app',
                'first_name': 'Zipo',
                'last_name': 'Admin',
                'is_staff': True,
                'is_superuser': True,
                'is_profile_completed': True,
                'accepted_terms': True,
            },
        )
        admin_user.set_password('Admin@1234')
        admin_user.is_staff = True
        admin_user.is_superuser = True
        admin_user.save()
        Wallet.objects.get_or_create(user=admin_user)

        # 2. Sample Rider (Alex Morgan from screenshots)
        alex, _ = User.objects.get_or_create(
            phone_number='9876543210',
            defaults={
                'username': 'alex_morgan',
                'country_code': '+91',
                'first_name': 'Alex',
                'last_name': 'Morgan',
                'email': 'alex.morgan@email.com',
                'rating': Decimal('4.92'),
                'is_phone_verified': True,
                'is_profile_completed': True,
                'accepted_terms': True,
                'location_permission_granted': True,
                'current_lat': Decimal('9.931233'),
                'current_lng': Decimal('76.267304'),
                'referral_code': 'ZIPOALEX',
            },
        )
        alex.set_password('Alex@1234')
        alex.save()

        wallet, _ = Wallet.objects.get_or_create(user=alex)
        if wallet.balance == Decimal('0.00'):
            wallet.balance = Decimal('1250.00')
            wallet.save()

        # 3. Vehicle Categories
        categories_data = [
            ('Go', 'go', 'Affordable everyday rides', 'car', '40.00', '12.00', '1.50', '60.00', 4, 3, 1),
            ('Premium', 'premium', 'Top-rated sedans with extra comfort', 'award', '80.00', '20.00', '2.50', '120.00', 4, 4, 2),
            ('Auto', 'auto', 'Quick auto-rickshaw rides', 'auto', '30.00', '10.00', '1.00', '40.00', 3, 2, 3),
            ('Bike', 'bike', 'Beat traffic on a Zipo Bike', 'bike', '20.00', '7.00', '0.50', '25.00', 1, 2, 4),
            ('Comfort', 'comfort', 'Spacious cars with extra legroom', 'car', '60.00', '16.00', '2.00', '90.00', 4, 4, 5),
        ]
        cat_map = {}
        for name, slug, desc, icon, base, km, mn, min_f, cap, eta, order in categories_data:
            cat, _ = VehicleCategory.objects.get_or_create(
                slug=slug,
                defaults={
                    'name': name,
                    'description': desc,
                    'icon_name': icon,
                    'base_fare': Decimal(base),
                    'per_km_rate': Decimal(km),
                    'per_min_rate': Decimal(mn),
                    'minimum_fare': Decimal(min_f),
                    'capacity': cap,
                    'eta_minutes': eta,
                    'sort_order': order,
                },
            )
            cat_map[slug] = cat

        # 4. Drivers
        drivers_data = [
            ('Rahul Nair', '9847000001', 'go', 'Maruti Swift Dzire', 'White', 'KL 07 CX 4821', '9.934100', '76.265200', 45.0),
            ('Arjun Menon', '9847000002', 'comfort', 'Honda City', 'Silver', 'KL 07 DA 1190', '9.932500', '76.270800', 120.0),
            ('Suresh Kumar', '9847000003', 'auto', 'Bajaj RE Auto', 'Yellow/Black', 'KL 07 BK 7742', '9.929100', '76.264100', 260.0),
            ('Kiran Das', '9847000004', 'bike', 'Honda Activa', 'Black', 'KL 07 CQ 3319', '9.928400', '76.269900', 10.0),
            ('Vikram Varma', '9847000005', 'premium', 'Toyota Innova Crysta', 'Pearl White', 'KL 07 CZ 9001', '9.935000', '76.268500', 180.0),
        ]
        drivers = {}
        for name, phone, slug, model, color, plate, lat, lng, heading in drivers_data:
            drv, _ = Driver.objects.get_or_create(
                plate_number=plate,
                defaults={
                    'full_name': name,
                    'phone_number': phone,
                    'vehicle_category': cat_map[slug],
                    'vehicle_model': model,
                    'vehicle_color': color,
                    'current_lat': Decimal(lat),
                    'current_lng': Decimal(lng),
                    'heading': heading,
                    'is_online': True,
                    'is_available': True,
                },
            )
            drivers[slug] = drv

        # 5. Promo Offers
        now = timezone.now()
        PromoOffer.objects.get_or_create(
            code='ZIPO30',
            defaults={
                'title': 'Get 30% off your next 3 rides',
                'description': 'Use code ZIPO30 before 7 Dec',
                'discount_type': 'percentage',
                'discount_value': Decimal('30.00'),
                'max_discount': Decimal('150.00'),
                'min_ride_fare': Decimal('50.00'),
                'max_uses_per_user': 3,
                'valid_from': now - timedelta(days=5),
                'valid_until': now + timedelta(days=60),
                'is_active': True,
                'is_featured': True,
            },
        )
        PromoOffer.objects.get_or_create(
            code='ZIPO50',
            defaults={
                'title': 'Flat ₹50 off on Premium rides',
                'description': 'Applicable on Premium rides above ₹150',
                'discount_type': 'flat',
                'discount_value': Decimal('50.00'),
                'min_ride_fare': Decimal('150.00'),
                'max_uses_per_user': 2,
                'valid_from': now - timedelta(days=1),
                'valid_until': now + timedelta(days=45),
                'is_active': True,
                'is_featured': False,
            },
        )

        # 6. Saved Places
        if not SavedPlace.objects.filter(user=alex).exists():
            SavedPlace.objects.bulk_create([
                SavedPlace(
                    user=alex,
                    label='Home',
                    place_type='home',
                    address='Panampilly Nagar, Kochi',
                    latitude=Decimal('9.961900'),
                    longitude=Decimal('76.294700'),
                ),
                SavedPlace(
                    user=alex,
                    label='Work',
                    place_type='work',
                    address='Infopark Tech Park, Kakkanad',
                    latitude=Decimal('10.010400'),
                    longitude=Decimal('76.361900'),
                ),
                SavedPlace(
                    user=alex,
                    label='Central Mall',
                    place_type='saved',
                    address='Central Mall, MG Road',
                    latitude=Decimal('9.974200'),
                    longitude=Decimal('76.283600'),
                ),
            ])

        # 7. Payment Methods
        if not PaymentMethod.objects.filter(user=alex).exists():
            PaymentMethod.objects.create(
                user=alex,
                method_type='card',
                brand='Visa',
                last4='4821',
                expiry_month=8,
                expiry_year=2028,
                card_holder_name='Alex Morgan',
                is_default=True,
            )
            PaymentMethod.objects.create(
                user=alex,
                method_type='upi',
                brand='UPI',
                upi_id='alex@upi',
                is_default=False,
            )

        # 8. Sample Rides & Wallet Transactions
        if not Ride.objects.filter(user=alex).exists():
            r1 = Ride.objects.create(
                user=alex,
                driver=drivers['comfort'],
                vehicle_category=cat_map['comfort'],
                pickup_address='Central Mall',
                pickup_lat=Decimal('9.974200'),
                pickup_lng=Decimal('76.283600'),
                dropoff_address='Tech Park',
                dropoff_lat=Decimal('10.010400'),
                dropoff_lng=Decimal('76.361900'),
                status='completed',
                distance_km=Decimal('9.80'),
                duration_min=26,
                base_fare=Decimal('240.00'),
                total_fare=Decimal('240.00'),
                payment_method_type='wallet',
                payment_status='paid',
                completed_at=now - timedelta(days=2),
            )
            r2 = Ride.objects.create(
                user=alex,
                driver=drivers['go'],
                vehicle_category=cat_map['go'],
                pickup_address='Panampilly Nagar',
                pickup_lat=Decimal('9.961900'),
                pickup_lng=Decimal('76.294700'),
                dropoff_address='City Hospital',
                dropoff_lat=Decimal('9.981000'),
                dropoff_lng=Decimal('76.290100'),
                status='completed',
                distance_km=Decimal('4.20'),
                duration_min=14,
                base_fare=Decimal('110.00'),
                total_fare=Decimal('110.00'),
                payment_method_type='wallet',
                payment_status='paid',
                completed_at=now - timedelta(days=4),
            )
            Ride.objects.create(
                user=alex,
                driver=drivers['auto'],
                vehicle_category=cat_map['auto'],
                pickup_address='MG Road',
                pickup_lat=Decimal('9.974200'),
                pickup_lng=Decimal('76.283600'),
                dropoff_address='Railway Station',
                dropoff_lat=Decimal('9.969000'),
                dropoff_lng=Decimal('76.290500'),
                status='completed',
                distance_km=Decimal('3.50'),
                duration_min=11,
                base_fare=Decimal('95.00'),
                total_fare=Decimal('95.00'),
                payment_method_type='upi',
                payment_status='paid',
                completed_at=now - timedelta(days=7),
            )

            WalletTransaction.objects.create(
                wallet=wallet,
                ride=r1,
                title='Ride to Tech Park',
                transaction_type='debit',
                amount=Decimal('240.00'),
            )
            WalletTransaction.objects.create(
                wallet=wallet,
                title='Wallet top-up',
                transaction_type='credit',
                amount=Decimal('500.00'),
            )
            WalletTransaction.objects.create(
                wallet=wallet,
                ride=r2,
                title='Ride to City Hospital',
                transaction_type='debit',
                amount=Decimal('110.00'),
            )

        # 9. Notifications
        if not Notification.objects.filter(user=alex).exists():
            Notification.objects.bulk_create([
                Notification(
                    user=alex,
                    notification_type='receipt',
                    title='Your receipt is ready',
                    body='₹240 · Central Mall to Tech Park',
                    is_read=False,
                ),
                Notification(
                    user=alex,
                    notification_type='promo',
                    title='30% off your next 3 rides',
                    body='Use code ZIPO30 before 7 Dec',
                    is_read=False,
                ),
                Notification(
                    user=alex,
                    notification_type='safety',
                    title='Safety tip',
                    body='Always check the PIN and plate number',
                    is_read=True,
                ),
                Notification(
                    user=alex,
                    notification_type='referral',
                    title='Invite friends, earn ₹100',
                    body='Share your code and both get rewards',
                    is_read=True,
                ),
                Notification(
                    user=alex,
                    notification_type='payment',
                    title='Payment method updated',
                    body='Visa •••• 4821 is now default',
                    is_read=True,
                ),
            ])

        # 10. Emergency Contact
        if not EmergencyContact.objects.filter(user=alex).exists():
            EmergencyContact.objects.create(
                user=alex,
                name='Maya Morgan',
                phone_number='+919876500000',
                relationship='Sister',
            )

        self.stdout.write(self.style.SUCCESS('Zipo database seeded successfully!'))

