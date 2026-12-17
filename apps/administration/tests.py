from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import UserActivityLog
from apps.community.models import ChatBlacklist
from apps.notifications.models import Notification
from apps.therapists.models import Therapist, TherapistWallet
from .models import (
    ContactMessage,
    CrisisAlert,
    CrisisResource,
    CrisisResponse,
    SystemSetting,
    TeamMember,
)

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
        self.assertNotContains(admin_dash, 'href="/admin/"')
        self.assertNotContains(admin_dash, 'Django Admin (Database)')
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


class MissingAdminSectionsTests(TestCase):
    def setUp(self):
        self.admin_user = User.objects.create_user(
            username='sections_admin',
            email='sections-admin@example.test',
            password='safe-test-pass-123',
            role='admin',
            is_staff=True,
        )
        self.normal_user = User.objects.create_user(
            username='sections_member',
            email='sections-member@example.test',
            password='safe-test-pass-123',
            role='user',
        )
        self.client.force_login(self.admin_user)

    def test_all_new_admin_sections_render_and_are_linked_from_dashboard(self):
        sections = (
            ('administration:contact_messages', 'Contact Message Inbox'),
            ('administration:crisis_resources', 'Crisis Resource Directory'),
            ('administration:team_members', 'Team Member Directory'),
            ('administration:crisis_responses', 'Crisis Response Review'),
        )
        dashboard = self.client.get(reverse('administration:dashboard'))
        self.assertEqual(dashboard.status_code, 200)

        for route_name, heading in sections:
            response = self.client.get(reverse(route_name))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, heading)
            self.assertContains(dashboard, reverse(route_name))

    def test_contact_messages_can_be_searched_filtered_and_updated(self):
        message = ContactMessage.objects.create(
            name='Taylor Example',
            email='taylor@example.test',
            subject='Support request',
            message='Please help with my account.',
        )
        response = self.client.get(
            reverse('administration:contact_messages'),
            {'q': 'Taylor', 'status': 'new'},
        )
        self.assertContains(response, 'Support request')
        self.assertContains(response, 'Please help with my account.')

        update = self.client.post(
            reverse('administration:update_contact_message_status', args=[message.id]),
            {'status': 'replied'},
        )
        self.assertRedirects(update, reverse('administration:contact_messages'))
        message.refresh_from_db()
        self.assertEqual(message.status, 'replied')

        self.client.post(
            reverse('administration:update_contact_message_status', args=[message.id]),
            {'status': 'invalid'},
        )
        message.refresh_from_db()
        self.assertEqual(message.status, 'replied')

    def test_crisis_resources_can_be_created_edited_and_deactivated(self):
        resource_data = {
            'resource_name': 'Community Support Line',
            'phone_number': '1199',
            'sms_number': '',
            'website': 'https://example.test/support',
            'description': 'Confidential support.',
            'category': 'Mental Health',
            'hours': '24/7',
            'priority': '5',
            'is_active': 'on',
        }
        invalid_resource_data = resource_data.copy()
        invalid_resource_data['resource_name'] = 'Invalid Link Resource'
        invalid_resource_data['website'] = 'javascript:alert(1)'
        invalid = self.client.post(
            reverse('administration:crisis_resources'),
            invalid_resource_data,
        )
        self.assertEqual(invalid.status_code, 200)
        self.assertFalse(
            CrisisResource.objects.filter(resource_name='Invalid Link Resource').exists()
        )

        created = self.client.post(
            reverse('administration:crisis_resources'),
            resource_data,
        )
        self.assertRedirects(created, reverse('administration:crisis_resources'))
        resource = CrisisResource.objects.get(resource_name='Community Support Line')
        self.assertTrue(resource.is_active)

        resource_data['resource_name'] = 'Updated Support Line'
        edited = self.client.post(
            reverse('administration:edit_crisis_resource', args=[resource.id]),
            resource_data,
        )
        self.assertRedirects(edited, reverse('administration:crisis_resources'))
        resource.refresh_from_db()
        self.assertEqual(resource.resource_name, 'Updated Support Line')

        self.client.post(
            reverse('administration:toggle_crisis_resource', args=[resource.id]),
        )
        resource.refresh_from_db()
        self.assertFalse(resource.is_active)

    def test_team_members_can_be_created_edited_and_unpublished(self):
        member_data = {
            'full_name': 'Jordan Example',
            'role': 'Counsellor',
            'bio': 'Provides community support.',
            'photo': '',
            'initials': 'JE',
            'linkedin': 'https://linkedin.com/in/jordan-example',
            'twitter': '',
            'github': '',
            'display_order': '2',
            'status': 'active',
        }
        created = self.client.post(
            reverse('administration:team_members'),
            member_data,
        )
        self.assertRedirects(created, reverse('administration:team_members'))
        member = TeamMember.objects.get(full_name='Jordan Example')

        member_data['role'] = 'Senior Counsellor'
        edited = self.client.post(
            reverse('administration:edit_team_member', args=[member.id]),
            member_data,
        )
        self.assertRedirects(edited, reverse('administration:team_members'))
        member.refresh_from_db()
        self.assertEqual(member.role, 'Senior Counsellor')

        self.client.post(
            reverse('administration:toggle_team_member_status', args=[member.id]),
        )
        member.refresh_from_db()
        self.assertEqual(member.status, 'inactive')

    def test_crisis_responses_can_be_searched_and_status_updated(self):
        alert = CrisisAlert.objects.create(
            title='Support check-in',
            message='Please reach out for support.',
            created_by=self.admin_user,
        )
        crisis_response = CrisisResponse.objects.create(
            alert=alert,
            user=self.normal_user,
            response_text='I would like someone to contact me.',
        )

        response = self.client.get(
            reverse('administration:crisis_responses'),
            {'q': 'contact me', 'status': 'received'},
        )
        self.assertContains(response, 'I would like someone to contact me.')
        self.assertContains(response, 'Restricted review')

        update = self.client.post(
            reverse('administration:update_crisis_response_status', args=[crisis_response.id]),
            {'status': 'reviewed'},
        )
        self.assertRedirects(update, reverse('administration:crisis_responses'))
        crisis_response.refresh_from_db()
        self.assertEqual(crisis_response.status, 'reviewed')

    def test_settings_apply_site_identity_and_only_close_member_registration(self):
        saved = self.client.post(reverse('administration:settings'), {
            'site_name': 'Calm Harbor',
            'contact_email': 'care@example.test',
            'default_motivation': 'mindfulness',
        })
        self.assertRedirects(saved, reverse('administration:settings'))
        self.assertEqual(
            SystemSetting.objects.get(setting_key='site_name').setting_value,
            'Calm Harbor',
        )
        self.assertEqual(
            SystemSetting.objects.get(setting_key='allow_registrations').setting_value,
            '0',
        )

        admin_settings = self.client.get(reverse('administration:settings'))
        self.assertContains(admin_settings, 'Calm Harbor Control')
        self.assertContains(admin_settings, 'Email confirmation remains required')
        contact_page = self.client.get(reverse('core:contact'))
        self.assertContains(contact_page, 'Calm Harbor')
        self.assertContains(contact_page, 'care@example.test')

        self.client.logout()
        member_registration = self.client.get(reverse('accounts:register'))
        self.assertRedirects(member_registration, reverse('accounts:login'))
        counsellor_registration = self.client.get(
            reverse('accounts:register'),
            {'role': 'therapist'},
        )
        self.assertEqual(counsellor_registration.status_code, 200)

    def test_non_admins_cannot_access_new_admin_sections(self):
        self.client.force_login(self.normal_user)
        for route_name in (
            'administration:contact_messages',
            'administration:crisis_resources',
            'administration:team_members',
            'administration:crisis_responses',
        ):
            self.assertNotEqual(
                self.client.get(reverse(route_name)).status_code,
                200,
            )
