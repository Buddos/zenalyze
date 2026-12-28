from datetime import timedelta
from decimal import Decimal
import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.notifications.models import Notification
from .models import (
    Therapist,
    TherapistWallet,
    TherapyPaymentTransaction,
    TherapyRoomSignal,
    TherapySession,
    WalletTransaction,
)
from .payments import create_booking_with_payment


User = get_user_model()


class TherapistBookingAndWalletTests(TestCase):
    def setUp(self):
        self.client_user = User.objects.create_user(
            username='client_jane',
            email='jane@example.test',
            password='safe-password-123',
        )
        self.therapist_user = User.objects.create_user(
            username='dr_amara',
            email='amara@example.test',
            password='safe-password-123',
            role='therapist',
        )
        self.therapist = Therapist.objects.create(
            user=self.therapist_user,
            name='Dr. Amara Ochieng',
            specialization='Cognitive Behavioral Therapy',
            email='amara@example.test',
            phone='0712345678',
            consultation_fee=Decimal('2500.00'),
            platform_fee_rate=Decimal('12.00'),
            is_verified=True,
            is_active=True,
        )

    def test_fee_split_calculation(self):
        gross, platform_fee, net = self.therapist.calculate_fee_split()
        self.assertEqual(gross, Decimal('2500.00'))
        self.assertEqual(platform_fee, Decimal('300.00'))
        self.assertEqual(net, Decimal('2200.00'))

    def test_booking_credits_therapist_escrow_wallet_and_notifies_therapist(self):
        self.client.force_login(self.client_user)
        response = self.client.post(reverse('therapists:book_session'), {
            'therapist_id': self.therapist.id,
            'session_date': '2026-12-15',
            'session_time': '14:30',
            'payment_provider': 'payhero',
            'payment_phone': '0712345678',
            'notes': 'Stress and sleep support',
        })
        self.assertRedirects(response, reverse('therapists:therapists'))

        session = TherapySession.objects.get(user=self.client_user, therapist=self.therapist)
        self.assertEqual(session.payment_status, 'paid')
        self.assertEqual(session.gross_amount, Decimal('2500.00'))
        self.assertEqual(session.platform_fee_amount, Decimal('300.00'))
        self.assertEqual(session.therapist_net_amount, Decimal('2200.00'))
        self.assertIsNotNone(session.therapist_notified_at)

        tx = TherapyPaymentTransaction.objects.get(session=session)
        self.assertEqual(tx.status, 'completed')
        self.assertEqual(tx.phone_number, '254712345678')

        wallet = TherapistWallet.objects.get(therapist=self.therapist)
        self.assertEqual(wallet.pending_balance, Decimal('2200.00'))
        self.assertEqual(wallet.available_balance, Decimal('0.00'))

        therapist_notification = Notification.objects.get(
            user=self.therapist_user,
            link=reverse('professional_portal:counselor_session_room', args=[session.room_code]),
        )
        self.assertEqual(therapist_notification.title, f'New Paid Booking: {self.client_user.username}')
        self.assertIn('KES 2,200.00', therapist_notification.message)
        client_notification = Notification.objects.get(
            user=self.client_user,
            link=reverse('professional_portal:client_session_room', args=[session.room_code]),
        )
        self.assertEqual(client_notification.title, f'Session Confirmed with {self.therapist.name}')
        self.assertNotEqual(therapist_notification.link, client_notification.link)

    def test_therapist_can_complete_session_release_funds_and_request_payout(self):
        session, _ = create_booking_with_payment(
            user=self.client_user,
            therapist=self.therapist,
            session_date='2026-12-16',
            provider='daraja',
            phone_number='0722000111',
            auto_confirm=True,
        )

        # Unrelated client cannot complete session
        self.client.force_login(self.client_user)
        forbidden = self.client.post(reverse('therapists:complete_session', args=[session.id]))
        self.assertEqual(forbidden.status_code, 403)

        # Assigned therapist completes session -> funds move from pending to available
        self.client.force_login(self.therapist_user)
        complete_res = self.client.post(reverse('therapists:complete_session', args=[session.id]))
        self.assertRedirects(complete_res, '/pro/appointments/')

        session.refresh_from_db()
        wallet = TherapistWallet.objects.get(therapist=self.therapist)
        self.assertEqual(session.status, 'completed')
        self.assertEqual(session.payment_status, 'released')
        self.assertEqual(wallet.pending_balance, Decimal('0.00'))
        self.assertEqual(wallet.available_balance, Decimal('2200.00'))
        self.assertEqual(wallet.total_earned, Decimal('2200.00'))

        # Therapist requests M-Pesa payout of KES 1,000
        payout_res = self.client.post(reverse('therapists:request_payout'), {
            'amount': '1000.00',
            'payout_phone': '0712345678',
        })
        self.assertRedirects(payout_res, '/pro/appointments/')

        wallet.refresh_from_db()
        self.assertEqual(wallet.available_balance, Decimal('1200.00'))
        self.assertEqual(wallet.total_withdrawn, Decimal('1000.00'))
        self.assertEqual(WalletTransaction.objects.filter(wallet=wallet, tx_type='payout').count(), 1)

    def test_counsellor_booking_is_free_and_does_not_create_payment_or_wallet(self):
        counsellor_user = User.objects.create_user(
            username='school_counsellor',
            email='school-counsellor@example.test',
            password='safe-password-123',
            role='therapist',
        )
        counsellor = Therapist.objects.create(
            user=counsellor_user,
            name='Dr.Dashing Njugu',
            professional_type='school_counsellor',
            consultation_fee=Decimal('1500.00'),
            is_verified=True,
            is_active=True,
        )
        self.client.force_login(self.client_user)

        response = self.client.post(reverse('therapists:book_session'), {
            'therapist_id': counsellor.id,
            'session_date': '2026-12-20',
        })

        self.assertRedirects(response, reverse('therapists:therapists'))
        session = TherapySession.objects.get(user=self.client_user, therapist=counsellor)
        self.assertEqual(session.gross_amount, Decimal('0.00'))
        self.assertEqual(session.payment_status, 'not_required')
        self.assertFalse(TherapyPaymentTransaction.objects.filter(session=session).exists())
        self.assertFalse(TherapistWallet.objects.filter(therapist=counsellor).exists())
        therapist_notification = Notification.objects.get(user=counsellor_user)
        self.assertEqual(therapist_notification.title, f'New Booking: {self.client_user.username}')
        self.assertIn('No payment is required', therapist_notification.message)
        self.assertTrue(
            Notification.objects.filter(
                user=self.client_user,
                title__icontains='Session Confirmed',
            ).exists()
        )

    def test_unverified_therapist_cannot_request_payout(self):
        unverified_user = User.objects.create_user(
            username='pending_professional',
            email='pending-professional@example.test',
            password='safe-password-123',
            role='therapist',
        )
        Therapist.objects.create(
            user=unverified_user,
            name='Pending Professional',
            is_active=True,
            is_verified=False,
        )
        self.client.force_login(unverified_user)

        response = self.client.post(reverse('therapists:request_payout'), {
            'amount': '100.00',
            'payout_phone': '0712345678',
        })

        self.assertEqual(response.status_code, 403)
        self.assertFalse(TherapistWallet.objects.filter(therapist__user=unverified_user).exists())

    def test_payhero_daraja_webhook_settles_pending_transaction_idempotently(self):
        session, tx = create_booking_with_payment(
            user=self.client_user,
            therapist=self.therapist,
            session_date='2026-12-20',
            provider='daraja',
            phone_number='0712345678',
            auto_confirm=False,
        )
        self.assertEqual(tx.status, 'initiated')

        webhook_url = reverse('therapists:payment_webhook', args=['daraja'])
        payload = {
            'Body': {
                'stkCallback': {
                    'CheckoutRequestID': tx.external_reference,
                    'ResultCode': 0,
                }
            },
            'MpesaReceiptNumber': 'UBK12345XY',
        }
        res1 = self.client.post(webhook_url, data=json.dumps(payload), content_type='application/json')
        self.assertEqual(res1.status_code, 200)
        self.assertTrue(res1.json()['settled_to_wallet'])

        # Second callback for same reference is idempotent
        res2 = self.client.post(webhook_url, data=json.dumps(payload), content_type='application/json')
        self.assertEqual(res2.status_code, 200)
        self.assertFalse(res2.json()['settled_to_wallet'])

        wallet = TherapistWallet.objects.get(therapist=self.therapist)
        self.assertEqual(wallet.pending_balance, Decimal('2200.00'))
        session.refresh_from_db()
        self.assertEqual(session.payment_status, 'paid')


class TherapistPortalAndUITests(TestCase):
    def setUp(self):
        self.client_user = User.objects.create_user(
            username='portal-client',
            email='portal-client@example.test',
            password='safe-test-pass-123',
        )

    def test_normal_user_sidebar_uses_requested_groups_and_labels(self):
        self.client.force_login(self.client_user)
        response = self.client.get(reverse('wellness:dashboard'))

        self.assertEqual(response.status_code, 200)
        for label in (
            'Overview',
            'My Wellbeing',
            'Mood Tracking',
            'Wellbeing Insights',
            'My Journal',
            'Wellness Goals',
            'Guided Exercises',
            'Support &amp; Community',
            'Group Counselling',
            'Peer Support',
            'Anonymous Chat',
            'Find the Right Support',
            'Find a Counsellor',
            'My Appointments',
        ):
            self.assertContains(response, label)
        self.assertContains(response, reverse('therapists:my_appointments'))
        self.assertContains(response, reverse('community:anonymous_chat'))
        self.assertContains(response, reverse('community:group_counselling'))

    def test_dark_theme_styles_keep_counsellor_chat_text_readable(self):
        self.client.force_login(self.client_user)
        session = self.client.session
        session['user_theme'] = 'dark'
        session.save()

        response = self.client.get(reverse('therapists:therapists'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'html[data-theme="dark"] .bg-body-tertiary')
        self.assertContains(response, 'html[data-theme="dark"] .form-control::placeholder')
        self.assertContains(response, 'html[data-theme="dark"] .text-secondary')
        self.assertContains(response, 'html[data-theme="auto"] .bg-body-tertiary')

    def test_find_counsellor_hides_expired_sessions_but_keeps_live_sessions(self):
        self.client.force_login(self.client_user)
        now = timezone.localtime()
        expired_therapist = Therapist.objects.create(name='Expired booking counsellor')
        live_therapist = Therapist.objects.create(name='Live booking counsellor')
        expired_start = now - timedelta(minutes=60)
        live_start = now - timedelta(minutes=20)
        expired_session = TherapySession.objects.create(
            user=self.client_user,
            therapist=expired_therapist,
            session_date=expired_start.date(),
            session_time=expired_start.time().replace(tzinfo=None),
            duration_minutes=50,
            status='scheduled',
            payment_status='not_required',
        )
        TherapySession.objects.create(
            user=self.client_user,
            therapist=live_therapist,
            session_date=live_start.date(),
            session_time=live_start.time().replace(tzinfo=None),
            duration_minutes=50,
            status='scheduled',
            payment_status='not_required',
        )

        response = self.client.get(reverse('therapists:therapists'))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Expired booking counsellor')
        self.assertContains(response, 'Live booking counsellor')
        self.assertTrue(TherapySession.objects.filter(pk=expired_session.pk).exists())

    def test_my_appointments_shows_only_the_signed_in_users_bookings(self):
        therapist_user = User.objects.create_user(
            username='appointment_counsellor',
            email='appointment-counsellor@example.test',
            password='safe-test-pass-123',
            role='therapist',
        )
        therapist = Therapist.objects.create(user=therapist_user, name='My Counsellor')
        other_client = User.objects.create_user(
            username='appointment_other_client',
            email='appointment-other@example.test',
            password='safe-test-pass-123',
        )
        TherapySession.objects.create(
            user=self.client_user,
            therapist=therapist,
            session_date=timezone.localdate(),
        )
        TherapySession.objects.create(
            user=other_client,
            therapist=therapist,
            session_date=timezone.localdate(),
        )

        self.client.force_login(self.client_user)
        response = self.client.get(reverse('therapists:my_appointments'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'My Counsellor')
        self.assertNotContains(response, other_client.username)

    def test_find_counsellor_shows_only_registered_approved_profiles_and_preserves_booking(self):
        self.client.force_login(self.client_user)
        school_counsellor_user = User.objects.create_user(
            username='directory-school-counsellor',
            email='directory-school-counsellor@example.test',
            password='safe-test-pass-123',
            role='therapist',
        )
        Therapist.objects.create(
            user=school_counsellor_user,
            name='Dr.Dashing Njugu',
            professional_type='school_counsellor',
            is_verified=True,
            is_active=True,
        )
        paid_counsellor_user = User.objects.create_user(
            username='directory-paid-counsellor',
            email='directory-paid-counsellor@example.test',
            password='safe-test-pass-123',
            role='therapist',
        )
        Therapist.objects.create(
            user=paid_counsellor_user,
            name='Hidden Paid Therapist',
            professional_type='paid_therapist',
            consultation_fee=Decimal('2500.00'),
            is_verified=True,
            is_active=True,
        )
        pending_counsellor_user = User.objects.create_user(
            username='directory-pending-counsellor',
            email='directory-pending-counsellor@example.test',
            password='safe-test-pass-123',
            role='therapist',
        )
        Therapist.objects.create(
            user=pending_counsellor_user,
            name='Pending Counsellor',
            is_verified=False,
            is_active=True,
        )
        Therapist.objects.create(
            name='Unregistered Counsellor',
            is_verified=True,
            is_active=True,
        )
        res = self.client.get(reverse('therapists:therapists'))
        self.assertEqual(res.status_code, 200)
        self.assertNotContains(res, 'PayHero')
        self.assertNotContains(res, 'Daraja')
        self.assertContains(res, 'Dr.Dashing Njugu')
        self.assertContains(res, 'Hidden Paid Therapist')
        self.assertNotContains(res, 'Pending Counsellor')
        self.assertNotContains(res, 'Unregistered Counsellor')
        self.assertContains(res, 'Message')
        self.assertContains(res, 'Book Session')
        self.assertContains(res, 'counsellorMessageModal')
        self.assertNotContains(res, 'Immediate Crisis Help')
        self.assertNotContains(res, 'Therapist Sign In / Register')
        self.assertNotContains(res, 'Book a vetted counselor and pay securely')
        self.assertNotContains(res, 'Therapist Wallet')
        self.assertContains(res, 'overflow-x: clip')
        self.assertContains(res, 'showLiveNotificationToast')

    def test_therapist_register_login_and_portal_dashboard(self):
        # Landing page exposes therapist sign-in & application links
        landing_res = self.client.get(reverse('core:home'))
        self.assertEqual(landing_res.status_code, 200)
        self.assertContains(landing_res, '/auth/login/?role=therapist')
        self.assertContains(landing_res, '/auth/register/?role=therapist')
        registration_page = self.client.get(reverse('accounts:register') + '?role=therapist')
        self.assertNotContains(registration_page, 'consultation_fee')
        self.assertNotContains(registration_page, 'payout_phone')
        self.assertContains(registration_page, 'School Counsellor')
        self.assertContains(registration_page, 'Volunteer Counsellor')

        # Create an admin before application so we verify admin receives notification
        admin_user = User.objects.create_user(
            username='portal_admin',
            email='portal_admin@example.test',
            password='safe-test-pass-123',
            role='admin',
            is_staff=True,
            is_superuser=True,
        )

        # Therapist applies via existing accounts:register
        with patch(
            'apps.accounts.views.supabase_auth.sign_up',
            return_value={
                'id': '88888888-8888-4888-8888-888888888888',
                'email': 'peter@clinic.test',
                'identities': [{'identity_id': 'supabase-identity'}],
                'user_metadata': {'username': 'dr_peter'},
            },
        ):
            reg_res = self.client.post(reverse('accounts:register'), {
                'account_role': 'therapist',
                'full_name': 'Dr. Peter Kamau',
                'username': 'dr_peter',
                'email': 'peter@clinic.test',
                'specialization': 'Cognitive Behavioral Therapy',
                'credentials': 'KCPA License #9981',
                'experience_years': '6',
                'professional_type': 'school_counsellor',
                'languages': 'English, Swahili',
                'bio': 'Experienced CBT practitioner.',
                'password': 'safe-test-pass-123',
                'confirm_password': 'safe-test-pass-123',
            })
        self.assertRedirects(reg_res, '/auth/login/?role=therapist')

        therapist_user = User.objects.get(username='dr_peter')
        self.assertEqual(therapist_user.role, 'therapist')
        self.assertFalse(therapist_user.is_active)
        therapist = Therapist.objects.get(user=therapist_user)
        self.assertFalse(therapist.is_verified)
        self.assertFalse(therapist.is_active)
        self.assertEqual(therapist.consultation_fee, Decimal('0.00'))
        self.assertEqual(therapist.professional_type, 'school_counsellor')
        self.assertFalse(TherapistWallet.objects.filter(therapist=therapist).exists())
        self.assertTrue(
            Notification.objects.filter(
                user=admin_user,
                title='New Therapist Application Pending Review',
            ).exists()
        )

        # Unapproved therapist cannot sign in yet
        blocked_login = self.client.post(reverse('accounts:login'), {
            'username': 'dr_peter',
            'password': 'safe-test-pass-123',
            'role_mode': 'therapist',
        })
        self.assertEqual(blocked_login.status_code, 200)
        self.assertFalse(blocked_login.wsgi_request.user.is_authenticated)

        # Admin reviews & approves therapist
        self.client.force_login(admin_user)
        approve_res = self.client.post(reverse('administration:approve_therapist', args=[therapist.id]))
        self.assertRedirects(approve_res, reverse('administration:users'))
        therapist_user.refresh_from_db()
        therapist.refresh_from_db()
        self.assertTrue(therapist_user.is_active)
        self.assertTrue(therapist.is_verified)
        self.assertTrue(therapist.is_active)
        self.client.logout()

        # Approved therapist signs in via existing accounts:login -> routed to portal_dashboard
        with patch(
            'apps.accounts.views.supabase_auth.sign_in_with_password',
            return_value={
                'user': {
                    'id': '88888888-8888-4888-8888-888888888888',
                    'email': 'peter@clinic.test',
                    'email_confirmed_at': '2026-01-01T00:00:00Z',
                },
                'access_token': 'therapist-session-token',
            },
        ):
            login_res = self.client.post(reverse('accounts:login'), {
                'username': 'peter@clinic.test',
                'password': 'safe-test-pass-123',
            })
        self.assertRedirects(login_res, '/pro/')

        # Verify portal dashboard renders bookings, wallet, and notifications
        dash_res = self.client.get('/pro/')
        self.assertEqual(dash_res.status_code, 200)
        self.assertContains(dash_res, 'Dr. Peter Kamau')
        self.assertContains(dash_res, 'peter@clinic.test')
        self.assertContains(dash_res, 'Available Balance')
        self.assertContains(dash_res, 'Therapist Application Approved')
        self.assertContains(dash_res, 'Settings')
        self.assertContains(dash_res, 'Sign Out')
        self.assertContains(dash_res, 'profile-menu-trigger')
        self.assertNotContains(dash_res, 'profile-avatar dropdown-toggle')

        # Update fee & availability
        prof_res = self.client.post(reverse('therapists:portal_profile'), {
            'specialization': 'CBT & Mindfulness',
            'consultation_fee': '2500',
            'payout_phone': '0722000111',
            'languages': 'English',
            'bio': 'Updated bio.',
            'is_available': 'on',
        })
        self.assertRedirects(prof_res, '/pro/')
        therapist.refresh_from_db()
        self.assertEqual(therapist.consultation_fee, Decimal('0.00'))

    def test_temporary_therapy_room_time_gate_signaling_and_auto_close(self):
        therapist_user = User.objects.create_user(
            username='room_therapist',
            email='room_therapist@example.test',
            password='safe-test-pass-123',
            role='therapist',
        )
        therapist = Therapist.objects.create(
            user=therapist_user,
            name='Dr. Room Therapist',
            consultation_fee=Decimal('1000.00'),
            is_verified=True,
            is_active=True,
        )
        outsider = User.objects.create_user(
            username='outsider_user',
            email='outsider@example.test',
            password='safe-test-pass-123',
        )

        # 1. Future session -> room is upcoming (locked)
        future_dt = timezone.localtime(timezone.now() + timedelta(hours=2))
        future_session, _ = create_booking_with_payment(
            user=self.client_user,
            therapist=therapist,
            session_date=future_dt.date(),
            session_time=future_dt.time().replace(microsecond=0),
            provider='instant_checkout',
            auto_confirm=True,
        )
        self.assertTrue(future_session.room_code)
        client_room_entry = reverse('professional_portal:client_session_room', args=[future_session.room_code])
        counselor_room_entry = reverse('professional_portal:counselor_session_room', args=[future_session.room_code])
        room_destination = reverse('professional_portal:session_room', args=[future_session.room_code])
        self.assertTrue(Notification.objects.filter(user=self.client_user, link=client_room_entry).exists())
        self.assertTrue(Notification.objects.filter(user=therapist_user, link=counselor_room_entry).exists())
        self.assertNotEqual(client_room_entry, counselor_room_entry)

        self.client.force_login(self.client_user)
        client_appointments = self.client.get(reverse('therapists:my_appointments'))
        self.assertContains(client_appointments, client_room_entry)
        client_entry_response = self.client.get(client_room_entry)
        self.assertEqual(client_entry_response.status_code, 302)
        self.assertEqual(client_entry_response.url, room_destination)
        self.assertEqual(self.client.get(counselor_room_entry).status_code, 403)
        up_res = self.client.get(room_destination)
        self.assertEqual(up_res.status_code, 200)
        self.assertContains(up_res, 'Your private room opens at the scheduled appointment time')
        self.assertContains(up_res, 'id="roomOpensIn"')
        self.assertEqual(up_res.context['leave_url'], reverse('therapists:my_appointments'))
        self.assertEqual(up_res.context['role'], 'client')
        self.client.force_login(therapist_user)
        counselor_appointments = self.client.get(reverse('professional_portal:appointments'))
        self.assertContains(counselor_appointments, counselor_room_entry)
        counselor_entry_response = self.client.get(counselor_room_entry)
        self.assertEqual(counselor_entry_response.status_code, 302)
        self.assertEqual(counselor_entry_response.url, room_destination)
        self.assertEqual(self.client.get(client_room_entry).status_code, 403)
        counselor_room = self.client.get(room_destination)
        self.assertEqual(counselor_room.context['leave_url'], reverse('professional_portal:appointments'))
        self.assertEqual(counselor_room.context['role'], 'counselor')
        self.client.force_login(self.client_user)
        signal_status = self.client.get(
            reverse('professional_portal:session_room_signal', args=[future_session.room_code]),
        )
        self.assertEqual(signal_status.json()['room_state'], 'upcoming')
        sig_blocked = self.client.post(
            reverse('professional_portal:session_room_signal', args=[future_session.room_code]),
            data=json.dumps({'type': 'chat', 'payload': {'text': 'hello'}}),
            content_type='application/json',
        )
        self.assertEqual(sig_blocked.status_code, 403)

        # 2. Outsider gets 403 Forbidden
        self.client.force_login(outsider)
        self.assertEqual(self.client.get(reverse('professional_portal:session_room', args=[future_session.room_code])).status_code, 403)

        # 3. Live session (started 10 mins ago, 50 min duration) -> room is live & signaling works
        live_start = timezone.localtime(timezone.now() - timedelta(minutes=10))
        live_session, _ = create_booking_with_payment(
            user=self.client_user,
            therapist=therapist,
            session_date=live_start.date(),
            session_time=live_start.time().replace(microsecond=0),
            provider='instant_checkout',
            auto_confirm=True,
        )
        self.client.force_login(self.client_user)
        live_res = self.client.get(reverse('professional_portal:session_room', args=[live_session.room_code]))
        self.assertEqual(live_res.status_code, 200)
        self.assertContains(live_res, 'Consultation room')

        # Client sends privacy camera state & chat
        cam_res = self.client.post(
            reverse('professional_portal:session_room_signal', args=[live_session.room_code]),
            data=json.dumps({'type': 'chat', 'payload': {'text': 'hello'}}),
            content_type='application/json',
        )
        self.assertEqual(cam_res.status_code, 200)
        share_res = self.client.post(
            reverse('professional_portal:session_room_signal', args=[live_session.room_code]),
            data=json.dumps({'type': 'share_state', 'payload': {'enabled': True}}),
            content_type='application/json',
        )
        self.assertEqual(share_res.status_code, 200)

        # Therapist receives signal and ends the session
        self.client.force_login(therapist_user)
        rejoin_page = self.client.get(
            reverse('professional_portal:session_room', args=[live_session.room_code]),
        )
        latest_signal_id = TherapyRoomSignal.objects.filter(
            session=live_session,
        ).latest('id').id
        self.assertEqual(rejoin_page.context['signal_cursor'], latest_signal_id)
        poll_res = self.client.get(reverse('professional_portal:session_room_signal', args=[live_session.room_code]))
        self.assertEqual(poll_res.status_code, 200)
        self.assertEqual(len(poll_res.json()['signals']), 2)

        end_res = self.client.post(
            reverse('professional_portal:session_room_signal', args=[live_session.room_code]),
            data=json.dumps({'type': 'end', 'payload': {}}),
            content_type='application/json',
        )
        self.assertEqual(end_res.status_code, 200)
        self.assertEqual(end_res.json()['room_state'], 'ended')

        closed_res = self.client.get(reverse('professional_portal:session_room', args=[live_session.room_code]))
        self.assertEqual(closed_res.status_code, 403)

