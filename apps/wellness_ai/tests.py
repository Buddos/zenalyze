from datetime import date, datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.test import TestCase
from django.utils import timezone

from apps.wellness.models import (
    DailyMotivation,
    Exercise,
    JournalEntry,
    MoodEntry,
    UserExerciseSession,
    WellnessGoal,
    WellnessGoalProgressSnapshot,
    WellnessRecommendationFeedback,
)
from apps.administration.models import CrisisResource
from apps.therapists.models import Therapist
from apps.wellness_ai.engines.mood_analyzer import (
    _build_analysis,
    _percentage_change,
    analyze_mood,
)
from apps.wellness_ai.engines.stress_analyzer import (
    _build_analysis as build_stress_analysis,
    analyze_stress,
)
from apps.wellness_ai.engines.emotion_analyzer import (
    _build_analysis as build_emotion_analysis,
    analyze_emotions,
)
from apps.wellness_ai.engines.lifestyle_analyzer import (
    _build_analysis as build_lifestyle_analysis,
    analyze_lifestyle,
)
from apps.wellness_ai.services.insight_service import generate_personalized_insights
from apps.wellness_ai.services.recommendation_service import (
    get_personalized_recommendations,
)
from apps.wellness_ai.services.goal_progress_service import (
    get_goal_progress_summary,
    record_goal_progress,
)
from apps.wellness_ai.services.wellness_calendar_service import get_wellness_calendar
from apps.wellness_ai.services.support_service import get_professional_support_summary


User = get_user_model()


class MoodAnalyzerTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='mood-analyzer-user',
            email='mood-analyzer@example.test',
            password='safe-test-pass-123',
        )

    def create_entry(self, owner, day, score, emotion=''):
        created_at = timezone.make_aware(datetime.combine(day, time(12)))
        entry = MoodEntry.objects.create(
            user=owner,
            mood_score=score,
            primary_emotion=emotion,
        )
        MoodEntry.objects.filter(pk=entry.pk).update(created_at=created_at)
        return entry

    def test_empty_range_has_no_fabricated_averages_or_trend(self):
        result = analyze_mood(
            self.user,
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 7),
        )

        self.assertEqual(result['record_count'], 0)
        self.assertIsNone(result['average_mood'])
        self.assertIsNone(result['period_comparison']['average_mood'])
        self.assertEqual(result['trend_direction'], 'insufficient_data')
        self.assertEqual(result['data_sufficiency']['level'], 'insufficient')
        self.assertEqual(result['daily_summaries'], [])
        self.assertEqual(result['high_low_periods']['daily'], {
            'highest': None,
            'lowest': None,
        })

    def test_date_filters_period_comparison_trend_and_user_isolation(self):
        other_user = User.objects.create_user(
            username='other-mood-user',
            email='other-mood@example.test',
            password='safe-test-pass-123',
        )
        self.create_entry(self.user, date(2025, 12, 30), 4, 'Calm')
        self.create_entry(self.user, date(2026, 1, 1), 5, 'Calm')
        self.create_entry(self.user, date(2026, 1, 3), 7, 'Anxious')
        self.create_entry(self.user, date(2026, 1, 7), 9, 'Motivated')
        self.create_entry(self.user, date(2025, 12, 24), 1)
        self.create_entry(self.user, date(2026, 1, 8), 10)
        self.create_entry(other_user, date(2026, 1, 2), 10, 'Joyful')

        result = analyze_mood(
            self.user,
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 7),
        )

        self.assertEqual(result['record_count'], 3)
        self.assertEqual(result['average_mood'], 7.0)
        self.assertEqual(result['previous_period_average'], 4.0)
        self.assertEqual(result['period_comparison']['difference'], 3.0)
        self.assertEqual(result['period_comparison']['percentage_change'], 75.0)
        self.assertEqual(result['trend_direction'], 'increasing')
        self.assertTrue(any(
            item['type'] == 'recorded_trend'
            and 'are trending upward' in item['text']
            for item in result['observations']
        ))
        self.assertEqual(len(result['daily_summaries']), 3)
        self.assertEqual(len(result['weekly_summaries']), 2)
        self.assertEqual(len(result['monthly_summaries']), 1)
        self.assertEqual(
            [item['average_mood'] for item in result['weekly_summaries']],
            [6.0, 9.0],
        )
        self.assertEqual(result['monthly_summaries'][0]['average_mood'], 7.0)
        self.assertEqual(
            result['high_low_periods']['daily']['highest']['period_start'],
            '2026-01-07',
        )
        self.assertEqual(
            result['high_low_periods']['daily']['lowest']['period_start'],
            '2026-01-01',
        )
        emotion_changes = {
            item['emotion']: item
            for item in result['emotional_state_changes']
        }
        self.assertEqual(emotion_changes['calm']['change'], 0)
        self.assertEqual(emotion_changes['anxious']['change'], 1)
        self.assertNotIn('joyful', result['emotion_counts'])

    def test_missing_scores_and_blank_emotions_are_ignored_safely(self):
        first_record = timezone.make_aware(datetime(2026, 2, 1, 12))
        second_record = timezone.make_aware(datetime(2026, 2, 2, 12))
        result = _build_analysis(
            [
                {
                    'created_at': first_record,
                    'mood_score': None,
                    'primary_emotion': None,
                    'secondary_emotion': '',
                },
                {
                    'created_at': second_record,
                    'mood_score': 8,
                    'primary_emotion': 'Calm',
                    'secondary_emotion': None,
                },
            ],
            [],
            date(2026, 2, 1),
            date(2026, 2, 2),
            0.1,
        )

        self.assertEqual(result['record_count'], 2)
        self.assertEqual(result['valid_score_count'], 1)
        self.assertEqual(result['average_mood'], 8.0)
        self.assertEqual(result['emotion_counts'], {'calm': 1})
        self.assertEqual(result['trend_direction'], 'insufficient_data')

    def test_anonymous_user_and_invalid_date_ranges_are_rejected(self):
        with self.assertRaises(PermissionError):
            analyze_mood(AnonymousUser())
        with self.assertRaises(ValueError):
            analyze_mood(
                self.user,
                start_date=date(2026, 2, 2),
                end_date=date(2026, 2, 1),
            )
        with self.assertRaises(ValueError):
            analyze_mood(self.user, start_date=datetime(2026, 2, 1))

    def test_percentage_change_handles_zero_previous_average(self):
        self.assertIsNone(_percentage_change(5.0, 0.0))
        self.assertIsNone(_percentage_change(5.0, None))
        self.assertEqual(_percentage_change(6.0, 4.0), 50.0)


class StressAnalyzerTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='stress-analyzer-user',
            email='stress-analyzer@example.test',
            password='safe-test-pass-123',
        )

    def create_entry(
        self,
        owner,
        day,
        stress,
        *,
        mood=5,
        sleep=3,
        energy=5,
        triggers='',
    ):
        created_at = timezone.make_aware(datetime.combine(day, time(12)))
        entry = MoodEntry.objects.create(
            user=owner,
            stress_level=stress,
            mood_score=mood,
            sleep_quality=sleep,
            energy_level=energy,
            triggers_factors=triggers,
        )
        MoodEntry.objects.filter(pk=entry.pk).update(created_at=created_at)
        return entry

    def test_empty_period_returns_no_fabricated_stress_values(self):
        result = analyze_stress(
            self.user,
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 7),
        )

        self.assertEqual(result['record_count'], 0)
        self.assertIsNone(result['average_stress'])
        self.assertEqual(result['trend_direction'], 'insufficient_data')
        self.assertEqual(result['data_sufficiency']['level'], 'insufficient')
        self.assertEqual(result['reported_trigger_categories'], {})
        self.assertTrue(all(
            item['coefficient'] is None
            for item in result['associations'].values()
        ))

    def test_date_range_comparison_and_ownership_are_enforced(self):
        other_user = User.objects.create_user(
            username='other-stress-user',
            email='other-stress@example.test',
            password='safe-test-pass-123',
        )
        self.create_entry(self.user, date(2025, 12, 30), 4)
        self.create_entry(self.user, date(2026, 1, 1), 4)
        self.create_entry(self.user, date(2026, 1, 5), 8)
        self.create_entry(self.user, date(2026, 1, 7), 6)
        self.create_entry(self.user, date(2025, 12, 24), 1)
        self.create_entry(self.user, date(2026, 1, 8), 10)
        self.create_entry(other_user, date(2026, 1, 3), 10)

        result = analyze_stress(
            self.user,
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 7),
        )

        self.assertEqual(result['record_count'], 3)
        self.assertEqual(result['average_stress'], 6.0)
        self.assertEqual(result['previous_period_average'], 4.0)
        self.assertEqual(result['period_comparison']['difference'], 2.0)
        self.assertEqual(result['period_comparison']['percentage_change'], 50.0)
        self.assertTrue(any(
            item['type'] == 'period_comparison'
            for item in result['observations']
        ))
        self.assertEqual(len(result['daily_summaries']), 3)
        self.assertEqual(len(result['weekly_summaries']), 2)
        self.assertEqual(len(result['monthly_summaries']), 1)

    def test_decreasing_stress_trend_uses_clear_directional_wording(self):
        start = date(2026, 1, 1)
        for offset, stress in enumerate((8, 6, 4)):
            self.create_entry(
                self.user,
                start + timedelta(days=offset),
                stress,
            )

        result = analyze_stress(
            self.user,
            start_date=start,
            end_date=start + timedelta(days=2),
        )

        self.assertTrue(any(
            item['type'] == 'recorded_trend'
            and 'are trending downward' in item['text']
            for item in result['observations']
        ))

    def test_trigger_categories_repeated_stress_and_associations_are_descriptive(self):
        records = (
            (8, 4, 2, 3, 'Academic pressure, Work'),
            (9, 3, 1, 2, 'Finances, Sleep, unique secret trigger note'),
            (7, 5, 3, 4, 'Relationships, Family'),
            (8, 4, 2, 3, 'Loneliness'),
            (10, 2, 1, 2, 'Health concerns'),
        )
        for day_offset, (stress, mood, sleep, energy, triggers) in enumerate(records):
            self.create_entry(
                self.user,
                date(2026, 2, 1) + timedelta(days=day_offset),
                stress,
                mood=mood,
                sleep=sleep,
                energy=energy,
                triggers=triggers,
            )

        result = analyze_stress(
            self.user,
            start_date=date(2026, 2, 1),
            end_date=date(2026, 2, 5),
        )

        self.assertEqual(result['average_stress'], 8.4)
        self.assertEqual(result['elevated_entry_count'], 5)
        self.assertTrue(result['repeated_elevated_stress'])
        categories = result['reported_trigger_categories']
        for category in (
            'academic pressure',
            'career concerns',
            'financial concerns',
            'relationship difficulties',
            'family challenges',
            'loneliness',
            'health-related concerns',
            'other user-reported triggers',
        ):
            self.assertIn(category, categories)
        self.assertNotIn('unique secret trigger note', str(result))
        category_observation = next(
            item for item in result['observations']
            if item['type'] == 'reported_trigger_category'
        )
        self.assertEqual(
            category_observation['categories'],
            sorted(categories),
        )
        self.assertEqual(result['associations']['stress_mood']['sample_size'], 5)
        self.assertEqual(result['associations']['stress_mood']['direction'], 'negative')
        self.assertTrue(any(
            item['type'] == 'recorded_association'
            and 'does not show that one caused the other' in item['text']
            for item in result['observations']
        ))

    def test_missing_stress_ratings_are_ignored_and_do_not_create_triggers(self):
        record_time = timezone.make_aware(datetime(2026, 3, 1, 12))
        result = build_stress_analysis(
            [{
                'created_at': record_time,
                'stress_level': None,
                'mood_score': 8,
                'sleep_quality': None,
                'energy_level': 6,
                'triggers_factors': 'Work',
            }],
            [],
            date(2026, 3, 1),
            date(2026, 3, 1),
            7,
            0.1,
            5,
        )

        self.assertEqual(result['record_count'], 1)
        self.assertEqual(result['valid_stress_count'], 0)
        self.assertIsNone(result['average_stress'])
        self.assertEqual(result['reported_trigger_categories'], {})
        self.assertEqual(result['associations']['stress_sleep']['sample_size'], 0)

    def test_anonymous_user_and_invalid_analysis_options_are_rejected(self):
        with self.assertRaises(PermissionError):
            analyze_stress(AnonymousUser())
        with self.assertRaises(ValueError):
            analyze_stress(self.user, elevated_threshold=11)
        with self.assertRaises(ValueError):
            analyze_stress(self.user, minimum_association_samples=2)
        with self.assertRaises(ValueError):
            analyze_stress(
                self.user,
                start_date=date(2026, 4, 2),
                end_date=date(2026, 4, 1),
            )


class EmotionAnalyzerTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='emotion-analyzer-user',
            email='emotion-analyzer@example.test',
            password='safe-test-pass-123',
        )

    def create_entry(self, owner, day, primary, secondary='', triggers=''):
        created_at = timezone.make_aware(datetime.combine(day, time(12)))
        entry = MoodEntry.objects.create(
            user=owner,
            primary_emotion=primary,
            secondary_emotion=secondary,
            triggers_factors=triggers,
            journal_entry='private journal detail',
        )
        MoodEntry.objects.filter(pk=entry.pk).update(created_at=created_at)
        return entry

    def test_patterns_include_valence_changes_calendar_and_safe_cooccurrences(self):
        self.create_entry(
            self.user,
            date(2026, 5, 1),
            'Anxious',
            'Nostalgic',
            'University, private trigger detail',
        )
        self.create_entry(
            self.user,
            date(2026, 5, 2),
            'Anxious',
            'Okay',
            'Academic pressure',
        )
        self.create_entry(
            self.user,
            date(2026, 5, 3),
            'Calm',
            'Grateful',
            'Family',
        )
        self.create_entry(
            self.user,
            date(2026, 4, 28),
            'Happy',
        )

        result = analyze_emotions(
            self.user,
            start_date=date(2026, 5, 1),
            end_date=date(2026, 5, 3),
        )

        self.assertEqual(result['emotion_counts'], {
            'anxious': 2,
            'calm': 1,
            'grateful': 1,
            'nostalgic': 1,
            'okay': 1,
        })
        self.assertEqual(result['valence_counts'], {
            'positive': 2,
            'difficult': 2,
            'neutral': 1,
            'unclassified': 1,
        })
        valence_changes = {
            item['valence']: item
            for item in result['valence_changes']
        }
        self.assertEqual(valence_changes['positive']['change'], 1)
        self.assertEqual(valence_changes['difficult']['change'], 2)
        self.assertEqual(result['daily_summaries'][0]['date'], '2026-05-01')
        self.assertEqual(
            result['daily_summaries'][0]['valence_counts']['unclassified'],
            1,
        )
        academic_pair = next(
            item for item in result['factor_emotion_cooccurrences']
            if item['factor_category'] == 'academic pressure'
            and item['emotion'] == 'anxious'
        )
        self.assertEqual(academic_pair['record_count'], 2)
        self.assertEqual(
            next(
                item for item in result['emotional_state_changes']
                if item['emotion'] == 'happy'
            )['change'],
            -1,
        )
        self.assertNotIn('private trigger detail', str(result))
        self.assertNotIn('private journal detail', str(result))
        self.assertTrue(any(
            item['type'] == 'emotion_factor_cooccurrence'
            and 'does not establish cause' in item['text']
            for item in result['observations']
        ))

    def test_empty_and_missing_emotions_do_not_create_patterns(self):
        self.create_entry(
            self.user,
            date(2026, 6, 1),
            '',
            '',
            'Work',
        )
        result = analyze_emotions(
            self.user,
            start_date=date(2026, 6, 1),
            end_date=date(2026, 6, 1),
        )

        self.assertEqual(result['record_count'], 1)
        self.assertEqual(result['emotion_record_count'], 0)
        self.assertEqual(result['emotion_counts'], {})
        self.assertEqual(result['factor_emotion_cooccurrences'], [])
        self.assertEqual(result['data_sufficiency']['level'], 'insufficient')

    def test_user_scope_authentication_and_date_validation(self):
        other_user = User.objects.create_user(
            username='other-emotion-user',
            email='other-emotion@example.test',
            password='safe-test-pass-123',
        )
        self.create_entry(
            other_user,
            date(2026, 7, 1),
            'Joyful',
        )
        result = analyze_emotions(
            self.user,
            start_date=date(2026, 7, 1),
            end_date=date(2026, 7, 1),
        )

        self.assertEqual(result['emotion_counts'], {})
        with self.assertRaises(PermissionError):
            analyze_emotions(AnonymousUser())
        with self.assertRaises(ValueError):
            analyze_emotions(self.user, start_date=datetime(2026, 7, 1))
        with self.assertRaises(ValueError):
            analyze_emotions(
                self.user,
                start_date=date(2026, 7, 2),
                end_date=date(2026, 7, 1),
            )

    def test_empty_raw_analysis_has_no_fabricated_emotion_metrics(self):
        result = build_emotion_analysis(
            [],
            [],
            date(2026, 8, 1),
            date(2026, 8, 7),
        )

        self.assertEqual(result['emotion_counts'], {})
        self.assertEqual(result['valence_counts']['unclassified'], 0)
        self.assertEqual(result['daily_summaries'], [])
        self.assertEqual(result['observations'], [])


class LifestyleAnalyzerTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='lifestyle-analyzer-user',
            email='lifestyle-analyzer@example.test',
            password='safe-test-pass-123',
        )
        self.exercise = Exercise.objects.create(title='Private activity title')

    def create_entry(self, owner, day, *, mood, stress, sleep, energy):
        created_at = timezone.make_aware(datetime.combine(day, time(12)))
        entry = MoodEntry.objects.create(
            user=owner,
            mood_score=mood,
            stress_level=stress,
            sleep_quality=sleep,
            energy_level=energy,
            journal_entry='private lifestyle journal',
            triggers_factors='private lifestyle trigger',
        )
        MoodEntry.objects.filter(pk=entry.pk).update(created_at=created_at)
        return entry

    def create_activity(self, owner, day, *, completed=True, duration=10):
        started_at = timezone.make_aware(datetime.combine(day, time(14)))
        return UserExerciseSession.objects.create(
            user=owner,
            exercise=self.exercise,
            completed=completed,
            duration_minutes=duration,
            started_at=started_at,
        )

    def test_sleep_energy_trends_associations_and_activity_comparisons(self):
        ratings = (
            (2, 9, 1, 2),
            (3, 8, 2, 4),
            (5, 7, 3, 5),
            (7, 4, 4, 7),
            (8, 3, 5, 9),
            (7, 5, 4, 7),
        )
        start = date(2026, 5, 30)
        for offset, (mood, stress, sleep, energy) in enumerate(ratings):
            day = start + timedelta(days=offset)
            self.create_entry(
                self.user,
                day,
                mood=mood,
                stress=stress,
                sleep=sleep,
                energy=energy,
            )
            if offset < 3:
                self.create_activity(self.user, day)
        self.create_activity(self.user, start, completed=False, duration=30)
        self.create_entry(
            self.user,
            date(2026, 5, 29),
            mood=5,
            stress=5,
            sleep=3,
            energy=5,
        )

        result = analyze_lifestyle(
            self.user,
            start_date=start,
            end_date=start + timedelta(days=5),
        )

        self.assertEqual(result['record_count'], 6)
        self.assertEqual(result['ratings']['sleep_quality']['average'], 3.17)
        self.assertEqual(result['period_comparison']['sleep_quality']['difference'], 0.17)
        self.assertEqual(result['activity']['session_count'], 4)
        self.assertEqual(result['activity']['completed_session_count'], 3)
        self.assertEqual(result['activity']['completed_duration_minutes'], 30)
        self.assertEqual(len(result['daily_summaries']), 6)
        self.assertEqual(len(result['weekly_summaries']), 2)
        self.assertEqual(len(result['monthly_summaries']), 2)
        self.assertEqual(result['associations']['sleep_mood']['direction'], 'positive')
        self.assertEqual(result['associations']['sleep_stress']['direction'], 'negative')
        self.assertTrue(result['activity_day_comparison']['sufficient_days_for_observation'])
        self.assertLess(
            result['activity_day_comparison']['differences_with_activity_minus_without'][
                'mood_score'
            ],
            0,
        )
        self.assertNotIn('private lifestyle journal', str(result))
        self.assertNotIn('private lifestyle trigger', str(result))
        self.assertNotIn('Private activity title', str(result))
        self.assertTrue(any(
            item['type'] == 'activity_day_comparison'
            and 'co-occurrence, not a cause' in item['text']
            for item in result['observations']
        ))

    def test_activity_only_days_and_invalid_ratings_are_handled(self):
        activity_day = date(2026, 9, 1)
        self.create_activity(self.user, activity_day)
        invalid_entry = MoodEntry.objects.create(
            user=self.user,
            mood_score=11,
            stress_level=0,
            sleep_quality=6,
            energy_level=0,
        )
        MoodEntry.objects.filter(pk=invalid_entry.pk).update(
            created_at=timezone.make_aware(datetime.combine(
                activity_day + timedelta(days=1),
                time(12),
            ))
        )

        result = analyze_lifestyle(
            self.user,
            start_date=activity_day,
            end_date=activity_day + timedelta(days=1),
        )

        self.assertEqual(result['ratings']['sleep_quality']['record_count'], 0)
        self.assertEqual(result['trends']['sleep_quality']['direction'], 'insufficient_data')
        self.assertEqual(result['activity']['completed_session_count'], 1)
        self.assertEqual(result['daily_summaries'][0]['record_count'], 0)
        self.assertEqual(result['daily_summaries'][0]['activity']['completed_session_count'], 1)
        self.assertEqual(result['daily_summaries'][1]['record_count'], 1)
        self.assertEqual(result['data_sufficiency']['level'], 'insufficient')

    def test_decreasing_lifestyle_trend_uses_clear_directional_wording(self):
        start = date(2026, 9, 10)
        for offset, rating in enumerate((5, 3, 1)):
            self.create_entry(
                self.user,
                start + timedelta(days=offset),
                mood=5,
                stress=5,
                sleep=rating,
                energy=rating,
            )

        result = analyze_lifestyle(
            self.user,
            start_date=start,
            end_date=start + timedelta(days=2),
        )

        self.assertTrue(any(
            item['type'] == 'recorded_trend'
            and 'are trending downward' in item['text']
            for item in result['observations']
        ))

    def test_user_scope_authentication_and_invalid_options(self):
        other_user = User.objects.create_user(
            username='other-lifestyle-user',
            email='other-lifestyle@example.test',
            password='safe-test-pass-123',
        )
        day = date(2026, 10, 1)
        self.create_entry(
            other_user,
            day,
            mood=8,
            stress=2,
            sleep=5,
            energy=9,
        )
        self.create_activity(other_user, day)

        result = analyze_lifestyle(
            self.user,
            start_date=day,
            end_date=day,
        )
        self.assertEqual(result['record_count'], 0)
        self.assertEqual(result['activity']['session_count'], 0)
        with self.assertRaises(PermissionError):
            analyze_lifestyle(AnonymousUser())
        with self.assertRaises(ValueError):
            analyze_lifestyle(self.user, trend_threshold=-0.1)
        with self.assertRaises(ValueError):
            analyze_lifestyle(self.user, minimum_association_samples=2)
        with self.assertRaises(ValueError):
            analyze_lifestyle(
                self.user,
                start_date=date(2026, 10, 2),
                end_date=day,
            )

    def test_empty_raw_analysis_has_no_fabricated_ratings_or_activity(self):
        result = build_lifestyle_analysis(
            [],
            [],
            [],
            [],
            date(2026, 11, 1),
            date(2026, 11, 7),
            0.1,
            5,
        )

        self.assertEqual(result['record_count'], 0)
        self.assertIsNone(result['ratings']['sleep_quality']['average'])
        self.assertEqual(result['activity']['session_count'], 0)
        self.assertEqual(result['observations'], [])


class PersonalizedInsightServiceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='personalized-insight-user',
            email='personalized-insight@example.test',
            password='safe-test-pass-123',
        )

    def create_entry(self, owner, day, *, mood, stress, sleep, energy, emotion, trigger):
        created_at = timezone.make_aware(datetime.combine(day, time(12)))
        entry = MoodEntry.objects.create(
            user=owner,
            mood_score=mood,
            stress_level=stress,
            sleep_quality=sleep,
            energy_level=energy,
            primary_emotion=emotion,
            triggers_factors=trigger,
            journal_entry='private service journal detail',
        )
        MoodEntry.objects.filter(pk=entry.pk).update(created_at=created_at)
        return entry

    def test_insights_include_period_evidence_sufficiency_and_next_steps(self):
        start = date(2026, 1, 1)
        records = (
            (4, 8, 2, 3, 'Anxious'),
            (5, 8, 3, 4, 'Anxious'),
            (6, 7, 3, 5, 'Anxious'),
            (7, 6, 4, 6, 'Calm'),
            (8, 7, 5, 7, 'Calm'),
        )
        for offset, (mood, stress, sleep, energy, emotion) in enumerate(records):
            self.create_entry(
                self.user,
                start + timedelta(days=offset),
                mood=mood,
                stress=stress,
                sleep=sleep,
                energy=energy,
                emotion=emotion,
                trigger='Work',
            )
        self.create_entry(
            self.user,
            date(2025, 12, 31),
            mood=5,
            stress=5,
            sleep=3,
            energy=5,
            emotion='Okay',
            trigger='',
        )

        result = generate_personalized_insights(
            self.user,
            start_date=start,
            end_date=start + timedelta(days=4),
        )

        self.assertEqual(result['period']['start_date'], '2026-01-01')
        self.assertEqual(result['data_coverage']['mood']['record_count'], 5)
        self.assertGreater(len(result['insights']), 0)
        for insight in result['insights']:
            self.assertTrue(insight['what_was_observed'])
            self.assertEqual(insight['period'], result['period'])
            self.assertIn('evidence_count', insight['supporting_records'])
            self.assertIn('period_record_count', insight['supporting_records'])
            self.assertIn('level', insight['data_sufficiency'])
            self.assertTrue(insight['recommended_next_step'])
        self.assertNotIn('private service journal detail', str(result))
        self.assertNotIn('Work', str(result))
        self.assertTrue(any(
            item['source'] == 'stress'
            and item['type'] == 'reported_trigger_category'
            for item in result['insights']
        ))

    def test_empty_period_returns_clear_insufficient_data_insight(self):
        today = timezone.localdate()
        result = generate_personalized_insights(
            self.user,
            start_date=today - timedelta(days=6),
            end_date=today,
        )

        self.assertEqual(len(result['insights']), 1)
        insight = result['insights'][0]
        self.assertEqual(insight['type'], 'no_mood_check_ins')
        self.assertEqual(insight['data_sufficiency']['level'], 'insufficient')
        self.assertEqual(insight['supporting_records']['evidence_count'], 0)
        self.assertIn('optional', insight['recommended_next_step'])

    def test_recent_period_reports_a_check_in_gap_without_escalating_it(self):
        today = timezone.localdate()
        self.create_entry(
            self.user,
            today - timedelta(days=4),
            mood=6,
            stress=4,
            sleep=3,
            energy=6,
            emotion='Okay',
            trigger='',
        )

        result = generate_personalized_insights(
            self.user,
            start_date=today - timedelta(days=7),
            end_date=today,
        )

        gap = next(
            item for item in result['insights']
            if item['type'] == 'check_in_gap'
        )
        self.assertEqual(gap['supporting_records']['details']['days_since_check_in'], 4)
        self.assertIn('no need to log every day', gap['recommended_next_step'])

    def test_authentication_and_date_validation_are_required(self):
        with self.assertRaises(PermissionError):
            generate_personalized_insights(AnonymousUser())
        with self.assertRaises(ValueError):
            generate_personalized_insights(
                self.user,
                start_date=datetime(2026, 1, 1),
            )
        with self.assertRaises(ValueError):
            generate_personalized_insights(
                self.user,
                start_date=date(2026, 1, 2),
                end_date=date(2026, 1, 1),
            )


class RecommendationServiceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='recommendation-service-user',
            email='recommendation-service@example.test',
            password='safe-test-pass-123',
        )

    def get_recommendations(self, **overrides):
        options = {
            'start_date': date(2026, 12, 1),
            'end_date': date(2026, 12, 30),
            'check_in_count': 5,
            'mood_average': 6,
            'stress_average': 8,
            'sleep_average': 3,
            'energy_average': 5,
            'mood_change': None,
        }
        options.update(overrides)
        return get_personalized_recommendations(self.user, **options)

    def test_published_practices_are_matched_to_user_recorded_stress(self):
        breathing = Exercise.objects.create(
            title='Guided breathing practice',
            category='breathing',
            status='published',
            is_active=True,
        )
        Exercise.objects.create(
            title='Draft breathing practice',
            category='breathing',
            status='draft',
            is_active=True,
        )
        Exercise.objects.create(
            title='Archived grounding practice',
            category='grounding',
            status='published',
            is_active=False,
        )
        unrelated = Exercise.objects.create(
            title='Yoga session',
            category='yoga_flow',
            status='published',
            is_active=True,
        )

        result = self.get_recommendations()

        self.assertEqual(
            [item['exercise'].pk for item in result['recommendations']],
            [breathing.pk],
        )
        recommendation = result['recommendations'][0]
        self.assertIn('average recorded stress was 8/10', recommendation['reason'])
        self.assertEqual(
            recommendation['supporting_records']['evidence'][0]['record_count'],
            5,
        )
        self.assertNotIn(unrelated.pk, [
            item['exercise'].pk for item in result['recommendations']
        ])

    def test_completed_and_dismissed_responses_are_persisted_and_hidden(self):
        breathing = Exercise.objects.create(
            title='Breathing practice',
            category='breathing',
            status='published',
        )
        grounding = Exercise.objects.create(
            title='Grounding practice',
            category='grounding',
            status='published',
        )
        breathing_for_another_user = Exercise.objects.create(
            title="Another user's breathing practice",
            category='breathing',
            status='published',
        )
        other_user = User.objects.create_user(
            username='another-recommendation-user',
            email='another-recommendation@example.test',
            password='safe-test-pass-123',
        )
        WellnessRecommendationFeedback.objects.create(
            user=self.user,
            exercise=breathing,
            status='completed',
        )
        WellnessRecommendationFeedback.objects.create(
            user=self.user,
            exercise=grounding,
            status='dismissed',
        )
        WellnessRecommendationFeedback.objects.create(
            user=other_user,
            exercise=breathing_for_another_user,
            status='dismissed',
        )

        result = self.get_recommendations()

        self.assertEqual(
            [item['exercise'].pk for item in result['recommendations']],
            [breathing_for_another_user.pk],
        )
        self.assertEqual(result['feedback_summary'], {
            'completed_count': 1,
            'dismissed_count': 1,
        })
        self.assertCountEqual(
            [item['status'] for item in result['history']],
            ['completed', 'dismissed'],
        )

    def test_sparse_data_and_invalid_input_do_not_create_recommendations(self):
        Exercise.objects.create(
            title='Breathing practice',
            category='breathing',
            status='published',
        )
        result = self.get_recommendations(check_in_count=2)
        self.assertEqual(result['recommendations'], [])
        self.assertEqual(result['data_sufficiency']['level'], 'insufficient')

        with self.assertRaises(PermissionError):
            get_personalized_recommendations(
                AnonymousUser(),
                start_date=date(2026, 12, 1),
                end_date=date(2026, 12, 30),
                check_in_count=5,
                mood_average=6,
                stress_average=8,
                sleep_average=3,
                energy_average=5,
                mood_change=None,
            )
        with self.assertRaises(ValueError):
            self.get_recommendations(stress_average=11)


class GoalProgressServiceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='goal-progress-user',
            email='goal-progress@example.test',
            password='safe-test-pass-123',
        )

    def create_snapshot(self, goal, day):
        snapshot = record_goal_progress(goal)
        WellnessGoalProgressSnapshot.objects.filter(pk=snapshot.pk).update(
            recorded_at=timezone.make_aware(datetime.combine(day, time(12)))
        )
        return snapshot

    def test_goal_progress_history_is_user_scoped_and_excludes_goal_text(self):
        today = timezone.localdate()
        start = today - timedelta(days=6)
        active_goal = WellnessGoal.objects.create(
            user=self.user,
            title='Private goal title',
            description='Private goal detail',
            current_value=2,
            target_value=4,
            target_date=today - timedelta(days=1),
        )
        self.create_snapshot(active_goal, start)
        active_goal.current_value = 3
        active_goal.save(update_fields=['current_value'])
        self.create_snapshot(active_goal, start + timedelta(days=1))

        completed_goal = WellnessGoal.objects.create(
            user=self.user,
            title='Completed private goal',
            current_value=5,
            target_value=5,
            is_completed=True,
            target_date=today + timedelta(days=3),
        )
        self.create_snapshot(completed_goal, start + timedelta(days=1))
        WellnessGoal.objects.create(
            user=self.user,
            title='Goal without history',
            current_value=0,
            target_value=10,
        )
        other_user = User.objects.create_user(
            username='other-goal-progress-user',
            email='other-goal-progress@example.test',
            password='safe-test-pass-123',
        )
        other_goal = WellnessGoal.objects.create(
            user=other_user,
            current_value=9,
            target_value=10,
        )
        self.create_snapshot(other_goal, start + timedelta(days=2))

        result = get_goal_progress_summary(
            self.user,
            start_date=start,
            end_date=today,
        )

        self.assertEqual(result['summary'], {
            'total': 3,
            'completed': 1,
            'active': 2,
            'average_progress': 58,
        })
        self.assertEqual(result['overdue_count'], 1)
        self.assertEqual(result['due_soon_count'], 0)
        self.assertEqual(result['goal_update_count'], 3)
        self.assertEqual(result['goals_with_history'], 2)
        self.assertEqual(result['goals_without_history'], 1)
        self.assertEqual(result['progress_history'][1]['goal_update_count'], 2)
        self.assertEqual(
            result['progress_history'][1]['average_updated_goal_progress_percent'],
            88,
        )
        self.assertNotIn('Private goal title', str(result))
        self.assertNotIn('Private goal detail', str(result))

    def test_unchanged_goal_state_does_not_create_duplicate_snapshots(self):
        goal = WellnessGoal.objects.create(
            user=self.user,
            title='Stable goal',
            current_value=1,
            target_value=3,
        )

        first = record_goal_progress(goal)
        second = record_goal_progress(goal)

        self.assertEqual(first.pk, second.pk)
        self.assertEqual(WellnessGoalProgressSnapshot.objects.filter(goal=goal).count(), 1)

    def test_empty_and_unauthenticated_goal_summaries_are_safe(self):
        today = timezone.localdate()
        result = get_goal_progress_summary(
            self.user,
            start_date=today,
            end_date=today,
        )
        self.assertEqual(result['summary']['total'], 0)
        self.assertEqual(result['progress_history'], [])
        self.assertEqual(result['data_sufficiency']['level'], 'insufficient')

        with self.assertRaises(PermissionError):
            get_goal_progress_summary(AnonymousUser())
        with self.assertRaises(ValueError):
            get_goal_progress_summary(self.user, start_date=datetime(2026, 1, 1))


class WellnessCalendarServiceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='wellness-calendar-user',
            email='wellness-calendar@example.test',
            password='safe-test-pass-123',
        )
        self.today = timezone.localdate()
        self.month = self.today.replace(day=1)
        self.recorded_day = self.today

    def set_timestamp(self, model, field_name, instance, day):
        timestamp = timezone.make_aware(
            datetime.combine(day, time(12)),
            timezone.get_current_timezone(),
        )
        model.objects.filter(pk=instance.pk).update(**{field_name: timestamp})

    def test_calendar_shows_private_user_activity_counts_without_record_content(self):
        mood = MoodEntry.objects.create(
            user=self.user,
            mood_score=2,
            primary_emotion='Private emotion label',
            journal_entry='Private mood note',
            triggers_factors='Private trigger',
        )
        self.set_timestamp(MoodEntry, 'created_at', mood, self.recorded_day)

        journal = JournalEntry.objects.create(
            user=self.user,
            title='Private journal title',
            content='Private journal body',
        )
        self.set_timestamp(JournalEntry, 'created_at', journal, self.recorded_day)

        exercise = Exercise.objects.create(
            title='Private practice title',
            category='breathing',
            status='published',
        )
        practice = UserExerciseSession.objects.create(
            user=self.user,
            exercise=exercise,
            completed=True,
        )
        self.set_timestamp(UserExerciseSession, 'started_at', practice, self.recorded_day)

        goal = WellnessGoal.objects.create(
            user=self.user,
            title='Private goal title',
            current_value=1,
            target_value=1,
            is_completed=True,
        )
        snapshot = record_goal_progress(goal)
        self.set_timestamp(
            WellnessGoalProgressSnapshot,
            'recorded_at',
            snapshot,
            self.recorded_day,
        )
        active_goal = WellnessGoal.objects.create(
            user=self.user,
            title='Another private goal',
            current_value=1,
            target_value=3,
        )
        progress_snapshot = record_goal_progress(active_goal)
        self.set_timestamp(
            WellnessGoalProgressSnapshot,
            'recorded_at',
            progress_snapshot,
            self.recorded_day,
        )

        motivation = DailyMotivation.objects.create(
            user=self.user,
            text='Private motivation text',
            is_completed=True,
            completed_at=timezone.now(),
        )
        self.set_timestamp(DailyMotivation, 'completed_at', motivation, self.recorded_day)

        other_user = User.objects.create_user(
            username='other-wellness-calendar-user',
            email='other-wellness-calendar@example.test',
            password='safe-test-pass-123',
        )
        MoodEntry.objects.create(
            user=other_user,
            mood_score=10,
            created_at=timezone.now(),
        )

        result = get_wellness_calendar(
            self.user,
            month=self.month,
            selected_date=self.recorded_day,
            today=self.today,
        )

        self.assertEqual(
            result['selected_activities'],
            [
                {'label': 'Mood check-ins', 'count': 1},
                {'label': 'Journal entries', 'count': 1},
                {'label': 'Completed practices', 'count': 1},
                {'label': 'Goal progress updates', 'count': 1},
                {'label': 'Goal completion updates', 'count': 1},
                {'label': 'Completed daily activities', 'count': 1},
            ],
        )
        self.assertNotIn('Private emotion label', str(result))
        self.assertNotIn('Private mood note', str(result))
        self.assertNotIn('Private trigger', str(result))
        self.assertNotIn('Private journal title', str(result))
        self.assertNotIn('Private journal body', str(result))
        self.assertNotIn('Private practice title', str(result))
        self.assertNotIn('Private goal title', str(result))
        self.assertNotIn('Private motivation text', str(result))

    def test_calendar_is_empty_for_another_date_and_requires_authenticated_user(self):
        result = get_wellness_calendar(
            self.user,
            month=self.month,
            selected_date=self.recorded_day,
            today=self.today,
        )

        self.assertEqual(result['selected_activities'], [])
        self.assertTrue(all(len(week) == 7 for week in result['weeks']))
        self.assertGreaterEqual(len(result['weeks']), 4)
        self.assertLessEqual(len(result['weeks']), 6)
        with self.assertRaises(PermissionError):
            get_wellness_calendar(
                AnonymousUser(),
                month=self.month,
                today=self.today,
            )
        with self.assertRaises(ValueError):
            get_wellness_calendar(
                self.user,
                month=date(self.month.year, self.month.month, 2),
                today=self.today,
            )


class ProfessionalSupportServiceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='support-service-user',
            email='support-service@example.test',
            password='safe-test-pass-123',
        )
        CrisisResource.objects.create(
            resource_name='Test crisis line',
            phone_number='1199',
            is_active=True,
        )
        counsellor_user = User.objects.create_user(
            username='support-counsellor',
            email='support-counsellor@example.test',
            password='safe-test-pass-123',
            role='therapist',
        )
        Therapist.objects.create(
            user=counsellor_user,
            name='Test Counsellor',
            is_verified=True,
            is_active=True,
        )

    def test_repeated_low_mood_and_elevated_stress_suggest_support(self):
        for _ in range(3):
            MoodEntry.objects.create(
                user=self.user,
                mood_score=3,
                stress_level=8,
            )

        result = get_professional_support_summary(
            self.user,
            immediate_safety_concern=False,
        )

        self.assertEqual(result['level'], 'support_suggested')
        self.assertEqual(result['evidence']['check_in_count'], 3)
        self.assertEqual(result['evidence']['elevated_stress_count'], 3)
        self.assertEqual(result['evidence']['low_mood_count'], 3)
        self.assertEqual(result['available_resources']['crisis_resource_count'], 1)
        self.assertEqual(result['available_resources']['verified_counsellor_count'], 1)
        self.assertIn('not a clinical diagnosis', ' '.join(result['limitations']))

    def test_explicit_immediate_safety_concern_is_urgent(self):
        result = get_professional_support_summary(
            self.user,
            immediate_safety_concern=True,
        )

        self.assertEqual(result['level'], 'urgent')
        self.assertIn('trusted person', result['next_step'])

    def test_mood_scores_alone_do_not_create_urgent_status(self):
        MoodEntry.objects.create(
            user=self.user,
            mood_score=1,
            stress_level=10,
        )
        result = get_professional_support_summary(
            self.user,
            immediate_safety_concern=False,
        )

        self.assertNotEqual(result['level'], 'urgent')

    def test_support_summary_is_user_scoped_and_requires_authentication(self):
        other_user = User.objects.create_user(
            username='other-support-user',
            email='other-support@example.test',
            password='safe-test-pass-123',
        )
        MoodEntry.objects.create(
            user=other_user,
            mood_score=1,
            stress_level=10,
        )
        result = get_professional_support_summary(self.user)
        self.assertEqual(result['evidence']['check_in_count'], 0)

        with self.assertRaises(PermissionError):
            get_professional_support_summary(AnonymousUser())
