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

