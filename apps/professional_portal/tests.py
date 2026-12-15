from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.notifications.models import Notification
from apps.therapists.encryption import decrypt_note, encrypt_note
from apps.therapists.models import (
    FollowUp,
    ProfessionalAvailability,
    SessionNote,
    SessionNoteAddendum,
    SessionNoteAudit,
    Therapist,
    TherapistConversation,
    TherapistMessage,
    TherapyResource,
    TherapySession,
)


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


class SessionNotePortalTests(TestCase):
    def setUp(self):
        self.therapist_user = User.objects.create_user(
            username='session_note_therapist',
            email='session-note-therapist@example.test',
            password='safe-test-pass-123',
            role='therapist',
            full_name='Session Note Therapist',
        )
        self.therapist = Therapist.objects.create(
            user=self.therapist_user,
            name='Session Note Therapist',
            is_active=True,
        )
        self.client_user = User.objects.create_user(
            username='session_note_client',
            email='session-note-client@example.test',
            password='safe-test-pass-123',
            full_name='Session Note Client',
        )
        self.session = TherapySession.objects.create(
            user=self.client_user,
            therapist=self.therapist,
            session_date=timezone.localdate(),
            status='completed',
        )
        self.client.force_login(self.therapist_user)

    def _note_data(self, **overrides):
        data = {
            'template': 'individual',
            'delivery_mode': 'online',
            'presenting_concerns': 'Client reports anxiety related to exams.',
            'client_observations': '',
            'discussion_summary': 'Discussed triggers and support options.',
            'interventions': '',
            'client_response': '',
            'progress': '',
            'risk_safety': '',
            'recommendations': '',
            'action_plan': 'Practice grounding before study sessions.',
            'subjective': '',
            'objective': '',
            'assessment': '',
            'plan': '',
            'follow_up_date': (timezone.localdate() + timezone.timedelta(days=7)).isoformat(),
        }
        data.update(overrides)
        return data

    def test_completed_session_autosaves_encrypted_draft_and_finalization_locks_it(self):
        create_response = self.client.post(
            reverse('professional_portal:session_note_create', args=[self.session.id]),
            self._note_data(action='save_draft'),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )

        self.assertEqual(create_response.status_code, 200)
        self.assertEqual(create_response.json()['status'], 'created')
        note = SessionNote.objects.get(session=self.session, therapist=self.therapist)
        self.assertTrue(note.draft)
        self.assertNotIn('anxiety related', note.encrypted_content)
        self.assertIn('anxiety related', decrypt_note(note.encrypted_content))
        self.assertTrue(SessionNoteAudit.objects.filter(note=note, action='create').exists())

        finalize_response = self.client.post(
            reverse('professional_portal:session_note_detail', args=[note.id]),
            self._note_data(action='finalize'),
        )

        self.assertRedirects(
            finalize_response,
            reverse('professional_portal:session_note_detail', args=[note.id]),
        )
        note.refresh_from_db()
        self.assertFalse(note.draft)
        self.assertIsNotNone(note.finalized_at)
        finalized_content = note.encrypted_content
        self.assertTrue(SessionNoteAudit.objects.filter(note=note, action='finalize').exists())
        follow_up = FollowUp.objects.get(source_note=note)
        self.assertEqual(follow_up.client, self.client_user)
        self.assertEqual(follow_up.outcome, 'Follow-up scheduled; see the linked session note.')

        self.client.post(
            reverse('professional_portal:session_note_detail', args=[note.id]),
            self._note_data(action='save_draft', discussion_summary='Attempted edit after finalization.'),
        )
        note.refresh_from_db()
        self.assertEqual(note.encrypted_content, finalized_content)
        self.assertNotIn('Attempted edit', decrypt_note(note.encrypted_content))

        addendum_text = 'Correction: follow-up date confirmed with the client.'
        self.client.post(
            reverse('professional_portal:session_note_addendum', args=[note.id]),
            {'content': addendum_text},
        )
        addendum = SessionNoteAddendum.objects.get(note=note)
        self.assertNotIn(addendum_text, addendum.encrypted_content)
        self.assertEqual(decrypt_note(addendum.encrypted_content), addendum_text)
        note.refresh_from_db()
        self.assertEqual(note.encrypted_content, finalized_content)
        self.assertTrue(SessionNoteAudit.objects.filter(note=note, action='addendum').exists())

        detail_response = self.client.get(
            reverse('professional_portal:session_note_detail', args=[note.id]),
        )
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(detail_response, 'Client reports anxiety related to exams.')
        self.assertContains(detail_response, addendum_text)
        self.assertTrue(SessionNoteAudit.objects.filter(note=note, action='read').exists())
        export_response = self.client.post(
            reverse('professional_portal:session_note_export', args=[note.id]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(export_response.status_code, 200)
        self.assertTrue(SessionNoteAudit.objects.filter(note=note, action='export').exists())

        follow_up.due_at = timezone.now() - timezone.timedelta(minutes=1)
        follow_up.save(update_fields=['due_at'])
        reminder_response = self.client.get(reverse('professional_portal:notifications_feed'))
        self.assertEqual(reminder_response.status_code, 200)
        reminder = Notification.objects.get(
            user=self.therapist_user,
            title='Counsellor follow-up due',
        )
        self.assertEqual(reminder.link, reverse('professional_portal:follow_ups'))
        self.assertNotIn('grounding', reminder.message)
        self.client.get(reverse('professional_portal:notifications_feed'))
        self.assertEqual(Notification.objects.filter(
            user=self.therapist_user,
            title='Counsellor follow-up due',
        ).count(), 1)

        follow_up_response = self.client.post(
            reverse('professional_portal:follow_up_complete', args=[follow_up.id]),
        )
        self.assertRedirects(follow_up_response, reverse('professional_portal:follow_ups'))
        follow_up.refresh_from_db()
        self.assertTrue(follow_up.is_completed)
        self.assertIsNotNone(follow_up.completed_at)

    def test_notes_are_limited_to_assigned_counsellor_and_deny_platform_admin(self):
        other_user = User.objects.create_user(
            username='session_note_other_therapist',
            email='session-note-other@example.test',
            password='safe-test-pass-123',
            role='therapist',
        )
        other_therapist = Therapist.objects.create(
            user=other_user,
            name='Other Session Note Therapist',
            is_active=True,
        )
        other_note = SessionNote.objects.create(
            therapist=other_therapist,
            client=self.client_user,
            encrypted_content=encrypt_note('confidential'),
        )

        forbidden_note_response = self.client.get(
            reverse('professional_portal:session_note_detail', args=[other_note.id]),
        )
        self.assertEqual(forbidden_note_response.status_code, 404)

        other_session = TherapySession.objects.create(
            user=self.client_user,
            therapist=other_therapist,
            session_date=timezone.localdate(),
            status='completed',
        )
        forbidden_create_response = self.client.get(
            reverse('professional_portal:session_note_create', args=[other_session.id]),
        )
        self.assertEqual(forbidden_create_response.status_code, 404)

        admin_user = User.objects.create_user(
            username='session_note_platform_admin',
            email='session-note-admin@example.test',
            password='safe-test-pass-123',
            role='admin',
        )
        self.client.force_login(admin_user)
        admin_response = self.client.get(reverse('professional_portal:session_notes'))
        self.assertEqual(admin_response.status_code, 403)

    def test_notes_overview_lists_only_the_assigned_counsellors_records(self):
        own_note = SessionNote.objects.create(
            therapist=self.therapist,
            client=self.client_user,
            session=self.session,
            encrypted_content=encrypt_note('private clinical note'),
        )
        other_user = User.objects.create_user(
            username='session_note_hidden_therapist',
            email='session-note-hidden@example.test',
            password='safe-test-pass-123',
            role='therapist',
        )
        other_therapist = Therapist.objects.create(
            user=other_user,
            name='Hidden Therapist',
            is_active=True,
        )
        SessionNote.objects.create(
            therapist=other_therapist,
            client=self.client_user,
            encrypted_content=encrypt_note('another private note'),
        )

        response = self.client.get(reverse('professional_portal:session_notes'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'Client ID {self.client_user.id}')
        self.assertNotContains(response, 'another private note')
        self.assertEqual(list(response.context['notes']), [own_note])


class CounselorDashboardPagesTests(TestCase):
    def setUp(self):
        self.therapist_user = User.objects.create_user(
            username='dashboard_counsellor',
            email='dashboard-counsellor@example.test',
            password='safe-test-pass-123',
            role='therapist',
            full_name='Dashboard Counsellor',
        )
        self.therapist = Therapist.objects.create(
            user=self.therapist_user,
            name='Dashboard Counsellor',
            specialization='Anxiety support',
            is_active=True,
            is_verified=True,
        )
        self.client_user = User.objects.create_user(
            username='dashboard_client',
            email='dashboard-client@example.test',
            password='safe-test-pass-123',
            full_name='Dashboard Client',
        )
        self.session = TherapySession.objects.create(
            user=self.client_user,
            therapist=self.therapist,
            session_date=timezone.localdate(),
            status='completed',
        )
        self.note = SessionNote.objects.create(
            therapist=self.therapist,
            client=self.client_user,
            session=self.session,
            encrypted_content=encrypt_note('Private session note contents.'),
            draft=False,
        )
        self.follow_up = FollowUp.objects.create(
            therapist=self.therapist,
            client=self.client_user,
            session=self.session,
            source_note=self.note,
            due_at=timezone.now() + timezone.timedelta(days=2),
            outcome='Review the agreed plan.',
        )
        self.client.force_login(self.therapist_user)

    def test_sidebar_destinations_render_data_backed_counselor_pages(self):
        resource = TherapyResource.objects.create(
            title='Grounding guide',
            description='A practical grounding exercise.',
            category='Anxiety',
            resource_type='article',
            url='https://example.test/grounding',
        )
        peer_user = User.objects.create_user(
            username='dashboard_peer',
            email='dashboard-peer@example.test',
            password='safe-test-pass-123',
            role='therapist',
        )
        Therapist.objects.create(
            user=peer_user,
            name='Verified Peer',
            specialization='Family support',
            is_active=True,
            is_verified=True,
        )

        pages = (
            ('insights', 'pro/insights.html'),
            ('resources', 'pro/resources.html'),
            ('referrals', 'pro/referrals.html'),
            ('reports', 'pro/reports.html'),
        )
        for route_name, template_name in pages:
            response = self.client.get(reverse(f'professional_portal:{route_name}'))
            with self.subTest(page=route_name):
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, template_name)
                self.assertNotContains(response, 'Coming soon')

        insights = self.client.get(reverse('professional_portal:insights'))
        self.assertEqual(insights.context['client_count'], 1)
        self.assertEqual(insights.context['completed_count'], 1)
        self.assertEqual(insights.context['open_follow_up_count'], 1)
        self.assertEqual(len(insights.context['trend']), 6)

        resource_response = self.client.get(reverse('professional_portal:resources'), {'q': 'grounding'})
        self.assertContains(resource_response, resource.title)
        self.assertContains(resource_response, 'https://example.test/grounding')
        self.assertEqual(list(resource_response.context['resources']), [resource])

        referrals = self.client.get(reverse('professional_portal:referrals'))
        directory = list(referrals.context['referral_directory'])
        self.assertEqual([person.name for person in directory], ['Verified Peer'])
        self.assertContains(referrals, 'View profile and contact')

        report = self.client.get(reverse('professional_portal:reports'))
        self.assertEqual(report.context['session_count'], 1)
        self.assertEqual(report.context['completed_count'], 1)
        self.assertEqual(report.context['notes_count'], 1)

    def test_follow_up_and_client_views_link_to_each_other_and_related_records(self):
        follow_ups = self.client.get(reverse('professional_portal:follow_ups'), {'status': 'open'})
        client_url = reverse('professional_portal:client_detail', args=[self.client_user.id])
        note_url = reverse('professional_portal:session_note_detail', args=[self.note.id])
        self.assertEqual(follow_ups.status_code, 200)
        self.assertContains(follow_ups, client_url)
        self.assertContains(follow_ups, f'{client_url}#session-{self.session.id}')
        self.assertContains(follow_ups, note_url)

        profile = self.client.get(client_url)
        self.assertEqual(profile.status_code, 200)
        self.assertContains(profile, f'id="session-{self.session.id}"')
        self.assertContains(profile, note_url)
        self.assertContains(profile, reverse('professional_portal:follow_up_complete', args=[self.follow_up.id]))

        notes = self.client.get(reverse('professional_portal:session_notes'))
        self.assertContains(notes, client_url)

    def test_follow_up_filters_are_scoped_and_invalid_filter_returns_bad_request(self):
        overdue = FollowUp.objects.create(
            therapist=self.therapist,
            client=self.client_user,
            due_at=timezone.now() - timezone.timedelta(days=1),
        )
        open_response = self.client.get(reverse('professional_portal:follow_ups'), {'status': 'open'})
        self.assertEqual(open_response.status_code, 200)
        self.assertEqual(set(open_response.context['follow_ups']), {self.follow_up, overdue})
        self.assertEqual(open_response.context['open_count'], 2)
        self.assertEqual(open_response.context['overdue_count'], 1)

        overdue_response = self.client.get(reverse('professional_portal:follow_ups'), {'status': 'overdue'})
        self.assertEqual(list(overdue_response.context['follow_ups']), [overdue])
        completed_response = self.client.get(reverse('professional_portal:follow_ups'), {'status': 'completed'})
        self.assertEqual(list(completed_response.context['follow_ups']), [])

        invalid_response = self.client.get(reverse('professional_portal:follow_ups'), {'status': 'unknown'})
        self.assertEqual(invalid_response.status_code, 400)
        self.assertContains(invalid_response, 'filter is not available', status_code=400)

    def test_resource_links_reject_unsafe_schemes(self):
        unsafe_resource = TherapyResource.objects.create(
            title='Unsafe link',
            category='General',
            url='javascript:alert(1)',
        )
        response = self.client.get(reverse('professional_portal:resources'))
        self.assertContains(response, unsafe_resource.title)
        self.assertNotContains(response, 'href="javascript:alert(1)"')
        rendered_resource = next(
            item for item in response.context['resources']
            if item.id == unsafe_resource.id
        )
        self.assertEqual(rendered_resource.safe_url, '')


class CounsellorInboxTests(TestCase):
    def setUp(self):
        self.client_user = User.objects.create_user(
            username='messaging_client',
            email='messaging-client@example.test',
            password='safe-test-pass-123',
            full_name='Messaging Client',
            role='user',
        )
        self.therapist_user = User.objects.create_user(
            username='messaging_counsellor',
            email='messaging-counsellor@example.test',
            password='safe-test-pass-123',
            full_name='Messaging Counsellor',
            role='therapist',
        )
        self.therapist = Therapist.objects.create(
            user=self.therapist_user,
            name='Messaging Counsellor',
            specialization='Stress and anxiety',
            is_verified=True,
            is_active=True,
        )
        self.api_url = reverse('therapists:conversation_api', args=[self.therapist.id])

    def test_conversation_api_returns_json_for_unauthenticated_requests(self):
        response = self.client.get(self.api_url)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {
            'error': 'Your sign-in session has expired. Please sign in again.',
        })

    def test_user_enquiry_reuses_conversation_and_counsellor_can_reply(self):
        self.client.force_login(self.client_user)
        empty_response = self.client.get(self.api_url)
        self.assertEqual(empty_response.status_code, 200)
        self.assertIsNone(empty_response.json()['conversation_id'])
        self.assertEqual(TherapistConversation.objects.count(), 0)

        first_message = '<b>Hello, I would like to ask about counselling.</b>'
        for body in (first_message, 'Are you available for an introduction?'):
            response = self.client.post(self.api_url, {'message': body})
            self.assertEqual(response.status_code, 200)

        conversation = TherapistConversation.objects.get(
            client=self.client_user,
            therapist=self.therapist,
        )
        self.assertEqual(TherapistConversation.objects.count(), 1)
        self.assertEqual(TherapistMessage.objects.filter(conversation=conversation).count(), 2)
        self.assertEqual(
            Notification.objects.filter(user=self.therapist_user, type='message').count(),
            2,
        )

        self.client.force_login(self.therapist_user)
        inbox_response = self.client.get(reverse('professional_portal:messages'))
        self.assertEqual(inbox_response.status_code, 200)
        self.assertEqual(inbox_response.context['unread_message_count'], 2)
        self.assertContains(inbox_response, self.client_user.display_title)
        self.assertContains(inbox_response, 'Are you available')

        thread_url = reverse('professional_portal:messages_thread', args=[conversation.id])
        thread_response = self.client.get(thread_url)
        self.assertEqual(thread_response.status_code, 200)
        self.assertContains(thread_response, '&lt;b&gt;Hello')
        self.assertEqual(
            TherapistMessage.objects.filter(conversation=conversation, read_at__isnull=True).count(),
            0,
        )
        self.assertEqual(thread_response.context['unread_message_count'], 0)

        reply_response = self.client.post(thread_url, {'message': 'Yes, I can arrange an introduction.'})
        self.assertRedirects(reply_response, thread_url)
        client_notification = Notification.objects.get(
            user=self.client_user,
            title='Messaging Counsellor replied',
        )
        self.assertEqual(
            client_notification.link,
            f"{reverse('therapists:therapists')}?message_counsellor={self.therapist.id}",
        )

        self.client.force_login(self.client_user)
        history_response = self.client.get(self.api_url)
        self.assertEqual(len(history_response.json()['messages']), 3)
        client_notification.refresh_from_db()
        self.assertTrue(client_notification.is_read)

    def test_conversation_access_is_participant_scoped_and_unavailable_status_is_visible(self):
        self.client.force_login(self.client_user)
        self.client.post(self.api_url, {'message': 'A private first message.'})
        conversation = TherapistConversation.objects.get(client=self.client_user)

        other_client = User.objects.create_user(
            username='another_messaging_client',
            email='another-messaging-client@example.test',
            password='safe-test-pass-123',
            role='user',
        )
        self.client.force_login(other_client)
        other_history = self.client.get(self.api_url)
        self.assertIsNone(other_history.json()['conversation_id'])
        self.assertEqual(other_history.json()['messages'], [])

        other_therapist_user = User.objects.create_user(
            username='another_messaging_counsellor',
            email='another-messaging-counsellor@example.test',
            password='safe-test-pass-123',
            role='therapist',
        )
        Therapist.objects.create(
            user=other_therapist_user,
            name='Another Counsellor',
            is_verified=True,
            is_active=True,
        )
        self.client.force_login(other_therapist_user)
        unauthorized_thread = self.client.get(
            reverse('professional_portal:messages_thread', args=[conversation.id]),
        )
        self.assertEqual(unauthorized_thread.status_code, 404)

        self.therapist.is_active = False
        self.therapist.save(update_fields=['is_active'])
        self.client.force_login(self.client_user)
        availability = self.client.get(self.api_url).json()['counsellor']['available']
        self.assertFalse(availability)
        queued_message = self.client.post(self.api_url, {'message': 'I understand you may reply later.'})
        self.assertEqual(queued_message.status_code, 200)

        self.client.force_login(self.therapist_user)
        self.assertEqual(
            self.client.get(reverse('professional_portal:messages')).status_code,
            200,
        )

    def test_unverified_counsellors_cannot_receive_enquiries_and_thread_rate_limit_applies(self):
        unverified_user = User.objects.create_user(
            username='unverified_messaging_counsellor',
            email='unverified-messaging@example.test',
            password='safe-test-pass-123',
            role='therapist',
        )
        unverified = Therapist.objects.create(
            user=unverified_user,
            name='Unverified Counsellor',
            is_verified=False,
            is_active=True,
        )
        self.client.force_login(self.client_user)
        unavailable_response = self.client.get(
            reverse('therapists:conversation_api', args=[unverified.id]),
        )
        self.assertEqual(unavailable_response.status_code, 404)
        self.assertEqual(
            unavailable_response.json(),
            {'error': 'This counsellor is not available.'},
        )

        self.client.post(self.api_url, {'message': 'One short enquiry.'})
        conversation = TherapistConversation.objects.get(client=self.client_user, therapist=self.therapist)
        conversation.client_rate_started_at = timezone.now()
        conversation.client_rate_count = 20
        conversation.save(update_fields=['client_rate_started_at', 'client_rate_count'])
        limited_response = self.client.post(self.api_url, {'message': 'One more enquiry.'})
        self.assertEqual(limited_response.status_code, 429)
        self.assertEqual(TherapistMessage.objects.count(), 1)
