from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.notifications.models import Notification
from apps.therapists.models import ProfessionalAvailability, Therapist


User = get_user_model()


class TherapistNotificationTests(TestCase):
    def setUp(self):
        self.therapist_user = User.objects.create_user(
            username='therapist_notifications',
            email='therapist-notifications@example.test',
            password='safe-test-pass-123',
            role='therapist',
        )
        Therapist.objects.create(
            user=self.therapist_user,
            name='Therapist Notifications',
            is_active=True,
        )
        self.other_user = User.objects.create_user(
            username='other_therapist_notifications',
            email='other-therapist@example.test',
            password='safe-test-pass-123',
            role='therapist',
        )
        Therapist.objects.create(
            user=self.other_user,
            name='Other Therapist',
            is_active=True,
        )
        self.own_unread = Notification.objects.create(
            user=self.therapist_user,
            title='Your appointment',
        )
        self.own_read = Notification.objects.create(
            user=self.therapist_user,
            title='Already read',
            is_read=True,
        )
        self.other_unread = Notification.objects.create(
            user=self.other_user,
            title='Another therapist appointment',
        )
        self.global_unread = Notification.objects.create(
            is_global=True,
            title='Global notice',
        )
        self.client.force_login(self.therapist_user)

    def test_portal_feed_includes_only_own_unread_notifications(self):
        response = self.client.get(reverse('professional_portal:notifications_feed'))

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['unread_count'], 1)
        self.assertEqual(
            [item['id'] for item in payload['notifications']],
            [self.own_unread.id],
        )

    def test_notification_page_keeps_links_until_explicitly_marked_read(self):
        self.own_unread.link = '/pro/appointments/'
        self.own_unread.save(update_fields=['link'])

        page = self.client.get(reverse('professional_portal:notifications'))

        self.assertEqual(page.status_code, 200)
        self.assertContains(page, self.own_unread.title)
        self.assertContains(page, '/pro/appointments/')
        self.assertContains(page, 'Mark as read')
        self.own_unread.refresh_from_db()
        self.assertFalse(self.own_unread.is_read)

        response = self.client.post(
            reverse('professional_portal:notification_read', args=[self.own_unread.id]),
        )

        self.assertRedirects(response, reverse('professional_portal:notifications'))
        self.own_unread.refresh_from_db()
        self.assertTrue(self.own_unread.is_read)
        self.assertNotContains(
            self.client.get(reverse('professional_portal:notifications')),
            self.own_unread.title,
        )

    def test_portal_feed_sends_counselor_group_start_reminder_with_room_link(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.community.models import GroupCounsellingRegistration, GroupCounsellingSession

        therapist = Therapist.objects.get(user=self.therapist_user)
        session = GroupCounsellingSession.objects.create(
            title='Counsellor Start Reminder',
            description='A facilitated group.',
            category='stress_management',
            facilitator=therapist,
            starts_at=timezone.now() - timedelta(minutes=2),
            capacity=8,
            session_format='virtual',
        )
        GroupCounsellingRegistration.objects.create(
            session=session,
            participant=self.other_user,
        )

        response = self.client.get(reverse('professional_portal:notifications_feed'))

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        room_link = reverse('community:group_counselling_room', args=[session.id])
        self.assertEqual(
            payload['due_reminders'][0]['link'],
            room_link,
        )
        self.assertTrue(
            any(
                notification['link'] == room_link
                and 'starting' in notification['title'].lower()
                for notification in payload['notifications']
            )
        )

    def test_mark_single_read_is_owner_scoped(self):
        response = self.client.post(
            reverse('professional_portal:notification_read', args=[self.own_unread.id]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )

        self.assertEqual(response.status_code, 200)
        self.own_unread.refresh_from_db()
        self.assertTrue(self.own_unread.is_read)
        self.assertIsNotNone(self.own_unread.read_at)
        self.assertEqual(response.json()['unread_count'], 0)
        self.assertEqual(
            self.client.post(
                reverse('professional_portal:notification_read', args=[self.other_unread.id]),
            ).status_code,
            404,
        )

    def test_mark_all_read_changes_only_own_unread_notifications(self):
        response = self.client.post(
            reverse('professional_portal:notifications_read_all'),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'ok', 'unread_count': 0})
        self.own_unread.refresh_from_db()
        self.other_unread.refresh_from_db()
        self.global_unread.refresh_from_db()
        self.assertTrue(self.own_unread.is_read)
        self.assertFalse(self.other_unread.is_read)
        self.assertFalse(self.global_unread.is_read)


class TherapistAccountSettingsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='therapist_account',
            email='therapist-account@example.test',
            password='safe-test-pass-123',
            role='therapist',
        )
        Therapist.objects.create(user=self.user, name='Therapist Account', is_active=True)
        self.client.force_login(self.user)

    def test_profile_and_settings_render_inside_the_portal(self):
        profile = self.client.get(reverse('professional_portal:profile'))
        settings = self.client.get(reverse('professional_portal:settings'))

        self.assertEqual(profile.status_code, 200)
        self.assertTemplateUsed(profile, 'pro/profile.html')
        self.assertContains(profile, 'Save Profile')
        self.assertEqual(settings.status_code, 200)
        self.assertTemplateUsed(settings, 'pro/settings.html')
        self.assertContains(settings, 'Security and password')
        self.assertContains(settings, 'Theme changes apply immediately')
        self.assertContains(settings, reverse('accounts:update_theme'))

    def test_professional_menu_and_sidebar_use_verification_and_portal_routes(self):
        response = self.client.get(reverse('professional_portal:overview'))

        self.assertEqual(response.status_code, 200)
        for label in (
            'Counsellor Portal',
            'Professional Counsellor',
            'My Professional Account',
            'Professional Profile',
            'Qualifications &amp; Credentials',
            'Availability &amp; Schedule',
            'Earnings &amp; Payouts',
            'Account Preferences',
            'Notification Preferences',
            'Privacy &amp; Security',
            'Appearance &amp; Theme',
            'Terms &amp; Professional Guidelines',
            'Follow-ups',
            'Group Counselling',
            'Sign Out',
        ):
            self.assertContains(response, label)
        self.assertNotContains(response, 'Verified Professional')
        self.assertContains(response, reverse('professional_portal:earnings'))
        self.assertContains(response, reverse('professional_portal:follow_ups'))

        self.user.therapist_profile.is_verified = True
        self.user.therapist_profile.save(update_fields=['is_verified'])
        verified_response = self.client.get(reverse('professional_portal:overview'))
        self.assertContains(verified_response, 'Verified Professional')

    def test_earnings_and_follow_ups_load_in_the_portal(self):
        self.assertEqual(self.client.get(reverse('professional_portal:earnings')).status_code, 200)
        self.assertEqual(self.client.get(reverse('professional_portal:follow_ups')).status_code, 200)

    def test_availability_page_saves_working_hours_breaks_and_blocked_dates(self):
        response = self.client.post(reverse('professional_portal:availability'), {
            'monday_enabled': 'on',
            'monday_start': '09:00',
            'monday_end': '17:00',
            'breaks': '12:00-13:00\n15:00-15:15',
            'blocked_dates': '2026-12-25\n2027-01-01',
            'session_duration_minutes': '50',
            'daily_limit': '6',
            'advance_window_days': '45',
            'allows_virtual': 'on',
            'allows_physical': 'on',
            'physical_locations': 'Main Clinic\nNorth Office',
        })

        self.assertRedirects(response, reverse('professional_portal:availability'))
        availability = ProfessionalAvailability.objects.get(therapist=self.user.therapist_profile)
        self.assertEqual(availability.working_hours['monday'], {'start': '09:00', 'end': '17:00'})
        self.assertEqual(availability.breaks, [
            {'start': '12:00', 'end': '13:00'},
            {'start': '15:00', 'end': '15:15'},
        ])
        self.assertEqual(availability.blocked_dates, ['2026-12-25', '2027-01-01'])
        self.assertEqual(availability.daily_limit, 6)
        self.assertEqual(availability.physical_locations, ['Main Clinic', 'North Office'])

    def test_invalid_availability_schedule_is_reported_without_saving(self):
        response = self.client.post(reverse('professional_portal:availability'), {
            'monday_enabled': 'on',
            'monday_start': '17:00',
            'monday_end': '09:00',
            'breaks': '13:00-12:00',
            'blocked_dates': 'not-a-date',
            'session_duration_minutes': '50',
            'daily_limit': '8',
            'advance_window_days': '30',
            'allows_virtual': 'on',
        })

        self.assertEqual(response.status_code, 400)
        self.assertContains(response, 'Monday must end after it starts.', status_code=400)
        availability = ProfessionalAvailability.objects.get(therapist=self.user.therapist_profile)
        self.assertEqual(availability.working_hours, {})
        self.assertEqual(availability.breaks, [])

    def test_profile_and_settings_updates_redirect_back_to_portal(self):
        profile_response = self.client.post(
            reverse('professional_portal:profile'),
            {
                'full_name': 'Therapist Updated',
                'display_name': 'T. Updated',
                'email': 'therapist-updated@example.test',
                'emergency_contact_name': 'Trusted Contact',
                'emergency_contact_phone': '0712345678',
                'professional_name': 'Dr. Therapist Updated',
                'specialization': 'Anxiety support',
                'bio': 'A professional profile biography.',
                'professional_email': 'professional@example.test',
                'professional_phone': '0712345678',
            },
        )
        self.assertRedirects(profile_response, reverse('professional_portal:profile'))
        self.user.refresh_from_db()
        self.assertEqual(self.user.full_name, 'Therapist Updated')
        self.assertEqual(self.user.email, 'therapist-updated@example.test')
        therapist = self.user.therapist_profile
        self.assertEqual(therapist.name, 'Dr. Therapist Updated')
        self.assertEqual(therapist.specialization, 'Anxiety support')
        self.assertEqual(therapist.bio, 'A professional profile biography.')
        self.assertEqual(therapist.email, 'professional@example.test')
        self.assertEqual(therapist.phone, '0712345678')

        settings_response = self.client.post(
            reverse('professional_portal:settings'),
            {'action': 'update_username', 'username': 'therapist.updated'},
        )
        self.assertRedirects(settings_response, reverse('professional_portal:settings'))
        self.user.refresh_from_db()
        self.assertEqual(self.user.username, 'therapist.updated')
