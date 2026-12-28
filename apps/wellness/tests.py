from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import (
    DailyMotivation,
    Exercise,
    JournalEntry,
    MoodEntry,
    RelationshipEntry,
    UserExerciseSession,
    WellnessGoal,
    WellnessGoalProgressSnapshot,
    WellnessRecommendationFeedback,
)
from apps.accounts.models import UserActivityLog
from apps.community.models import MediaAsset
from apps.quotes.models import Quote
from apps.core.management.commands.seed_zenalyze import Command as SeedZenalyzeCommand
from apps.administration.models import SystemSetting
from apps.wellness.views import _get_or_create_today_motivation


User = get_user_model()


class PracticeMediaRenderingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='practice-media-user',
            email='practice-media@example.test',
            password='safe-test-pass-123',
        )
        self.client.force_login(self.user)

    def test_video_practice_renders_playback_controls_and_thumbnail(self):
        asset = MediaAsset.objects.create(
            asset_type='video',
            file='uploads/exercises/videos/meditation.mp4',
            thumbnail='uploads/exercises/thumbnails/meditation.jpg',
            processing_status='ready',
        )
        Exercise.objects.create(
            title='Guided meditation video',
            category='meditation',
            media_asset=asset,
            status='published',
        )

        response = self.client.get(reverse('wellness:exercises'))

        self.assertContains(response, 'controls preload="metadata" playsinline')
        self.assertContains(response, '/media/uploads/exercises/videos/meditation.mp4')
        self.assertContains(response, '/media/uploads/exercises/thumbnails/meditation.jpg')

    def test_seeded_breathing_media_is_available_from_staticfiles(self):
        Exercise.objects.create(
            title='Static guided breathing',
            category='breathing',
            video_type='file',
            video_url='/static/uploads/exercises/videos/exercise_6a09f6bd75a97.mp4',
            thumbnail_image='/static/uploads/exercises/thumbnails/thumb_6a0a01df4eefb.jpeg',
            status='published',
        )

        response = self.client.get(reverse('wellness:exercises'))

        self.assertTrue(finders.find('uploads/exercises/videos/exercise_6a09f6bd75a97.mp4'))
        self.assertContains(response, '/static/uploads/exercises/videos/exercise_6a09f6bd75a97.mp4')
        self.assertContains(response, '/static/uploads/exercises/thumbnails/thumb_6a0a01df4eefb.jpeg')

    def test_practice_without_a_thumbnail_uses_local_category_artwork(self):
        Exercise.objects.create(
            title='Quiet meditation',
            category='meditation',
            is_guided=True,
            status='published',
        )

        response = self.client.get(reverse('wellness:exercises'))

        self.assertContains(response, '/static/images/practices/meditation.svg')
        self.assertContains(response, 'data-fallback="/static/images/practices/meditation.svg"')

    def test_seed_cleanup_detaches_breathing_media_from_meditation(self):
        asset = MediaAsset.objects.create(
            asset_type='video',
            file='uploads/exercises/videos/breathing.mp4',
            thumbnail='uploads/exercises/thumbnails/breathing.webp',
            processing_status='ready',
        )
        exercise = Exercise.objects.create(
            title='Mindfulness Body Scan Meditation',
            category='meditation',
            video_file='uploads/exercises/videos/breathing.mp4',
            thumbnail_file='uploads/exercises/thumbnails/breathing.webp',
            media_asset=asset,
        )

        SeedZenalyzeCommand().detach_legacy_breathing_media(
            exercise.title,
            'uploads/exercises/videos/breathing.mp4',
            'uploads/exercises/thumbnails/breathing.webp',
        )

        exercise.refresh_from_db()
        self.assertFalse(exercise.video_file)
        self.assertFalse(exercise.thumbnail_file)
        self.assertIsNone(exercise.media_asset_id)


class MoodStreakAndEditingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='streak-user',
            email='streak@example.test',
            password='safe-test-pass-123',
        )
        self.client.force_login(self.user)

    def test_daily_streak_counts_consecutive_days_and_saves_to_activity_and_mood_pages(self):
        now = timezone.now()
        yesterday = MoodEntry.objects.create(user=self.user, mood_score=6, primary_emotion='Calm')
        MoodEntry.objects.filter(pk=yesterday.pk).update(created_at=now - timedelta(days=1))

        # Log two moods today -> streak should be 2 consecutive days (not 3!)
        self.client.post(reverse('wellness:mood_log'), {
            'mood_score': '8',
            'primary_emotion': 'Happy',
            'stress_level': '3',
            'energy_level': '8',
            'sleep_quality': '4',
            'journal_entry': 'Morning check-in',
        })
        self.client.post(reverse('wellness:mood_log'), {
            'mood_score': '9',
            'primary_emotion': 'Grateful',
            'stress_level': '2',
            'energy_level': '9',
            'sleep_quality': '5',
            'journal_entry': 'Evening check-in',
        })

        self.user.refresh_from_db()
        self.assertEqual(self.user.streak_days, 2)
        mood_activity_details = list(
            UserActivityLog.objects.filter(
                user=self.user,
                action='mood_log',
            ).values_list('details', flat=True)
        )
        self.assertEqual(mood_activity_details, ['Mood check-in recorded.'] * 2)

        mood_page = self.client.get(reverse('wellness:mood_log'))
        self.assertContains(mood_page, '2 Day Mood Streak')
        self.assertContains(mood_page, 'Evening check-in')

        history_page = self.client.get(reverse('wellness:history'))
        self.assertContains(history_page, '2 Day Mood Streak')
        self.assertContains(history_page, 'Mood Check-in: 9/10')

        dashboard_page = self.client.get(reverse('wellness:dashboard'))
        self.assertEqual(dashboard_page.context['streak'], 2)
        self.assertTrue(len(dashboard_page.context['recent_activities']) >= 2)

    def test_user_can_edit_saved_mood_entry(self):
        entry = MoodEntry.objects.create(
            user=self.user,
            mood_score=4,
            primary_emotion='Anxious',
            stress_level=8,
            energy_level=3,
            journal_entry='Original note',
        )

        response = self.client.post(reverse('wellness:edit_mood', args=[entry.id]), {
            'mood_score': '8',
            'primary_emotion': 'Calm',
            'secondary_emotion': 'Relieved',
            'stress_level': '3',
            'energy_level': '7',
            'sleep_quality': '4',
            'triggers_factors': 'Sleep, Exercise',
            'gratitude': 'Good walk',
            'journal_entry': 'Updated note after reflection',
            'next': reverse('wellness:mood_log'),
        })

        self.assertRedirects(response, reverse('wellness:mood_log'))
        entry.refresh_from_db()
        self.assertEqual(entry.mood_score, 8)
        self.assertEqual(entry.primary_emotion, 'Calm')
        self.assertEqual(entry.secondary_emotion, 'Relieved')
        self.assertEqual(entry.stress_level, 3)
        self.assertEqual(entry.energy_level, 7)
        self.assertEqual(entry.journal_entry, 'Updated note after reflection')
        activity = UserActivityLog.objects.get(user=self.user, action='mood_edit')
        self.assertEqual(activity.details, 'Mood check-in updated.')

    def test_user_cannot_edit_another_users_mood_entry(self):
        other = User.objects.create_user(
            username='other-mood-user',
            email='other-mood@example.test',
            password='safe-test-pass-123',
        )
        other_entry = MoodEntry.objects.create(user=other, mood_score=5, primary_emotion='Okay')

        response = self.client.post(reverse('wellness:edit_mood', args=[other_entry.id]), {'mood_score': '9'})
        self.assertEqual(response.status_code, 404)

    def test_saved_mood_checkins_can_be_read_and_deleted_without_edit_controls(self):
        entry = MoodEntry.objects.create(
            user=self.user,
            mood_score=7,
            primary_emotion='Hopeful',
            journal_entry='A note for reading',
        )
        delete_url = reverse('wellness:delete_mood', args=[entry.pk])

        mood_page = self.client.get(reverse('wellness:mood_log'))
        self.assertContains(mood_page, 'data-bs-target="#savedMoodReadModal"')
        self.assertContains(mood_page, f'id="mood-note-{entry.pk}">A note for reading</template>')
        self.assertContains(mood_page, delete_url)
        self.assertNotContains(mood_page, 'openEditMoodModal')
        self.assertNotContains(mood_page, 'editMoodModal')

        history_page = self.client.get(reverse('wellness:history'))
        self.assertContains(history_page, 'data-bs-target="#savedMoodReadModal"')
        self.assertContains(history_page, f'id="mood-note-{entry.pk}">A note for reading</template>')
        self.assertContains(history_page, delete_url)
        self.assertNotContains(history_page, 'openEditActivityMoodModal')
        self.assertNotContains(history_page, 'editActivityMoodModal')

    def test_user_can_delete_only_their_own_mood_entry(self):
        entry = MoodEntry.objects.create(user=self.user, mood_score=4)
        other = User.objects.create_user(
            username='mood-delete-other',
            email='mood-delete-other@example.test',
            password='safe-test-pass-123',
        )
        other_entry = MoodEntry.objects.create(user=other, mood_score=6)

        forbidden_response = self.client.post(
            reverse('wellness:delete_mood', args=[other_entry.pk]),
        )
        self.assertEqual(forbidden_response.status_code, 404)
        self.assertTrue(MoodEntry.objects.filter(pk=other_entry.pk).exists())

        response = self.client.post(
            reverse('wellness:delete_mood', args=[entry.pk]),
            {'next': reverse('wellness:mood_log')},
        )
        self.assertRedirects(response, reverse('wellness:mood_log'))
        self.assertFalse(MoodEntry.objects.filter(pk=entry.pk).exists())


class JournalPrivacyControlTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='journal-privacy-user',
            email='journal-privacy@example.test',
            password='safe-test-pass-123',
        )
        self.client.force_login(self.user)

    def test_user_can_correct_private_journal_entry(self):
        entry = JournalEntry.objects.create(
            user=self.user,
            title='Original title',
            content='Original private reflection',
        )

        response = self.client.get(reverse('wellness:edit_journal', args=[entry.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'does not change any sharing settings.')

        response = self.client.post(
            reverse('wellness:edit_journal', args=[entry.pk]),
            {
                'title': 'Updated title',
                'entry_type': 'reflection',
                'mood': 'Calm',
                'tags': 'rest, walking',
                'content': 'Corrected private reflection',
            },
        )

        self.assertRedirects(response, reverse('wellness:journal'))
        entry.refresh_from_db()
        self.assertEqual(entry.title, 'Updated title')
        self.assertEqual(entry.content, 'Corrected private reflection')
        self.assertEqual(entry.mood, 'Calm')
        self.assertEqual(entry.tags, 'rest, walking')
        self.assertTrue(entry.is_private)

    def test_user_cannot_edit_another_users_journal_entry(self):
        other = User.objects.create_user(
            username='journal-privacy-other',
            email='journal-privacy-other@example.test',
            password='safe-test-pass-123',
        )
        entry = JournalEntry.objects.create(
            user=other,
            title='Other private title',
            content='Other private reflection',
        )

        response = self.client.get(reverse('wellness:edit_journal', args=[entry.pk]))

        self.assertEqual(response.status_code, 404)
        entry.refresh_from_db()
        self.assertEqual(entry.title, 'Other private title')

    def test_saved_journal_entry_can_be_opened_in_a_readable_modal(self):
        entry = JournalEntry.objects.create(
            user=self.user,
            title='A quiet reflection',
            content='A thoughtful opening.\nA second paragraph with <reflection>.',
        )

        response = self.client.get(reverse('wellness:journal'))

        self.assertContains(response, 'data-bs-target="#journalReadModal"')
        self.assertContains(response, f'id="journal-content-{entry.pk}"')
        self.assertContains(response, 'A thoughtful opening.\nA second paragraph with &lt;reflection&gt;.')
        self.assertContains(response, 'journalReadContent')

    def test_user_can_delete_only_their_own_journal_entry(self):
        entry = JournalEntry.objects.create(
            user=self.user,
            title='Private title',
            content='Private reflection',
        )
        other = User.objects.create_user(
            username='journal-delete-other',
            email='journal-delete-other@example.test',
            password='safe-test-pass-123',
        )
        other_entry = JournalEntry.objects.create(
            user=other,
            title='Other private title',
            content='Other private reflection',
        )

        forbidden_response = self.client.post(
            reverse('wellness:journal_delete', args=[other_entry.pk]),
        )
        self.assertEqual(forbidden_response.status_code, 404)
        self.assertTrue(JournalEntry.objects.filter(pk=other_entry.pk).exists())

        response = self.client.post(
            reverse('wellness:journal_delete', args=[entry.pk]),
        )
        self.assertRedirects(response, reverse('wellness:journal'))
        self.assertFalse(JournalEntry.objects.filter(pk=entry.pk).exists())


class RelationshipEditingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='rel-user',
            email='rel@example.test',
            password='safe-test-pass-123',
        )
        self.client.force_login(self.user)

    def test_user_can_edit_saved_relationship_details(self):
        rel = RelationshipEntry.objects.create(
            user=self.user,
            person_name='Alex',
            relationship_type='friend',
            interaction_quality=5,
            emotional_energy='neutral',
            notes='Initial coffee chat',
        )

        page = self.client.get(reverse('wellness:relationships'))
        self.assertContains(page, 'openEditRelModal(this)')

        response = self.client.post(reverse('wellness:edit_relationship', args=[rel.id]), {
            'person_name': 'Alex M.',
            'relationship_type': 'partner',
            'interaction_quality': '9',
            'emotional_energy': 'energizing',
            'notes': 'Deep supportive talk',
        })

        self.assertRedirects(response, reverse('wellness:relationships'))
        rel.refresh_from_db()
        self.assertEqual(rel.person_name, 'Alex M.')
        self.assertEqual(rel.relationship_type, 'partner')
        self.assertEqual(rel.interaction_quality, 9)
        self.assertEqual(rel.emotional_energy, 'energizing')
        self.assertEqual(rel.notes, 'Deep supportive talk')


class MotivationsAndDashboardGreetingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='sarah_j',
            email='sarah@example.test',
            password='safe-test-pass-123',
            full_name='Sarah Jenkins',
        )
        self.client.force_login(self.user)
        self.pool_mot = DailyMotivation.objects.create(
            user=None,
            text='Every small breath brings calm.',
            motivation_type='affirmation',
        )
        self.quote = Quote.objects.create(
            quote_text='Peace begins with a smile.',
            author='Mother Teresa',
            category='Mindfulness',
            is_active=True,
            is_featured=True,
        )

    def test_motivations_combines_quotes_and_removes_365_days(self):
        response = self.client.get(reverse('wellness:motivations'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Every small breath brings calm.')
        self.assertContains(response, 'Peace begins with a smile.')
        self.assertContains(response, 'Inspirational Quotes Library')
        self.assertNotContains(response, '365')
        self.assertNotContains(response, 'Daily Quotes')

        legacy_redirect = self.client.get(reverse('quotes:index'), {'category': 'Mindfulness'})
        self.assertRedirects(
            legacy_redirect,
            f"{reverse('wellness:motivations')}?category=Mindfulness",
        )

    def test_dashboard_displays_daily_motivation_first_name_and_clock_sync(self):
        response = self.client.get(reverse('wellness:dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Today's Motivation")
        self.assertContains(response, 'Every small breath brings calm.')
        self.assertEqual(response.context['greeting_name'], 'Sarah')
        self.assertContains(response, ', Sarah!')
        self.assertNotContains(response, ', Sarah Jenkins!')
        self.assertContains(response, 'syncSystemClockGreeting')

    def test_default_motivation_setting_uses_selected_category_fallback(self):
        SystemSetting.objects.create(
            setting_key='default_motivation',
            setting_value='mindfulness',
        )
        cache.delete('pool_motivation_ids_v2_mindfulness')

        motivation = _get_or_create_today_motivation(self.user)

        self.assertEqual(motivation.motivation_type, 'mindfulness')
        self.assertEqual(
            motivation.text,
            'Pause and notice one thing you can see, hear, and feel in this moment.',
        )


class GoalsViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='goals-user',
            email='goals@example.test',
            password='safe-test-pass-123',
        )
        self.client.force_login(self.user)

    def test_create_update_complete_and_delete_goal(self):
        # Sidebar link & page render
        page = self.client.get(reverse('wellness:goals'))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Personal Goal Tracker')
        self.assertContains(page, reverse('wellness:goals'))

        # Create goal
        create_res = self.client.post(reverse('wellness:goals'), {
            'title': 'Meditate 5 times this week',
            'category': 'mindfulness',
            'target_value': '5',
            'current_value': '3',
            'unit': 'sessions',
            'description': 'Morning calm sessions',
        })
        self.assertRedirects(create_res, reverse('wellness:goals'))
        goal = WellnessGoal.objects.get(user=self.user)
        self.assertEqual(goal.display_title, 'Meditate 5 times this week')
        self.assertEqual(goal.progress_percent, 60)
        self.assertFalse(goal.is_completed)
        self.assertEqual(
            WellnessGoalProgressSnapshot.objects.filter(goal=goal).count(),
            1,
        )

        # Increment progress twice to reach target -> auto-completes
        self.client.post(reverse('wellness:update_goal_progress', args=[goal.id]), {'delta': '1'})
        prog_res = self.client.post(
            reverse('wellness:update_goal_progress', args=[goal.id]),
            {'delta': '1'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(prog_res.status_code, 200)
        goal.refresh_from_db()
        self.assertEqual(goal.current_value, 5)
        self.assertTrue(goal.is_completed)
        self.assertEqual(goal.progress_percent, 100)
        self.assertEqual(
            WellnessGoalProgressSnapshot.objects.filter(goal=goal).count(),
            3,
        )

        # Toggle complete -> reopens
        toggle_res = self.client.post(
            reverse('wellness:toggle_goal_complete', args=[goal.id]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(toggle_res.status_code, 200)
        goal.refresh_from_db()
        self.assertFalse(goal.is_completed)
        self.assertEqual(
            WellnessGoalProgressSnapshot.objects.filter(goal=goal).count(),
            4,
        )

        # Delete goal
        del_res = self.client.post(reverse('wellness:delete_goal', args=[goal.id]))
        self.assertRedirects(del_res, reverse('wellness:goals'))
        self.assertFalse(WellnessGoal.objects.filter(id=goal.id).exists())
        self.assertFalse(WellnessGoalProgressSnapshot.objects.filter(goal_id=goal.id).exists())


class WellbeingInsightsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='insights-user',
            email='insights@example.test',
            password='safe-test-pass-123',
        )
        self.client.force_login(self.user)

    def test_selected_period_uses_only_current_users_structured_wellness_data(self):
        now = timezone.now()
        exercise = Exercise.objects.create(
            title='Guided breathing',
            category='breathing',
            status='published',
        )
        MoodEntry.objects.create(
            user=self.user,
            mood_score=8,
            primary_emotion='Calm',
            stress_level=2,
            energy_level=8,
            sleep_quality=4,
            journal_entry='Private mood note secret-mood-note',
            triggers_factors='Private trigger text secret-trigger-text',
            gratitude='Private gratitude secret-gratitude',
        )
        MoodEntry.objects.create(
            user=self.user,
            mood_score=6,
            primary_emotion='Happy',
            stress_level=4,
            energy_level=6,
            sleep_quality=2,
        )
        MoodEntry.objects.create(
            user=self.user,
            mood_score=7,
            stress_level=3,
            energy_level=7,
            sleep_quality=3,
        )
        old_mood = MoodEntry.objects.create(user=self.user, mood_score=1)
        MoodEntry.objects.filter(pk=old_mood.pk).update(created_at=now - timedelta(days=10))

        other_user = User.objects.create_user(
            username='another-insights-user',
            email='another-insights@example.test',
            password='safe-test-pass-123',
        )
        MoodEntry.objects.create(user=other_user, mood_score=10)

        UserExerciseSession.objects.create(
            user=self.user,
            exercise=exercise,
            duration_minutes=12,
            completed=True,
        )
        JournalEntry.objects.create(
            user=self.user,
            title='Private journal title',
            content='Private journal body secret-journal-body',
        )
        WellnessGoal.objects.create(
            user=self.user,
            title='Private active goal title',
            current_value=2,
            target_value=4,
        )
        WellnessGoal.objects.create(
            user=self.user,
            title='Private completed goal title',
            current_value=3,
            target_value=3,
            is_completed=True,
        )

        response = self.client.get(reverse('wellness:analytics'), {'period': '7days'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['active_nav'], 'analytics')
        self.assertEqual(response.context['period'], '7days')
        self.assertEqual(response.context['mood_count'], 3)
        self.assertEqual(response.context['mood_average'], 7.0)
        self.assertEqual(response.context['stress_average'], 3.0)
        self.assertEqual(response.context['sleep_average'], 3.0)
        self.assertEqual(response.context['energy_average'], 7.0)
        self.assertEqual(response.context['previous_mood_average'], 1.0)
        self.assertEqual(response.context['mood_change'], 6.0)
        self.assertCountEqual(response.context['top_emotions'], [('Calm', 1), ('Happy', 1)])
        self.assertEqual(len(response.context['mood_trend']), 7)
        self.assertEqual(response.context['goal_summary'], {
            'total': 2,
            'completed': 1,
            'active': 1,
            'average_progress': 75,
        })
        self.assertEqual(response.context['practice_summary']['completed_sessions'], 1)
        self.assertEqual(response.context['practice_summary']['minutes'], 12)
        self.assertEqual(response.context['journal_count'], 1)
        self.assertContains(response, 'Mood &amp; Emotions')
        self.assertContains(response, 'Your average recorded mood was 6.0 points higher')
        self.assertContains(response, 'Sleep quality')
        for private_content in (
            'Private mood note',
            'secret-mood-note',
            'Private trigger text',
            'secret-trigger-text',
            'Private gratitude',
            'secret-gratitude',
            'Private journal title',
            'secret-journal-body',
            'Private active goal title',
            'Private completed goal title',
        ):
            self.assertNotContains(response, private_content)

    def test_high_stress_and_sleep_mood_association_are_descriptive(self):
        for mood, stress, sleep in ((8, 8, 4), (9, 9, 5), (4, 7, 1), (5, 8, 2)):
            MoodEntry.objects.create(
                user=self.user,
                mood_score=mood,
                stress_level=stress,
                sleep_quality=sleep,
            )

        response = self.client.get(reverse('wellness:analytics'), {'period': '30days'})

        observations = response.context['observations']
        self.assertTrue(any(item['title'] == 'Recorded stress is elevated' for item in observations))
        association = next(item for item in observations if item['title'] == 'Sleep and mood records')
        self.assertIn('association, not evidence of cause', association['evidence'])
        self.assertContains(response, 'not a diagnosis')

    def test_calendar_date_selection_shows_only_activity_counts(self):
        selected_date = timezone.localdate()
        MoodEntry.objects.create(
            user=self.user,
            mood_score=3,
            journal_entry='Private mood note for calendar test',
        )
        JournalEntry.objects.create(
            user=self.user,
            title='Private calendar journal title',
            content='Private calendar journal body',
        )

        response = self.client.get(reverse('wellness:analytics'), {
            'period': '30days',
            'calendar_month': selected_date.strftime('%Y-%m'),
            'calendar_date': selected_date.isoformat(),
        })

        self.assertEqual(response.status_code, 200)
        calendar_data = response.context['wellness_calendar']
        self.assertEqual(calendar_data['selected_date'], selected_date)
        self.assertEqual(
            calendar_data['selected_activities'],
            [
                {'label': 'Mood check-ins', 'count': 1},
                {'label': 'Journal entries', 'count': 1},
            ],
        )
        self.assertContains(response, 'Wellness activity calendar')
        self.assertNotContains(response, 'Private mood note for calendar test')
        self.assertNotContains(response, 'Private calendar journal title')
        self.assertNotContains(response, 'Private calendar journal body')

    def test_privacy_controls_explain_processing_and_link_record_management(self):
        response = self.client.get(reverse('wellness:analytics'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Sharing is your choice')
        self.assertContains(response, 'not share records with a counsellor')
        self.assertContains(response, 'external AI service')
        self.assertContains(response, reverse('wellness:history'))
        self.assertContains(response, reverse('wellness:journal'))
        self.assertContains(response, reverse('wellness:goals'))
        self.assertContains(response, reverse('accounts:settings'))

    def test_explicit_safety_concern_routes_to_urgent_support_card(self):
        response = self.client.post(
            reverse('wellness:analytics'),
            {'immediate_safety_concern': '1'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['support_summary']['level'], 'urgent')
        self.assertContains(response, 'Immediate support may help')
        self.assertContains(response, 'Urgent support')

    def test_invalid_period_defaults_and_empty_wellness_metrics_are_not_fabricated(self):
        response = self.client.get(reverse('wellness:analytics'), {'period': 'all-time'})

        self.assertEqual(response.context['period'], '30days')
        self.assertEqual(response.context['period_days'], 30)
        self.assertEqual(response.context['mood_count'], 0)
        self.assertIsNone(response.context['mood_average'])
        self.assertIsNone(response.context['stress_average'])
        self.assertEqual(response.context['observations'], [])
        self.assertTrue(all(item['mood'] is None for item in response.context['mood_trend']))


class WellnessReportTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='report-user',
            email='report@example.test',
            password='safe-test-pass-123',
        )
        self.client.force_login(self.user)

    def test_report_and_download_exclude_free_text_and_other_users_records(self):
        MoodEntry.objects.create(
            user=self.user,
            mood_score=8,
            stress_level=4,
            sleep_quality=4,
            energy_level=7,
            primary_emotion='Calm',
            gratitude='Private gratitude secret-report-gratitude',
            journal_entry='Private journal secret-report-journal',
            triggers_factors='Private trigger secret-report-trigger',
        )
        other_user = User.objects.create_user(
            username='other-report-user',
            email='other-report@example.test',
            password='safe-test-pass-123',
        )
        MoodEntry.objects.create(
            user=other_user,
            mood_score=1,
            stress_level=10,
        )
        exercise = Exercise.objects.create(
            title='Private practice name',
            category='breathing',
        )
        UserExerciseSession.objects.create(
            user=self.user,
            exercise=exercise,
            duration_minutes=12,
            completed=True,
        )
        goal = WellnessGoal.objects.create(
            user=self.user,
            title='Private goal name',
            current_value=2,
            target_value=2,
            is_completed=True,
        )
        WellnessGoalProgressSnapshot.objects.create(
            goal=goal,
            current_value=2,
            target_value=2,
            is_completed=True,
        )

        report_url = reverse('wellness:generate_report')
        response = self.client.get(report_url, {
            'range': '7days',
            'type': 'comprehensive',
        })

        self.assertEqual(response.status_code, 200)
        report = response.context['report']
        self.assertEqual(report['metrics']['check_in_count'], 1)
        self.assertEqual(report['metrics']['average_mood'], 8.0)
        self.assertEqual(report['activities']['completed_practice_count'], 1)
        self.assertEqual(report['activities']['completed_practice_minutes'], 12)
        self.assertEqual(report['activities']['completed_goal_update_count'], 1)
        self.assertContains(response, 'Print / Save as PDF')
        for private_content in (
            'secret-report-gratitude',
            'secret-report-journal',
            'secret-report-trigger',
            'Private practice name',
            'Private goal name',
        ):
            self.assertNotContains(response, private_content)

        download = self.client.get(report_url, {
            'range': '7days',
            'type': 'comprehensive',
            'download': 'true',
        })
        self.assertEqual(download.status_code, 200)
        self.assertIn('text/plain', download['Content-Type'])
        self.assertIn('attachment;', download['Content-Disposition'])
        for private_content in (
            'secret-report-gratitude',
            'secret-report-journal',
            'secret-report-trigger',
            'Private practice name',
            'Private goal name',
        ):
            self.assertNotContains(download, private_content)

    def test_report_focus_limits_observations_and_invalid_options_use_safe_defaults(self):
        MoodEntry.objects.create(
            user=self.user,
            mood_score=3,
            stress_level=8,
            sleep_quality=2,
        )

        mood_report = self.client.get(reverse('wellness:generate_report'), {
            'range': 'invalid',
            'type': 'mood',
        })
        self.assertEqual(mood_report.context['date_range'], '30days')
        self.assertEqual(mood_report.context['report_type'], 'mood')
        self.assertTrue(all(
            insight['source'] in {'mood', 'emotions'}
            for insight in mood_report.context['report']['insights']
        ))

        fallback_report = self.client.get(reverse('wellness:generate_report'), {
            'range': 'all',
            'type': 'unexpected',
        })
        self.assertEqual(fallback_report.context['date_range'], '30days')
        self.assertEqual(fallback_report.context['report_type'], 'comprehensive')


class WellnessRecommendationFeedbackTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            username='recommendation-feedback-user',
            email='recommendation-feedback@example.test',
            password='safe-test-pass-123',
        )
        self.client.force_login(self.user)
        self.exercise = Exercise.objects.create(
            title='Published breathing practice',
            category='breathing',
            status='published',
            is_active=True,
        )
        MoodEntry.objects.bulk_create([
            MoodEntry(
                user=self.user,
                mood_score=6,
                stress_level=8,
                sleep_quality=3,
                energy_level=5,
            )
            for _ in range(3)
        ])

    def test_suggestions_can_be_completed_dismissed_and_restored(self):
        analytics_url = reverse('wellness:analytics')
        response = self.client.get(analytics_url, {'period': '30days'})

        self.assertEqual(len(response.context['recommendations']), 1)
        self.assertEqual(
            response.context['recommendations'][0]['exercise'].pk,
            self.exercise.pk,
        )
        self.assertContains(response, 'Mark completed')

        dismiss_url = reverse(
            'wellness:update_recommendation_feedback',
            args=[self.exercise.pk, 'dismissed'],
        )
        response = self.client.post(dismiss_url, {'period': '30days'})
        self.assertRedirects(response, f'{analytics_url}?period=30days')
        self.assertEqual(
            WellnessRecommendationFeedback.objects.get(
                user=self.user,
                exercise=self.exercise,
            ).status,
            'dismissed',
        )

        response = self.client.get(analytics_url, {'period': '30days'})
        self.assertEqual(response.context['recommendations'], [])
        self.assertEqual(len(response.context['recommendation_history']), 1)
        self.assertContains(response, 'Recommendation history')

        restore_url = reverse(
            'wellness:update_recommendation_feedback',
            args=[self.exercise.pk, 'restore'],
        )
        response = self.client.post(restore_url, {'period': '30days'})
        self.assertRedirects(response, f'{analytics_url}?period=30days')
        self.assertFalse(WellnessRecommendationFeedback.objects.filter(
            user=self.user,
            exercise=self.exercise,
        ).exists())

        completed_url = reverse(
            'wellness:update_recommendation_feedback',
            args=[self.exercise.pk, 'completed'],
        )
        self.client.post(completed_url, {'period': '30days'})
        feedback = WellnessRecommendationFeedback.objects.get(
            user=self.user,
            exercise=self.exercise,
        )
        self.assertEqual(feedback.status, 'completed')

    def test_recommendation_feedback_is_user_scoped_and_requires_post(self):
        other_user = get_user_model().objects.create_user(
            username='other-recommendation-user',
            email='other-recommendation@example.test',
            password='safe-test-pass-123',
        )
        url = reverse(
            'wellness:update_recommendation_feedback',
            args=[self.exercise.pk, 'dismissed'],
        )

        response = self.client.get(url)
        self.assertEqual(response.status_code, 405)
        response = self.client.post(url, {'period': 'unexpected'})
        self.assertRedirects(
            response,
            f"{reverse('wellness:analytics')}?period=30days",
        )
        self.assertFalse(WellnessRecommendationFeedback.objects.filter(
            user=self.user,
            exercise=self.exercise,
        ).exists())
        self.client.force_login(other_user)
        response = self.client.post(url, {'period': '30days'})

        self.assertRedirects(response, f"{reverse('wellness:analytics')}?period=30days")
        self.assertTrue(WellnessRecommendationFeedback.objects.filter(
            user=other_user,
            exercise=self.exercise,
            status='dismissed',
        ).exists())
        self.assertFalse(WellnessRecommendationFeedback.objects.filter(
            user=self.user,
            exercise=self.exercise,
        ).exists())


