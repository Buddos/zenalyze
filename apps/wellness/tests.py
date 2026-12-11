from decimal import Decimal
from datetime import datetime, timedelta

from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import (
    DailyMotivation,
    Exercise,
    FinancialEntry,
    MoodEntry,
    RelationshipEntry,
    UserExerciseSession,
    WellnessGoal,
)
from apps.accounts.models import UserActivityLog
from apps.community.models import MediaAsset
from apps.quotes.models import Quote
from apps.core.management.commands.seed_zenalyze import Command as SeedZenalyzeCommand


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


class FinancialPlannerTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='planner-user',
            email='planner@example.test',
            password='safe-test-pass-123',
        )
        self.client.force_login(self.user)

    def test_currency_filter_does_not_create_a_transaction(self):
        FinancialEntry.objects.create(
            user=self.user,
            amount=Decimal('2400.00'),
            category='Income',
            currency='KES',
        )

        response = self.client.get(reverse('wellness:financial'), {'currency': 'USD'})

        self.assertEqual(FinancialEntry.objects.count(), 1)
        self.assertEqual(response.context['display_currency'], 'USD')
        self.assertEqual(response.context['total_income'], Decimal('0'))

    def test_valid_entry_is_saved_and_redirect_keeps_currency(self):
        response = self.client.post(reverse('wellness:financial'), {
            'action': 'create_entry',
            'amount': '85.50',
            'category': 'Food',
            'currency': 'USD',
            'description': 'Weekly groceries',
        })

        entry = FinancialEntry.objects.get()
        self.assertEqual(entry.amount, Decimal('85.50'))
        self.assertEqual(entry.currency, 'USD')
        self.assertRedirects(response, f"{reverse('wellness:financial')}?currency=USD")

    def test_invalid_amount_is_not_saved(self):
        self.client.post(reverse('wellness:financial'), {
            'action': 'create_entry',
            'amount': '-4',
            'category': 'Food',
            'currency': 'KES',
        })

        self.assertFalse(FinancialEntry.objects.exists())

    def test_non_finite_and_over_precision_amounts_are_rejected(self):
        for amount in ('NaN', 'Infinity', '12.345'):
            with self.subTest(amount=amount):
                self.client.post(reverse('wellness:financial'), {
                    'action': 'create_entry',
                    'amount': amount,
                    'category': 'Food',
                    'currency': 'KES',
                })

        self.assertFalse(FinancialEntry.objects.exists())

    def test_planner_renders_currency_insights_and_empty_state(self):
        response = self.client.get(reverse('wellness:financial'))

        self.assertContains(response, 'Your financial picture')
        self.assertContains(response, 'Where it goes')
        self.assertContains(response, 'Your KES ledger is ready')

    def test_totals_are_scoped_to_selected_currency(self):
        FinancialEntry.objects.create(
            user=self.user,
            amount=Decimal('1000.00'),
            category='Income',
            currency='KES',
        )
        FinancialEntry.objects.create(
            user=self.user,
            amount=Decimal('10.00'),
            category='Food',
            currency='USD',
        )

        response = self.client.get(reverse('wellness:financial'), {'currency': 'USD'})

        self.assertEqual(response.context['total_income'], Decimal('0'))
        self.assertEqual(response.context['total_expense'], Decimal('10.00'))
        self.assertEqual(response.context['net_balance'], Decimal('-10.00'))

    def test_savings_are_separate_from_expenses_in_planner_totals(self):
        FinancialEntry.objects.create(
            user=self.user,
            amount=Decimal('100.00'),
            category='Income',
            currency='KES',
        )
        FinancialEntry.objects.create(
            user=self.user,
            amount=Decimal('30.00'),
            category='Food',
            currency='KES',
        )
        FinancialEntry.objects.create(
            user=self.user,
            amount=Decimal('20.00'),
            category='Savings',
            currency='KES',
        )

        response = self.client.get(reverse('wellness:financial'))

        self.assertEqual(response.context['total_expense'], Decimal('30.00'))
        self.assertEqual(response.context['total_savings'], Decimal('20.00'))
        self.assertEqual(response.context['net_balance'], Decimal('50.00'))

    def test_financial_insights_page_uses_api_data_and_period_filters(self):
        today = timezone.localdate()
        previous_month = today.replace(day=1) - timedelta(days=1)
        FinancialEntry.objects.create(
            user=self.user,
            amount=Decimal('1000.00'),
            category='Income',
            currency='KES',
        )
        FinancialEntry.objects.create(
            user=self.user,
            amount=Decimal('350.00'),
            category='Housing',
            currency='KES',
        )
        FinancialEntry.objects.create(
            user=self.user,
            amount=Decimal('150.00'),
            category='Savings',
            currency='KES',
        )
        old_expense = FinancialEntry.objects.create(
            user=self.user,
            amount=Decimal('200.00'),
            category='Food',
            currency='KES',
        )
        old_expense.created_at = timezone.make_aware(
            datetime(previous_month.year, previous_month.month, 15, 12, 0)
        )
        old_expense.save(update_fields=['created_at'])

        selected_period = previous_month.strftime('%Y-%m')
        response = self.client.get(
            reverse('wellness:financial_insights'),
            {'currency': 'USD', 'period': selected_period},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['display_currency'], 'USD')
        self.assertEqual(response.context['selected_period']['value'], selected_period)
        self.assertContains(response, 'Budget &amp; Insights')
        self.assertContains(response, '/api/financial-ai/overview/')
        self.assertContains(response, 'financial-insights.js')
        self.assertContains(response, 'Loading your financial overview')
        self.assertNotContains(response, '1000.00')
        self.assertNotContains(response, 'private memo')
        self.assertContains(response, 'Recorded cash-flow trends')
        self.assertContains(response, 'Three-month financial forecast')
        self.assertContains(response, 'Unusual expense patterns')

    def test_sidebar_links_to_budget_insights_and_financial_planner(self):
        response = self.client.get(reverse('wellness:financial_insights'))
        insights_url = reverse('wellness:financial_insights')

        self.assertContains(response, f'href="{insights_url}" class="nav-link active"')
        self.assertContains(response, 'Budget &amp; Insights')
        self.assertContains(response, reverse('wellness:financial'))

    def test_financial_insights_page_does_not_render_financial_calculations_before_api_response(self):
        FinancialEntry.objects.create(
            user=self.user,
            amount=Decimal('3000.00'),
            category='Income',
            currency='KES',
        )
        FinancialEntry.objects.create(
            user=self.user,
            amount=Decimal('600.00'),
            category='Food',
            currency='KES',
        )
        FinancialEntry.objects.create(
            user=self.user,
            amount=Decimal('200.00'),
            category='Savings',
            currency='KES',
        )

        response = self.client.get(reverse('wellness:financial_insights'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Loading your financial overview')
        self.assertContains(response, 'data-overview-url="/api/financial-ai/overview/"')
        self.assertNotContains(response, 'KSh 3,000.00')
        self.assertNotContains(response, 'Estimated month-end balance:')

    def test_empty_financial_insights_page_shows_loading_and_api_empty_states(self):
        response = self.client.get(reverse('wellness:financial_insights'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Loading your financial overview')
        self.assertContains(response, 'id="spendingEmpty"')
        self.assertNotContains(response, 'KSh 0.00')

    def test_delete_button_removes_owned_transaction_and_keeps_currency(self):
        entry = FinancialEntry.objects.create(
            user=self.user,
            amount=Decimal('12.00'),
            category='Food',
            currency='USD',
        )
        page = self.client.get(reverse('wellness:financial'), {'currency': 'USD'})
        self.assertContains(page, reverse('wellness:financial_delete', args=[entry.id]))

        response = self.client.post(reverse('wellness:financial_delete', args=[entry.id]), {'currency': 'USD'})

        self.assertRedirects(response, f"{reverse('wellness:financial')}?currency=USD")
        self.assertFalse(FinancialEntry.objects.filter(id=entry.id).exists())

    def test_stale_or_other_users_transaction_id_does_not_show_404(self):
        other_user = User.objects.create_user(
            username='another-planner-user',
            email='another-planner@example.test',
            password='safe-test-pass-123',
        )
        other_entry = FinancialEntry.objects.create(
            user=other_user,
            amount=Decimal('12.00'),
            category='Food',
            currency='KES',
        )

        response = self.client.post(reverse('wellness:financial_delete', args=[other_entry.id]), {'currency': 'KES'})

        self.assertRedirects(response, f"{reverse('wellness:financial')}?currency=KES")
        self.assertTrue(any(
            'That transaction was not found in your account.' in str(message)
            for message in response.wsgi_request._messages
        ))
        self.assertTrue(FinancialEntry.objects.filter(id=other_entry.id).exists())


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
        self.assertTrue(UserActivityLog.objects.filter(user=self.user, action='mood_log').exists())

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

    def test_user_cannot_edit_another_users_mood_entry(self):
        other = User.objects.create_user(
            username='other-mood-user',
            email='other-mood@example.test',
            password='safe-test-pass-123',
        )
        other_entry = MoodEntry.objects.create(user=other, mood_score=5, primary_emotion='Okay')

        response = self.client.post(reverse('wellness:edit_mood', args=[other_entry.id]), {'mood_score': '9'})
        self.assertEqual(response.status_code, 404)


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

        # Toggle complete -> reopens
        toggle_res = self.client.post(
            reverse('wellness:toggle_goal_complete', args=[goal.id]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(toggle_res.status_code, 200)
        goal.refresh_from_db()
        self.assertFalse(goal.is_completed)

        # Delete goal
        del_res = self.client.post(reverse('wellness:delete_goal', args=[goal.id]))
        self.assertRedirects(del_res, reverse('wellness:goals'))
        self.assertFalse(WellnessGoal.objects.filter(id=goal.id).exists())


class WellbeingInsightsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='insights-user',
            email='insights@example.test',
            password='safe-test-pass-123',
        )
        self.client.force_login(self.user)

    def test_selected_period_uses_only_current_users_moods_practices_and_relationships(self):
        now = timezone.now()
        breathing = Exercise.objects.create(
            title='Breathing practice',
            category='breathing',
            status='published',
        )
        MoodEntry.objects.create(
            user=self.user,
            mood_score=8,
            primary_emotion='Calm',
            stress_level=2,
            energy_level=8,
            journal_entry='Private mood note',
        )
        MoodEntry.objects.create(
            user=self.user,
            mood_score=6,
            primary_emotion='Happy',
            stress_level=4,
            energy_level=6,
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
            exercise=breathing,
            duration_minutes=12,
            completed=True,
        )
        UserExerciseSession.objects.create(
            user=self.user,
            exercise=breathing,
            duration_minutes=45,
            completed=False,
        )
        old_exercise = UserExerciseSession.objects.create(
            user=self.user,
            exercise=breathing,
            duration_minutes=30,
            completed=True,
        )
        UserExerciseSession.objects.filter(pk=old_exercise.pk).update(
            created_at=now - timedelta(days=10),
        )
        RelationshipEntry.objects.create(
            user=self.user,
            person_name='Supportive friend',
            relationship_type='friend',
            emotional_energy='draining',
        )
        old_relationship = RelationshipEntry.objects.create(
            user=self.user,
            person_name='Old relationship log',
            relationship_type='family',
            emotional_energy='energizing',
        )
        RelationshipEntry.objects.filter(pk=old_relationship.pk).update(
            created_at=now - timedelta(days=10),
        )

        response = self.client.get(reverse('wellness:analytics'), {'period': '7days'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['active_nav'], 'analytics')
        self.assertEqual(response.context['period'], '7days')
        self.assertEqual(response.context['mood_stats'], {
            'avg_mood': 7.0,
            'avg_stress': 3.0,
            'avg_energy': 7.0,
            'avg_sleep': 3.0,
            'total_entries': 2,
            'logged_days': 1,
        })
        self.assertEqual(response.context['top_emotions'], [('Calm', 1), ('Happy', 1)])
        self.assertEqual(len(response.context['trend_data']), 7)
        self.assertEqual(
            response.context['mood_by_day'][timezone.localtime(now).weekday()]['avg_mood'],
            7.0,
        )
        self.assertEqual(response.context['exercise_stats']['total_sessions'], 1)
        self.assertEqual(response.context['exercise_stats']['total_minutes'], 12)
        self.assertEqual(response.context['exercise_by_category'][0]['exercise__category'], 'breathing')
        self.assertEqual(response.context['relationship_stats'], {
            'energizing': 0,
            'neutral': 0,
            'draining': 1,
        })
        self.assertContains(response, 'Guided Practice Minutes')
        self.assertContains(response, 'Mood Check-in Days')
        self.assertContains(response, 'Commonly Logged Emotions')
        self.assertContains(response, 'wellbeingChartData')
        self.assertNotContains(response, 'Private mood note')

    def test_invalid_period_uses_default_range_and_empty_metrics_are_not_fabricated(self):
        response = self.client.get(reverse('wellness:analytics'), {'period': 'all-time'})

        self.assertEqual(response.context['period'], '30days')
        self.assertEqual(response.context['period_days'], 30)
        self.assertIsNone(response.context['mood_stats']['avg_mood'])
        self.assertTrue(all(
            item['avg_mood'] is None
            for item in response.context['mood_by_day']
        ))
        self.assertContains(response, 'Log a mood check-in to see your trend')


