from decimal import Decimal
from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from .models import OTPVerification, VehicleCategory


@override_settings(DISABLE_FIREBASE=True)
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
        self.assertNotIn('tokens', verify.data)
        if 'token' in verify.data:
            self.client.credentials(HTTP_AUTHORIZATION=f"Token {verify.data['token']}")
        return verify.data

    def test_auth_and_onboarding_flow(self):
        # New user: verify-otp returns NO token, next_step='register'
        data = self._authenticate_via_otp('9465464646')
        self.assertTrue(data['is_new_user'])
        self.assertEqual(data['next_step'], 'register')
        self.assertNotIn('token', data)
        self.assertNotIn('full_name', data['user'])
        self.assertNotIn('referral_code', data['user'])

        # Complete profile with ONLY UI fields (first_name, last_name, email, accepted_terms)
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
        self.assertIn('token', profile_res.data)
        self.assertTrue(profile_res.data['user']['is_profile_completed'])
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {profile_res.data['token']}")

        loc_res = self.client.post(
            '/api/location/update/',
            {'latitude': '9.931233', 'longitude': '76.267304', 'location_permission_granted': True},
            format='json',
        )
        self.assertEqual(loc_res.status_code, 200)

        # Logout invalidates the token
        logout_res = self.client.post('/api/auth/logout/')
        self.assertEqual(logout_res.status_code, 200)
        after_logout = self.client.get('/api/home/')
        self.assertEqual(after_logout.status_code, 401)

    def test_home_rides_wallet_notifications_and_account(self):
        self._authenticate_via_otp('9876543210')

        # Save User FCM token
        fcm_res = self.client.post('/api/fcm-token/', {'fcm_token': 'test_user_fcm_123'}, format='json')
        self.assertEqual(fcm_res.status_code, 200)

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

        # Tip & Receipt
        tip = self.client.post(
            f'/api/rides/{ride_id}/tip/',
            {'tip_amount': '20.00', 'comment': 'Thanks for the smooth ride!'},
            format='json',
        )
        self.assertEqual(tip.status_code, 200)
        self.assertEqual(tip.data['tip_amount'], '20.00')

        receipt = self.client.get(f'/api/rides/{ride_id}/receipt/')
        self.assertEqual(receipt.status_code, 200)
        self.assertIn('fare_breakdown', receipt.data)
        self.assertEqual(receipt.data['fare_breakdown']['tip'], '20.00')

        # Rebook ride
        rebook = self.client.post(f'/api/rides/{ride_id}/rebook/')
        self.assertEqual(rebook.status_code, 201)

        # Activity list (past & upcoming) + Trip details (clean minimal payload)
        past = self.client.get('/api/rides/?tab=past')
        self.assertEqual(past.status_code, 200)
        self.assertIn('destination', past.data[0])
        self.assertIn('date_time', past.data[0])
        self.assertIn('category', past.data[0])
        self.assertIn('fare', past.data[0])

        upcoming = self.client.get('/api/rides/?tab=upcoming')
        self.assertEqual(upcoming.status_code, 200)

        detail = self.client.get(f'/api/rides/{ride_id}/')
        self.assertEqual(detail.status_code, 200)
        self.assertIn('date', detail.data)
        self.assertIn('payment_method', detail.data)
        self.assertIn('fare', detail.data)

        # Wallet top-up & Add Card
        topup = self.client.post('/api/wallet/top-up/', {'amount': '500.00'}, format='json')
        self.assertEqual(topup.status_code, 200)
        self.assertGreater(Decimal(topup.data['balance']), Decimal('1000.00'))

        card = self.client.post(
            '/api/payment-methods/',
            {
                'card_number': '4242 5678 9012 4821',
                'expiry': '08/28',
                'cvv': '123',
                'name_on_card': 'Alex Morgan',
                'is_default': True,
            },
            format='json',
        )
        self.assertEqual(card.status_code, 201)
        self.assertEqual(card.data['display_label'], 'Visa •••• 4821')

        # Notifications
        notifs = self.client.get('/api/notifications/')
        self.assertEqual(notifs.status_code, 200)
        self.assertGreater(len(notifs.data['notifications']), 0)

        # Join Zipo One
        plans = self.client.get('/api/account/zipo-one/')
        self.assertEqual(plans.status_code, 200)
        self.assertEqual(len(plans.data['plans']), 2)
        zipo_one = self.client.post('/api/account/zipo-one/join/', {'plan': 'yearly'}, format='json')
        self.assertEqual(zipo_one.status_code, 200)
        self.assertTrue(zipo_one.data['is_member'])
        self.assertEqual(zipo_one.data['current_plan'], 'yearly')

        # Trusted contacts + auto-share toggle
        added = self.client.post(
            '/api/safety/contacts/',
            {'name': 'Rohan Nair', 'relationship': 'Friend', 'phone_number': '9712345845'},
            format='json',
        )
        self.assertEqual(added.status_code, 201)
        self.assertEqual(added.data['masked_phone'], '+91 97xxx xx845')
        contacts = self.client.get('/api/safety/contacts/')
        self.assertEqual(contacts.status_code, 200)
        self.assertIn('auto_share_trips', contacts.data)
        toggle = self.client.patch('/api/safety/auto-share/', {'auto_share_trips': False}, format='json')
        self.assertEqual(toggle.status_code, 200)
        self.assertFalse(toggle.data['auto_share_trips'])

    def test_admin_login_and_docs(self):
        # Unauthenticated redirects to custom dashboard login
        unauth = self.client.get('/dashboard/')
        self.assertEqual(unauth.status_code, 302)
        self.assertIn('/dashboard/login/', unauth['Location'])

        # Login via custom Super Admin login page
        login_res = self.client.post(
            '/dashboard/login/',
            {'username': 'super_admin', 'password': 'admin@54321'},
        )
        self.assertEqual(login_res.status_code, 302)
        self.assertEqual(login_res['Location'], '/dashboard/')

        for path in [
            '/dashboard/',
            '/dashboard/users/',
            '/dashboard/drivers/',
            '/dashboard/rides/',
            '/dashboard/vehicles/',
            '/dashboard/offers/',
            '/dashboard/incentives/',
            '/dashboard/wallets/',
            '/dashboard/notifications/',
            '/dashboard/support/',
        ]:
            res = self.client.get(path)
            self.assertEqual(res.status_code, 200, f'Failed on {path}')

        docs_res = self.client.get('/api/docs/')
        self.assertEqual(docs_res.status_code, 200)

    def test_driver_app_apis_flow(self):
        # 1. Driver OTP login -> single permanent token
        send = self.client.post(
            '/api/driver/auth/send-otp/',
            {'country_code': '+91', 'phone_number': '9876543211'},
            format='json',
        )
        self.assertEqual(send.status_code, 200)
        otp = OTPVerification.objects.filter(phone_number='9876543211').first().otp_code
        verify = self.client.post(
            '/api/driver/auth/verify-otp/',
            {'country_code': '+91', 'phone_number': '9876543211', 'otp_code': otp},
            format='json',
        )
        self.assertEqual(verify.status_code, 200)
        token = verify.data['token']
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')

        # Save Driver FCM token
        dfcm = self.client.post('/api/driver/fcm-token/', {'fcm_token': 'test_driver_fcm_456'}, format='json')
        self.assertEqual(dfcm.status_code, 200)

        # 2. Onboarding & Approval Status (including document upload with alias & blank valid_till)
        self.assertEqual(self.client.get('/api/driver/documents/').status_code, 200)
        doc_post = self.client.post(
            '/api/driver/documents/',
            {'doc_type': 'driving_license', 'valid_till': ''},
            format='multipart',
        )
        self.assertEqual(doc_post.status_code, 201)
        self.assertEqual(self.client.get('/api/driver/approval-status/').status_code, 200)

        # 3. Home, Go Online, Earnings, Incentives, Wallet & Cash Out
        home_off = self.client.get('/api/driver/home/')
        self.assertEqual(home_off.status_code, 200)
        self.assertNotIn('driver', home_off.data)
        self.assertIn('today_earnings', home_off.data)
        self.assertIn('surge_zones', home_off.data)
        online = self.client.post(
            '/api/driver/status/',
            {'is_online': True, 'latitude': '11.258800', 'longitude': '75.780400'},
            format='json',
        )
        self.assertEqual(online.status_code, 200)
        self.assertTrue(online.data['is_online'])

        self.assertEqual(self.client.get('/api/driver/earnings/?period=week').status_code, 200)
        self.assertEqual(self.client.get('/api/driver/incentives/').status_code, 200)
        self.assertEqual(self.client.get('/api/driver/wallet/').status_code, 200)

        # User books a ride -> Driver sees it in /api/driver/rides/requests/ -> accepts -> starts -> completes
        rider_client = APIClient()
        rider_client.post('/api/auth/send-otp/', {'country_code': '+91', 'phone_number': '9876543210'}, format='json')
        r_otp = OTPVerification.objects.filter(phone_number='9876543210').first().otp_code
        r_verify = rider_client.post(
            '/api/auth/verify-otp/',
            {'country_code': '+91', 'phone_number': '9876543210', 'otp_code': r_otp},
            format='json',
        )
        rider_client.credentials(HTTP_AUTHORIZATION=f"Token {r_verify.data['token']}")
        go_cat = VehicleCategory.objects.get(slug='go')
        booked = rider_client.post(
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
        self.assertEqual(booked.status_code, 201)
        self.assertEqual(booked.data['status'], 'searching')
        ride_id = booked.data['id']
        ride_pin = booked.data['ride_pin']

        reqs = self.client.get('/api/driver/rides/requests/')
        self.assertEqual(reqs.status_code, 200)
        self.assertTrue(any(r['id'] == ride_id for r in reqs.data))

        self.assertEqual(self.client.post(f'/api/driver/rides/{ride_id}/accept/').status_code, 200)
        home_active = self.client.get('/api/driver/home/')
        self.assertEqual(home_active.status_code, 200)
        self.assertEqual(home_active.data['active_ride']['id'], ride_id)

        # Ride chat between driver & rider
        d_msg = self.client.post(
            f'/api/driver/rides/{ride_id}/messages/',
            {'message': 'Hi, I am at Gate 2 near the ATM'},
            format='json',
        )
        self.assertEqual(d_msg.status_code, 201)
        u_msg = rider_client.post(
            f'/api/rides/{ride_id}/messages/',
            {'message': 'Great, coming in 2 minutes'},
            format='json',
        )
        self.assertEqual(u_msg.status_code, 201)
        u_chat = rider_client.get(f'/api/rides/{ride_id}/messages/')
        self.assertEqual(u_chat.status_code, 200)
        self.assertEqual(len(u_chat.data['messages']), 2)
        self.assertTrue(u_chat.data['messages'][0]['is_seen'])

        # Second online driver must NOT see the accepted ride and cannot accept it
        d2_client = APIClient()
        d2_client.post('/api/driver/auth/send-otp/', {'country_code': '+91', 'phone_number': '9847000001'}, format='json')
        d2_otp = OTPVerification.objects.filter(phone_number='9847000001').first().otp_code
        d2_verify = d2_client.post(
            '/api/driver/auth/verify-otp/',
            {'country_code': '+91', 'phone_number': '9847000001', 'otp_code': d2_otp},
            format='json',
        )
        d2_client.credentials(HTTP_AUTHORIZATION=f"Token {d2_verify.data['token']}")
        d2_reqs = d2_client.get('/api/driver/rides/requests/')
        self.assertEqual(d2_reqs.status_code, 200)
        self.assertFalse(any(r['id'] == ride_id for r in d2_reqs.data))
        self.assertEqual(d2_client.post(f'/api/driver/rides/{ride_id}/accept/').status_code, 409)

        arrived = self.client.post(f'/api/driver/rides/{ride_id}/arrived/')
        self.assertEqual(arrived.status_code, 200)
        self.assertEqual(arrived.data['status'], 'arriving')

        self.assertEqual(
            self.client.post(f'/api/driver/rides/{ride_id}/start/', {'ride_pin': ride_pin}, format='json').status_code,
            200,
        )
        comp = self.client.post(f'/api/driver/rides/{ride_id}/complete/')
        self.assertEqual(comp.status_code, 200)
        self.assertIn('fare_breakdown', comp.data)
        self.assertIn('your_earnings', comp.data['fare_breakdown'])

        # Driver rates rider (15-rate-rider)
        drv_rate = self.client.post(
            f'/api/driver/rides/{ride_id}/rate/',
            {'rating': 5, 'tags': ['Polite', 'On time'], 'feedback': 'Great rider'},
            format='json',
        )
        self.assertEqual(drv_rate.status_code, 200)
        self.assertEqual(drv_rate.data['rating'], 5)
        self.assertEqual(drv_rate.data['rider_rating'], '5')

        # Before rider gives a rating, driver has NO hardcoded rating
        self.assertNotIn('rating', self.client.get('/api/driver/home/').data)
        self.assertNotIn('rating', self.client.get('/api/driver/profile/').data)

        # Rider submits rating=4 -> driver rating immediately becomes '4'
        rated = rider_client.post(
            f'/api/rides/{ride_id}/rate/',
            {'rating': 4, 'feedback': 'Smooth driving'},
            format='json',
        )
        self.assertEqual(rated.status_code, 200)
        self.assertEqual(rated.data['rating'], 4)
        self.assertEqual(rated.data['driver_rating'], '4')
        self.assertEqual(self.client.get('/api/driver/home/').data['rating'], '4')
        self.assertEqual(self.client.get('/api/driver/profile/').data['rating'], '4')

        # Driver Ratings, Safety, Help, Settings & Referral pages
        ratings_res = self.client.get('/api/driver/ratings/')
        self.assertEqual(ratings_res.status_code, 200)
        self.assertEqual(ratings_res.data['rating'], '4')
        self.assertEqual(ratings_res.data['rated_trips_count'], 1)
        self.assertEqual(self.client.get('/api/driver/safety/contacts/').status_code, 200)
        self.assertEqual(self.client.post('/api/driver/safety/sos/', {}, format='json').status_code, 200)
        self.assertEqual(self.client.get('/api/driver/help/').status_code, 200)
        self.assertEqual(self.client.get('/api/driver/settings/').status_code, 200)
        self.assertEqual(
            self.client.patch('/api/driver/settings/', {'night_mode': True}, format='json').status_code,
            200,
        )
        ref_res = self.client.get('/api/driver/referral/')
        self.assertEqual(ref_res.status_code, 200)
        self.assertTrue(ref_res.data['referral_code'].startswith('DRIVE-'))

        cashout = self.client.post('/api/driver/wallet/cash-out/', {'amount': '500.00'}, format='json')
        self.assertEqual(cashout.status_code, 201)

        # Driver can also create a searching ride request directly (clean trimmed payload, no bloat)
        created_req = self.client.post(
            '/api/driver/rides/create-request/',
            {'pickup_address': 'City Mall', 'dropoff_address': 'Airport'},
            format='json',
        )
        self.assertEqual(created_req.status_code, 201)
        self.assertEqual(created_req.data['status'], 'searching')
        for unwanted in ('ride_pin', 'base_fare', 'discount_amount', 'payment_status', 'vehicle_category'):
            self.assertNotIn(unwanted, created_req.data)

        # 4. Logout invalidates token
        self.assertEqual(self.client.post('/api/driver/auth/logout/').status_code, 200)
        self.assertEqual(self.client.get('/api/driver/home/').status_code, 401)

    def test_cross_backend_driver_admin_integration(self):
        from unittest.mock import patch
        from django.test import override_settings
        from .internal_sync import DriverBackendClient, DriverBackendError
        from .models import Driver

        secret = 'test_s2s_secret_key_998877'
        account1_api = APIClient()

        # 1. Verify internal API rejects missing or invalid credentials
        with override_settings(INTERNAL_SERVICE_SECRET=secret):
            self.assertEqual(account1_api.get('/api/driver/internal/drivers/').status_code, 403)
            self.assertEqual(
                account1_api.get(
                    '/api/driver/internal/drivers/',
                    HTTP_X_INTERNAL_SERVICE_KEY='wrong_secret',
                ).status_code,
                403,
            )

        # 2. Register a brand-new driver in Account 1 (Driver Backend)
        account1_api.post('/api/driver/auth/send-otp/', {'phone_number': '9123456780'}, format='json')
        otp = OTPVerification.objects.filter(phone_number='9123456780').first().otp_code
        v_res = account1_api.post(
            '/api/driver/auth/verify-otp/',
            {'phone_number': '9123456780', 'otp_code': otp},
            format='json',
        )
        self.assertEqual(v_res.status_code, 200)
        drv_token = v_res.data['token']
        drv_id = v_res.data['driver']['id']

        drv_client = APIClient()
        drv_client.credentials(HTTP_AUTHORIZATION=f'Token {drv_token}')
        drv_client.post(
            '/api/driver/onboarding/personal/',
            {'full_name': 'Nikhil Thomas', 'email': 'nikhil@driver.com', 'city': 'Kochi'},
            format='json',
        )
        drv_client.post(
            '/api/driver/documents/',
            {'doc_type': 'driving_licence', 'valid_till': '2030-12-31'},
            format='multipart',
        )

        # Pending driver CANNOT access driver home yet
        self.assertEqual(drv_client.get('/api/driver/home/').status_code, 403)
        self.assertEqual(Driver.objects.get(pk=drv_id).approval_status, 'pending')
        initial_driver_count = Driver.objects.count()

        # Route Account 2's server-to-server client to Account 1's internal API endpoints
        def _inproc_request(client_self, method, path, payload=None, params=None):
            import urllib.parse
            url = f'/api{path[4:]}' if path.startswith('/api/') else path
            if params:
                clean = {k: v for k, v in params.items() if v not in (None, '')}
                if clean:
                    url = f'{url}?{urllib.parse.urlencode(clean)}'
            hdrs = {'HTTP_X_INTERNAL_SERVICE_KEY': client_self.secret}
            if method == 'GET':
                resp = account1_api.get(url, **hdrs)
            else:
                resp = account1_api.post(url, payload or {}, format='json', **hdrs)
            if resp.status_code >= 400:
                detail = resp.data.get('detail') if isinstance(resp.data, dict) else f'HTTP {resp.status_code}'
                raise DriverBackendError(str(detail), status_code=resp.status_code)
            return resp.data

        with (
            override_settings(
                DRIVER_BACKEND_URL='https://xlivgodriver.pythonanywhere.com',
                INTERNAL_SERVICE_SECRET=secret,
            ),
            patch.object(DriverBackendClient, '_request', _inproc_request),
        ):
            # 3. Login to Account 2 Admin Panel
            admin_web = self.client
            admin_web.credentials()  # clear DRF auth header
            login_res = admin_web.post(
                '/dashboard/login/',
                {'username': 'super_admin', 'password': 'admin@54321'},
            )
            self.assertEqual(login_res.status_code, 302)

            # 4. Open Drivers Management in Account 2 -> sees 6 existing + 1 new pending driver
            all_page = admin_web.get('/dashboard/drivers/')
            self.assertEqual(all_page.status_code, 200)
            self.assertIn(b'All (7)', all_page.content)
            self.assertIn(b'Pending Approval (1)', all_page.content)
            self.assertIn(b'Approved (6)', all_page.content)
            self.assertIn(b'Nikhil Thomas', all_page.content)

            pending_page = admin_web.get('/dashboard/drivers/?status=pending')
            self.assertEqual(pending_page.status_code, 200)
            self.assertIn(b'Nikhil Thomas', pending_page.content)
            self.assertIn(b'Approve', pending_page.content)

            # No duplicate driver records created
            self.assertEqual(Driver.objects.count(), initial_driver_count)

            # 5. Open Docs & Details in Account 2
            detail_page = admin_web.get(f'/dashboard/drivers/{drv_id}/')
            self.assertEqual(detail_page.status_code, 200)
            self.assertIn(b'Nikhil Thomas', detail_page.content)
            self.assertIn(b'Driving Licence', detail_page.content)

            # 6. Admin clicks Approve in Account 2 -> updates Account 1 DB -> refreshes listing
            approve_res = admin_web.post(
                '/dashboard/drivers/',
                {'action': 'set_approval', 'driver_id': drv_id, 'approval_status': 'approved'},
            )
            self.assertEqual(approve_res.status_code, 302)
            self.assertEqual(Driver.objects.get(pk=drv_id).approval_status, 'approved')

            approved_page = admin_web.get('/dashboard/drivers/?status=approved')
            self.assertEqual(approved_page.status_code, 200)
            self.assertIn(b'Approved (7)', approved_page.content)
            self.assertIn(b'Nikhil Thomas', approved_page.content)

            # 7. Driver can NOW access driver home & go online
            self.assertEqual(drv_client.get('/api/driver/home/').status_code, 200)
            self.assertEqual(
                drv_client.post('/api/driver/status/', {'is_online': True}, format='json').status_code,
                200,
            )

            # 8. Admin rejects driver with reason -> offline & blocked from home
            rej_res = admin_web.post(
                f'/dashboard/drivers/{drv_id}/',
                {
                    'action': 'quick_approval',
                    'approval_status': 'rejected',
                    'rejection_reason': 'Blurred licence photo',
                },
            )
            self.assertEqual(rej_res.status_code, 302)
            drv_obj = Driver.objects.get(pk=drv_id)
            self.assertEqual(drv_obj.approval_status, 'rejected')
            self.assertFalse(drv_obj.is_online)
            self.assertEqual(drv_client.get('/api/driver/home/').status_code, 403)
