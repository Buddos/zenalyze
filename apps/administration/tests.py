from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import UserActivityLog
from apps.community.models import ChatBlacklist
from apps.notifications.models import Notification
from apps.therapists.models import Therapist, TherapistWallet

User = get_user_model()


class AdminDashboardAccessAndRoutingTests(TestCase):
    def setUp(self):
        self.normal_user = User.objects.create_user(
            username='normal_member',
            email='normal@example.test',
            password='safe-test-pass-123',
            role='user',
        )
        self.admin_user = User.objects.create_user(
            username='super_admin',
            email='admin@example.test',
            password='safe-test-pass-123',
            role='admin',
            is_staff=True,
            is_superuser=True,
        )

    def test_normal_user_sign_in_goes_to_wellness_and_cannot_access_admin_dashboard(self):
        res = self.client.post(reverse('accounts:login'), {
            'username': 'normal_member',
            'password': 'safe-test-pass-123',
        })
        self.assertRedirects(res, reverse('wellness:dashboard'))

        # Normal user is blocked from admin dashboard and does not see admin nav
        admin_res = self.client.get(reverse('administration:dashboard'))
        self.assertNotEqual(admin_res.status_code, 200)

        dash_res = self.client.get(reverse('wellness:dashboard'))
        self.assertNotContains(dash_res, reverse('administration:dashboard'))

    def test_admin_sign_in_routes_to_admin_dashboard_and_supports_roles_and_broadcast(self):
        res = self.client.post(reverse('accounts:login'), {
            'username': 'super_admin',
            'password': 'safe-test-pass-123',
        })
        self.assertRedirects(res, reverse('administration:dashboard'))

        admin_dash = self.client.get(reverse('administration:dashboard'))
        self.assertEqual(admin_dash.status_code, 200)
        self.assertContains(admin_dash, 'Admin Command Center')
        self.assertContains(admin_dash, 'User &amp; Role Governance')
        self.assertContains(admin_dash, 'Zenalyze Platform Revenue')
        # Admin dashboard must NOT link to therapist wallet or therapist portal
        self.assertNotContains(admin_dash, '/therapy/wallet/')
        self.assertNotContains(admin_dash, '/therapy/portal/')

        # Admin is blocked from accessing therapist wallet/portal directly
        self.assertEqual(self.client.get(reverse('therapists:wallet')).status_code, 301)
        self.assertEqual(self.client.get(reverse('therapists:portal_dashboard')).status_code, 301)

        # Admin can view Zenalyze Revenue tab
        rev_res = self.client.get(reverse('administration:revenue'))
        self.assertEqual(rev_res.status_code, 200)
        self.assertContains(rev_res, 'Zenalyze Platform Revenue')

        # Update normal user role to therapist
        role_res = self.client.post(reverse('administration:update_user_role', args=[self.normal_user.id]), {
            'role': 'therapist',
        })
        self.assertRedirects(role_res, reverse('administration:users'))
        self.normal_user.refresh_from_db()
        self.assertEqual(self.normal_user.role, 'therapist')

        # Broadcast notification
        b_res = self.client.post(reverse('administration:broadcast_notification'), {
            'title': 'System Update',
            'message': 'New wellness features are live.',
            'link': '/notifications/',
        })
        self.assertRedirects(b_res, reverse('administration:dashboard'))
        self.assertTrue(Notification.objects.filter(title='System Update', is_global=True).exists())

    def test_admin_audit_logs_hide_sensitive_activities(self):
        UserActivityLog.objects.create(user=self.normal_user, action='login', details='Signed in')
        UserActivityLog.objects.create(user=self.normal_user, action='mood_log', details='Private mood entry')
        UserActivityLog.objects.create(user=self.normal_user, action='journal_entry', details='Private reflection')

        self.client.force_login(self.admin_user)
        logs_res = self.client.get(reverse('administration:logs'))
        self.assertEqual(logs_res.status_code, 200)
        self.assertContains(logs_res, 'Signed in')
        self.assertNotContains(logs_res, 'Private mood entry')
        self.assertNotContains(logs_res, 'Private reflection')

    def test_admin_add_school_counsellor_without_fee_or_wallet(self):
        self.client.force_login(self.admin_user)
        response = self.client.post(reverse('administration:add_therapist'), {
            'full_name': 'School Counsellor',
            'username': 'school_counsellor',
            'email': 'school-counsellor@example.test',
            'professional_type': 'school_counsellor',
        })

        self.assertRedirects(response, reverse('administration:users'))
        counsellor = Therapist.objects.get(user__username='school_counsellor')
        self.assertEqual(counsellor.consultation_fee, Decimal('0.00'))
        self.assertFalse(counsellor.is_paid_professional)
        self.assertFalse(TherapistWallet.objects.filter(therapist=counsellor).exists())

    def test_admin_add_therapist_with_random_password_forces_password_change_and_user_lifecycle(self):
        self.client.force_login(self.admin_user)

        # Admin directly adds therapist with auto-generated password
        add_res = self.client.post(reverse('administration:add_therapist'), {
            'full_name': 'Dr. Grace Wanjiku',
            'username': 'dr_grace',
            'email': 'grace@clinic.test',
            'specialization': 'Trauma & CBT',
            'credentials': 'KCPA #7721',
            'experience_years': '5',
            'professional_type': 'paid_therapist',
            'consultation_fee': '1800',
            'payout_phone': '0712345678',
        }, follow=True)
        self.assertEqual(add_res.status_code, 200)
        grace_user = User.objects.get(username='dr_grace')
        self.assertTrue(grace_user.must_change_password)
        self.assertTrue(grace_user.is_active)
        therapist = Therapist.objects.get(user=grace_user)
        self.assertTrue(therapist.is_verified)
        self.assertEqual(therapist.professional_type, 'paid_therapist')
        self.assertEqual(therapist.consultation_fee, Decimal('1800.00'))
        self.assertTrue(TherapistWallet.objects.filter(therapist=therapist).exists())

        # Extract temp password from the copyable credentials card in context
        creds = add_res.context['newly_created_therapist']
        self.assertIsNotNone(creds)
        temp_pw = creds['temp_password']
        self.assertContains(add_res, 'Copy Temporary Login Credentials')
        self.assertContains(add_res, temp_pw)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['grace@clinic.test'])
        self.assertIn(temp_pw, mail.outbox[0].body)
        self.client.logout()

        # Login works even if user types @username or mixed case or trailing space on temp password
        login_res = self.client.post(reverse('accounts:login'), {
            'username': '@DR_GRACE',
            'password': f' {temp_pw} ',
        })
        self.assertRedirects(login_res, reverse('accounts:force_password_change'))

        # Direct access to therapist portal redirects to force_password_change until changed
        portal_guard = self.client.get(reverse('therapists:portal_dashboard'))
        self.assertEqual(portal_guard.status_code, 301)

        change_res = self.client.post(reverse('accounts:force_password_change'), {
            'new_password': 'NewSecurePassword123',
            'confirm_password': 'NewSecurePassword123',
        })
        self.assertRedirects(change_res, '/pro/')
        grace_user.refresh_from_db()
        self.assertFalse(grace_user.must_change_password)

        # Admin suspend, unsuspend, deactivate, activate, block, unblock, and remove via execute_user_action
        self.client.force_login(self.admin_user)
        self.client.post(reverse('administration:execute_user_action', args=[self.normal_user.id]), {'user_action': 'block'})
        self.normal_user.refresh_from_db()
        self.assertFalse(self.normal_user.is_active)
        self.assertTrue(ChatBlacklist.objects.filter(user=self.normal_user, is_active=True).exists())

        self.client.post(reverse('administration:execute_user_action', args=[self.normal_user.id]), {'user_action': 'unblock'})
        self.normal_user.refresh_from_db()
        self.assertTrue(self.normal_user.is_active)
        self.assertFalse(ChatBlacklist.objects.filter(user=self.normal_user, is_active=True).exists())

        self.client.post(reverse('administration:execute_user_action', args=[self.normal_user.id]), {'user_action': 'deactivate'})
        self.normal_user.refresh_from_db()
        self.assertFalse(self.normal_user.is_active)

        self.client.post(reverse('administration:execute_user_action', args=[self.normal_user.id]), {'user_action': 'activate'})
        self.normal_user.refresh_from_db()
        self.assertTrue(self.normal_user.is_active)

        self.client.post(reverse('administration:execute_user_action', args=[self.normal_user.id]), {'user_action': 'remove'})
        self.assertFalse(User.objects.filter(id=self.normal_user.id).exists())
