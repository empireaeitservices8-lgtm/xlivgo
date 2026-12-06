from decimal import Decimal
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from .models import OTPVerification, VehicleCategory


class ZipoBackendTestCase(TestCase):
    def setUp(self):
        call_command('seed_zipo')
        self.client = APIClient()

    def _authenticate_via_otp(self, phone='9876543210'):
        res = self.client.post('/api/auth/send-otp/', {'country_code': '+91', 'phone_number': phone}, format='json')
        self.assertEqual(res.status_code, 200)
        otp = OTPVerification.objects.filter(phone_number=phone).first().otp_code

        verify = self.client.post(
            '/api/auth/verify-otp/',
            {'country_code': '+91', 'phone_number': phone, 'otp_code': otp},
            format='json',
        )
        self.assertEqual(verify.status_code, 200)
        token = verify.data['tokens']['access']
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
        return verify.data

    def test_auth_and_onboarding_flow(self):
        data = self._authenticate_via_otp('9465464646')
        self.assertTrue(data['is_new_user'])

        profile_res = self.client.post(
            '/api/auth/complete-profile/',
            {
                'first_name': 'Alex',
                'last_name': 'Morgan',
                'email': 'new.alex@email.com',
                'accepted_terms': True,
            },
            format='json',
        )
        self.assertEqual(profile_res.status_code, 200)
        self.assertTrue(profile_res.data['user']['is_profile_completed'])

        loc_res = self.client.post(
            '/api/location/update/',
            {'latitude': '9.931233', 'longitude': '76.267304', 'location_permission_granted': True},
            format='json',
        )
        self.assertEqual(loc_res.status_code, 200)

    def test_home_rides_wallet_notifications_and_account(self):
        self._authenticate_via_otp('9876543210')

        # Home dashboard
        home = self.client.get('/api/home/')
        self.assertEqual(home.status_code, 200)
        self.assertGreaterEqual(len(home.data['vehicle_categories']), 4)
        self.assertEqual(home.data['featured_promo']['code'], 'ZIPO30')

        # Ride estimate with promo
        est = self.client.post(
            '/api/rides/estimate/',
            {
                'pickup_lat': '9.974200',
                'pickup_lng': '76.283600',
                'dropoff_lat': '10.010400',
                'dropoff_lng': '76.361900',
                'promo_code': 'ZIPO30',
            },
            format='json',
        )
        self.assertEqual(est.status_code, 200)
        self.assertEqual(est.data['promo_applied'], 'ZIPO30')

        # Book ride
        go_cat = VehicleCategory.objects.get(slug='go')
        ride = self.client.post(
            '/api/rides/',
            {
                'vehicle_category_id': go_cat.id,
                'pickup_address': 'Central Mall',
                'pickup_lat': '9.974200',
                'pickup_lng': '76.283600',
                'dropoff_address': 'Tech Park',
                'dropoff_lat': '10.010400',
                'dropoff_lng': '76.361900',
                'payment_method_type': 'wallet',
            },
            format='json',
        )
        self.assertEqual(ride.status_code, 201)
        ride_id = ride.data['id']
        self.assertEqual(len(ride.data['ride_pin']), 4)

        # Complete & rate ride
        complete = self.client.post(f'/api/rides/{ride_id}/complete/')
        self.assertEqual(complete.status_code, 200)
        self.assertEqual(complete.data['status'], 'completed')

        rate = self.client.post(f'/api/rides/{ride_id}/rate/', {'rating': 5, 'feedback': 'Great!'}, format='json')
        self.assertEqual(rate.status_code, 200)

        # Rebook ride
        rebook = self.client.post(f'/api/rides/{ride_id}/rebook/')
        self.assertEqual(rebook.status_code, 201)

        # Wallet top-up
        topup = self.client.post('/api/wallet/top-up/', {'amount': '500.00'}, format='json')
        self.assertEqual(topup.status_code, 200)
        self.assertGreater(Decimal(topup.data['wallet']['balance']), Decimal('1000.00'))

        # Notifications
        notifs = self.client.get('/api/notifications/')
        self.assertEqual(notifs.status_code, 200)
        self.assertGreater(len(notifs.data['notifications']), 0)

        # Join Zipo One
        zipo_one = self.client.post('/api/account/zipo-one/join/')
        self.assertEqual(zipo_one.status_code, 200)
        self.assertTrue(zipo_one.data['is_zipo_one_member'])

    def test_admin_login_and_docs(self):
        logged_in = self.client.login(username='admin', password='Admin@1234')
        self.assertTrue(logged_in)
        admin_res = self.client.get('/admin/')
        self.assertEqual(admin_res.status_code, 200)
        self.assertContains(admin_res, 'Zipo Admin Panel')

        docs_res = self.client.get('/api/docs/')
        self.assertEqual(docs_res.status_code, 200)
