import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.community.models import CommunityMessage
from .models import Notification


User = get_user_model()


class LiveNotificationsAndCommunityToastTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user(
            username='alice_live',
            email='alice_live@example.test',
            password='safe-password-123',
        )
        self.bob = User.objects.create_user(
            username='bob_live',
            email='bob_live@example.test',
            password='safe-password-123',
        )

    def test_live_pulse_delivers_realtime_notifications_and_community_toast(self):
        Notification.objects.create(
            user=self.alice,
            type='wellness',
            title='Booking Confirmed',
            message='Your session is ready.',
        )
        msg = CommunityMessage.objects.create(
            user=self.bob,
            message='Hey everyone, how is your evening going?',
        )

        # Alice sees her unread notification AND Bob's community chat toast
        self.client.force_login(self.alice)
        res = self.client.get(reverse('notifications:live_pulse'))
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data['unread_count'], 1)
        self.assertEqual(data['notifications'][0]['title'], 'Booking Confirmed')
        self.assertIsNotNone(data['latest_community_message'])
        self.assertEqual(data['latest_community_message']['id'], msg.id)
        self.assertIn('evening going', data['latest_community_message']['message'])

        # Passing since_chat_id=msg.id suppresses duplicate toast
        res_dup = self.client.get(reverse('notifications:live_pulse'), {'since_chat_id': msg.id})
        self.assertIsNone(res_dup.json()['latest_community_message'])

        # Mark all read via AJAX clears unread_count immediately
        mark_res = self.client.post(
            reverse('notifications:mark_all_read'),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(mark_res.status_code, 200)
        res_after = self.client.get(reverse('notifications:live_pulse'))
        self.assertEqual(res_after.json()['unread_count'], 0)

        # Bob does NOT receive a toast for his own community chat message
        self.client.force_login(self.bob)
        bob_res = self.client.get(reverse('notifications:live_pulse'))
        self.assertIsNone(bob_res.json()['latest_community_message'])

    def test_calendar_reminder_creation_due_dispatch_and_deletion(self):
        from datetime import date, time
        from django.utils import timezone
        from .models import UserReminder

        self.client.force_login(self.alice)
        today = timezone.localdate()
        res = self.client.post(reverse('notifications:add_reminder'), {
            'title': 'Evening Meditation',
            'reminder_type': 'meditation',
            'reminder_date': today.isoformat(),
            'reminder_time': '00:01',
            'message': '10-minute breathing reset',
        })
        self.assertRedirects(res, reverse('notifications:notifications'))

        rem = UserReminder.objects.get(user=self.alice, title='Evening Meditation')
        self.assertEqual(rem.reminder_date, today)
        self.assertFalse(rem.is_recurring)
        self.assertIn('https://calendar.google.com/calendar/render', rem.google_calendar_url)
        self.assertIn('Evening+Meditation', rem.google_calendar_url)

        # Calling live_pulse dispatches due calendar reminder into real-time Notification bell + ringtone payload
        pulse = self.client.get(reverse('notifications:live_pulse'))
        self.assertEqual(pulse.status_code, 200)
        self.assertEqual(pulse.json()['unread_count'], 1)
        self.assertEqual(len(pulse.json()['due_reminders']), 1)
        self.assertEqual(pulse.json()['due_reminders'][0]['title'], 'Evening Meditation')
        self.assertIn('Evening Meditation', pulse.json()['notifications'][0]['title'])

        # Delete reminder
        del_res = self.client.post(reverse('notifications:delete_reminder', args=[rem.id]))
        self.assertRedirects(del_res, reverse('notifications:notifications'))
        self.assertFalse(UserReminder.objects.filter(id=rem.id).exists())

    def test_expired_scheduled_reminders_disappear_but_custom_and_recurring_remain(self):
        from datetime import timedelta
        from django.utils import timezone
        from .models import UserReminder

        yesterday = timezone.localdate() - timedelta(days=1)
        expired = UserReminder.objects.create(
            user=self.alice,
            title='Expired Mood Check-in',
            reminder_type='mood',
            reminder_date=yesterday,
            is_active=True,
        )
        custom = UserReminder.objects.create(
            user=self.alice,
            title='Custom Reminder',
            reminder_type='custom',
            reminder_date=yesterday,
            is_active=True,
        )
        recurring = UserReminder.objects.create(
            user=self.alice,
            title='Daily Exercise',
            reminder_type='exercise',
            reminder_date=yesterday,
            is_recurring=True,
            is_active=True,
        )
        other_user_reminder = UserReminder.objects.create(
            user=self.bob,
            title='Bob Reminder',
            reminder_type='mood',
            reminder_date=yesterday,
            is_active=True,
        )

        self.client.force_login(self.alice)
        response = self.client.get(reverse('notifications:notifications'))
        self.assertEqual(response.status_code, 200)
        visible_ids = {reminder.id for reminder in response.context['reminders']}
        self.assertNotIn(expired.id, visible_ids)
        self.assertIn(custom.id, visible_ids)
        self.assertIn(recurring.id, visible_ids)
        self.assertNotIn(other_user_reminder.id, visible_ids)
        self.assertTrue(UserReminder.objects.filter(id=expired.id, is_active=True).exists())

    def test_group_session_reminder_notifies_all_registered_members_once(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.community.models import GroupCounsellingRegistration, GroupCounsellingSession
        from apps.therapists.models import Therapist

        facilitator_user = User.objects.create_user(
            username='reminder_facilitator',
            email='reminder-facilitator@example.test',
            password='safe-password-123',
            role='therapist',
        )
        facilitator = Therapist.objects.create(
            user=facilitator_user,
            name='Verified Facilitator',
            is_active=True,
            is_verified=True,
        )
        session = GroupCounsellingSession.objects.create(
            title='Stress Support',
            description='A facilitated group.',
            category='stress_management',
            facilitator=facilitator,
            starts_at=timezone.now() + timedelta(hours=12),
            capacity=8,
            session_format='physical',
            venue='Room 1',
        )
        GroupCounsellingRegistration.objects.create(session=session, participant=self.alice)
        GroupCounsellingRegistration.objects.create(session=session, participant=self.bob)

        self.client.force_login(self.alice)
        first_pulse = self.client.get(reverse('notifications:live_pulse'))
        self.assertEqual(first_pulse.status_code, 200)
        self.assertEqual(
            Notification.objects.filter(title__icontains='Group session reminder').count(),
            2,
        )

        second_pulse = self.client.get(reverse('notifications:live_pulse'))
        self.assertEqual(second_pulse.status_code, 200)
        self.assertEqual(
            Notification.objects.filter(title__icontains='Group session reminder').count(),
            2,
        )
        session.refresh_from_db()
        self.assertIsNotNone(session.reminder_sent_at)

    def test_group_start_reminder_targets_unvisited_participant_once_with_room_link(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.community.models import GroupCounsellingRegistration, GroupCounsellingSession
        from apps.therapists.models import Therapist

        facilitator_user = User.objects.create_user(
            username='start_reminder_facilitator',
            email='start-reminder-facilitator@example.test',
            password='safe-password-123',
            role='therapist',
        )
        facilitator = Therapist.objects.create(
            user=facilitator_user,
            name='Start Reminder Facilitator',
            is_active=True,
            is_verified=True,
        )
        session = GroupCounsellingSession.objects.create(
            title='Starting Now',
            description='A facilitated group.',
            category='stress_management',
            facilitator=facilitator,
            starts_at=timezone.now() - timedelta(minutes=2),
            capacity=8,
            session_format='virtual',
        )
        registration = GroupCounsellingRegistration.objects.create(
            session=session,
            participant=self.alice,
        )
        already_opened = GroupCounsellingSession.objects.create(
            title='Already Opened',
            description='A facilitated group.',
            category='stress_management',
            facilitator=facilitator,
            starts_at=timezone.now() - timedelta(minutes=2),
            capacity=8,
            session_format='virtual',
        )
        GroupCounsellingRegistration.objects.create(
            session=already_opened,
            participant=self.alice,
            room_joined_at=timezone.now() - timedelta(minutes=10),
        )

        self.client.force_login(self.alice)
        first_pulse = self.client.get(reverse('notifications:live_pulse'))
        self.assertEqual(first_pulse.status_code, 200)
        due = first_pulse.json()['due_reminders']
        self.assertEqual(len(due), 1)
        self.assertEqual(
            due[0]['link'],
            reverse('community:group_counselling_room', args=[session.id]),
        )
        self.assertTrue(
            Notification.objects.filter(
                user=self.alice,
                title__icontains='Your group session is starting',
                link=due[0]['link'],
            ).exists()
        )

        self.assertEqual(self.client.get(reverse('notifications:live_pulse')).json()['due_reminders'], [])
        registration.refresh_from_db()
        self.assertIsNotNone(registration.start_reminder_sent_at)

