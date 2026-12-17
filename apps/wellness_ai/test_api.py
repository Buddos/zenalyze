from datetime import datetime, time, timedelta
import os
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.wellness.models import Exercise, MoodEntry
from apps.administration.models import CrisisResource
from apps.community.models import GroupCounsellingRegistration, GroupCounsellingSession
from apps.therapists.models import Therapist
from apps.wellness_ai.models import (
    AIActivityLog,
    AIConsent,
    AIConversation,
    AIMessage,
    AIModelRun,
    SupportRecommendation,
    WellbeingFlag,
    WellnessInsight,
)
from apps.wellness_ai.services.insight_service import generate_and_store_insights


User = get_user_model()


class WellnessAIAPITests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='wellness-ai-api-user',
            email='wellness-ai-api@example.test',
            password='safe-test-pass-123',
        )
        self.other_user = User.objects.create_user(
            username='wellness-ai-api-other',
            email='wellness-ai-api-other@example.test',
            password='safe-test-pass-123',
        )
        self.client.force_login(self.user)

    def url(self, name, *args):
        return reverse(f'wellness_ai:{name}', args=args)

    def add_checkins(self, user=None, *, days=5, mood=4, stress=8):
        user = user or self.user
        today = timezone.localdate()
        for offset in range(days):
            entry = MoodEntry.objects.create(
                user=user,
                mood_score=mood,
                stress_level=stress,
                sleep_quality=2,
                energy_level=4,
                primary_emotion='Anxious',
                triggers_factors='Work',
                journal_entry='This private journal must never be in AI output.',
            )
            created = timezone.make_aware(datetime.combine(
                today - timedelta(days=offset),
                time(12),
            ))
            MoodEntry.objects.filter(pk=entry.pk).update(created_at=created)

    def test_api_requires_authentication_and_validates_bounded_date_ranges(self):
        self.client.logout()
        unauthenticated = Client().get(self.url('health'))
        self.assertEqual(unauthenticated.status_code, 403)

        self.client.force_login(self.user)
        invalid = self.client.get(self.url('mood_analysis'), {
            'start_date': '2024-01-01',
            'end_date': '2025-01-02',
        })
        self.assertEqual(invalid.status_code, 400)
        self.assertIn('date_range', invalid.json())

    def test_mood_and_trend_endpoints_return_owner_scoped_structured_results(self):
        self.add_checkins(days=4, mood=5, stress=6)
        self.add_checkins(self.other_user, days=4, mood=1, stress=10)

        mood = self.client.get(self.url('mood_analysis'))
        trends = self.client.get(self.url('trends'))

        self.assertEqual(mood.status_code, 200)
        self.assertEqual(mood.json()['record_count'], 4)
        self.assertEqual(mood.json()['average_mood'], 5.0)
        self.assertNotIn('private journal', str(mood.json()))
        self.assertEqual(trends.status_code, 200)
        self.assertTrue(any(
            item['metric'] == 'mood' and item['supporting_records'] == 4
            for item in trends.json()['trends']
        ))

    def test_insights_are_persisted_deduplicated_and_model_runs_are_tracked(self):
        self.add_checkins(days=5)
        start = timezone.localdate() - timedelta(days=4)
        end = timezone.localdate()

        first = generate_and_store_insights(
            self.user,
            start_date=start,
            end_date=end,
        )
        second = generate_and_store_insights(
            self.user,
            start_date=start,
            end_date=end,
        )

        self.assertGreater(len(first['insights']), 0)
        self.assertEqual(len(first['insights']), len(second['insights']))
        self.assertEqual(
            WellnessInsight.objects.filter(
                user=self.user,
                period_start=start,
                period_end=end,
            ).count(),
            len(first['insights']),
        )
        self.assertEqual(
            AIModelRun.objects.filter(
                user=self.user,
                engine_name='wellness_insight_service',
                execution_status='succeeded',
            ).count(),
            2,
        )
        self.assertNotIn('This private journal', str(first))

    def test_insights_api_saves_then_allows_only_owner_to_dismiss_them(self):
        self.add_checkins(days=4)
        generated = self.client.post(
            self.url('insights'),
            data={},
            content_type='application/json',
        )
        self.assertEqual(generated.status_code, 200)
        insight = WellnessInsight.objects.filter(user=self.user).first()
        self.assertIsNotNone(insight)

        other_client = Client()
        other_client.force_login(self.other_user)
        denied = other_client.patch(
            self.url('insight_status', insight.pk),
            data='{"is_dismissed":true}',
            content_type='application/json',
        )
        self.assertEqual(denied.status_code, 404)

        updated = self.client.patch(
            self.url('insight_status', insight.pk),
            data='{"is_read":true,"is_dismissed":true}',
            content_type='application/json',
        )
        self.assertEqual(updated.status_code, 200)
        insight.refresh_from_db()
        self.assertTrue(insight.is_read)
        self.assertTrue(insight.is_dismissed)
        self.assertTrue(AIActivityLog.objects.filter(
            user=self.user,
            event_type='insight_updated',
        ).exists())

    def test_recommendations_cover_wellness_actions_and_enforce_ownership(self):
        self.add_checkins(days=5)
        exercise = Exercise.objects.create(
            title='Published breathing practice',
            category='breathing',
            status='published',
            is_active=True,
        )
        response = self.client.get(self.url('recommendations'))
        self.assertEqual(response.status_code, 200)
        recommendations = response.json()['recommendations']
        self.assertTrue(any(item['recommendation_type'] == 'journaling' for item in recommendations))
        exercise_item = next(
            item for item in recommendations
            if item['related_activity_title'] == exercise.title
        )
        self.assertIn('history', response.json())
        self.assertTrue(AIModelRun.objects.filter(
            user=self.user,
            engine_name='recommendation_engine',
            execution_status='succeeded',
        ).exists())
        denied = Client()
        denied.force_login(self.other_user)
        other_recommendation = denied.post(
            self.url('recommendation_status', exercise_item['id'], 'complete'),
        )
        self.assertEqual(other_recommendation.status_code, 404)
        completed = self.client.post(
            self.url('recommendation_status', exercise_item['id'], 'complete'),
        )
        self.assertEqual(completed.status_code, 200)
        self.assertEqual(completed.json()['status'], 'completed')
        self.assertTrue(SupportRecommendation.objects.filter(
            user=self.user,
            id=exercise_item['id'],
            status='completed',
        ).exists())

    def test_assistant_recommendation_intent_returns_activity_suggestions(self):
        self.add_checkins(days=4, mood=8, stress=2)
        exercise = Exercise.objects.create(
            title='A suitable breathing practice',
            category='breathing',
            status='published',
            is_active=True,
        )

        response = self.client.post(
            self.url('assistant_chat'),
            data='{"message":"What activity do you recommend?"}',
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            exercise.title,
            response.json()['assistant_message']['content'],
        )
        self.assertNotIn(
            'active goal(s)',
            response.json()['assistant_message']['content'],
        )

    def test_support_suggestions_link_verified_counsellors_and_group_sessions(self):
        self.add_checkins(days=5, mood=4, stress=8)
        counsellor_user = User.objects.create_user(
            username='verified-ai-counsellor',
            email='verified-ai-counsellor@example.test',
            password='safe-test-pass-123',
            role='therapist',
        )
        counsellor = Therapist.objects.create(
            user=counsellor_user,
            name='Verified Counsellor',
            specialization='Stress support',
            is_verified=True,
        )
        available_session = GroupCounsellingSession.objects.create(
            title='Upcoming wellbeing group',
            description='A facilitated group session.',
            category='stress_management',
            facilitator=counsellor,
            starts_at=timezone.now() + timedelta(days=7),
            session_format='virtual',
        )
        full_session = GroupCounsellingSession.objects.create(
            title='Full wellbeing group',
            description='A session that has no remaining seats.',
            category='stress_management',
            facilitator=counsellor,
            starts_at=timezone.now() + timedelta(days=8),
            session_format='virtual',
            capacity=1,
        )
        GroupCounsellingRegistration.objects.create(
            session=full_session,
            participant=self.other_user,
            status='registered',
        )
        GroupCounsellingSession.objects.create(
            title='Closed-registration wellbeing group',
            description='A session whose registration deadline has passed.',
            category='stress_management',
            facilitator=counsellor,
            starts_at=timezone.now() + timedelta(days=9),
            registration_deadline=timezone.now() - timedelta(minutes=1),
            session_format='virtual',
        )
        CrisisResource.objects.create(
            resource_name='Community Support Resource',
            phone_number='1199',
            description='Verified support contact.',
            is_active=True,
        )

        response = self.client.get(self.url('recommendations'))

        self.assertEqual(response.status_code, 200)
        types = {item['recommendation_type'] for item in response.json()['recommendations']}
        self.assertIn('counsellor', types)
        self.assertIn('group_counselling', types)
        self.assertIn('resource', types)
        group_recommendations = [
            item for item in response.json()['recommendations']
            if item['recommendation_type'] == 'group_counselling'
        ]
        self.assertEqual(
            [item['related_group_title'] for item in group_recommendations],
            [available_session.title],
        )

    def test_conversations_messages_and_deletion_are_user_scoped(self):
        first = self.client.post(
            self.url('conversations'),
            data='{"title":"My private conversation"}',
            content_type='application/json',
        )
        self.assertEqual(first.status_code, 201)
        conversation_id = first.json()['id']
        conversation = AIConversation.objects.get(pk=conversation_id)
        AIMessage.objects.create(
            conversation=conversation,
            sender='user',
            content='My private chat text',
        )

        other_client = Client()
        other_client.force_login(self.other_user)
        forbidden = other_client.get(
            self.url('conversation_detail', conversation_id),
        )
        self.assertEqual(forbidden.status_code, 404)

        own = self.client.get(self.url('conversation_detail', conversation_id))
        self.assertEqual(own.status_code, 200)
        self.assertEqual(own.json()['messages'][0]['content'], 'My private chat text')
        deleted = self.client.delete(self.url('conversation_detail', conversation_id))
        self.assertEqual(deleted.status_code, 204)
        self.assertFalse(AIConversation.objects.filter(pk=conversation_id).exists())
        self.assertTrue(AIActivityLog.objects.filter(
            user=self.user,
            event_type='conversation_deleted',
        ).exists())

    def test_external_provider_is_never_called_before_explicit_consent(self):
        environment = {
            'WELLNESS_AI_ENABLED': 'true',
            'WELLNESS_AI_PROVIDER_URL': 'https://provider.example.test/v1/chat/completions',
            'WELLNESS_AI_API_KEY': 'test-only-key',
            'WELLNESS_AI_MODEL': 'test-model',
        }
        with patch.dict(os.environ, environment, clear=False):
            with patch('apps.wellness_ai.views.generate_response') as generate:
                response = self.client.post(
                    self.url('assistant_chat'),
                    data='{"message":"Give me a gentle grounding reminder"}',
                    content_type='application/json',
                )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()['external_provider_used'])
        generate.assert_not_called()

    def test_explicit_consent_allows_optional_provider_and_is_revocable(self):
        self.add_checkins(days=4, mood=6, stress=5)
        conversation = AIConversation.objects.create(user=self.user)
        AIMessage.objects.create(
            conversation=conversation,
            sender='user',
            content='Private message written before external consent.',
            metadata={'external_processing_consent': False},
        )
        environment = {
            'WELLNESS_AI_ENABLED': 'true',
            'WELLNESS_AI_PROVIDER_URL': 'https://provider.example.test/v1/chat/completions',
            'WELLNESS_AI_API_KEY': 'test-only-key',
            'WELLNESS_AI_MODEL': 'test-model',
        }
        with patch.dict(os.environ, environment, clear=False):
            granted = self.client.post(
                self.url('consent'),
                data='{"consent_type":"external_ai_processing","granted":true,"consent_version":"1"}',
                content_type='application/json',
            )
            self.assertEqual(granted.status_code, 200)
            with patch(
                'apps.wellness_ai.views.generate_response',
                return_value={
                    'content': 'I can offer a gentle grounding activity.',
                    'provider': 'openai_compatible',
                    'model': 'test-model',
                    'duration_ms': 12,
                    'input_tokens': 20,
                    'output_tokens': 10,
                },
            ) as generate:
                response = self.client.post(
                    self.url('assistant_chat'),
                    data=(
                        '{"message":"How has my mood been recently?",'
                        f'"conversation_id":"{conversation.pk}"}}'
                    ),
                    content_type='application/json',
                )
            self.assertTrue(response.json()['external_provider_used'])
            generate.assert_called_once()
            provider_context = generate.call_args.kwargs['structured_context']
            provider_history = generate.call_args.kwargs['history']
            self.assertIn('mood_summary', provider_context)
            self.assertNotIn('private journal', str(provider_context).lower())
            self.assertNotIn(
                'Private message written before external consent.',
                str(provider_history),
            )

            consent = AIConsent.objects.get(user=self.user)
            withdrawn = self.client.delete(
                self.url('consent_delete', consent.pk),
            )
            self.assertEqual(withdrawn.status_code, 204)
            consent.refresh_from_db()
            self.assertFalse(consent.granted)
            self.assertIsNotNone(consent.withdrawn_at)

    def test_urgent_chat_routes_to_human_support_without_external_processing(self):
        with patch('apps.wellness_ai.views.generate_response') as generate:
            response = self.client.post(
                self.url('assistant_chat'),
                data='{"message":"I am thinking about suicide and need help"}',
                content_type='application/json',
            )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()['external_provider_used'])
        self.assertEqual(
            response.json()['assistant_message']['response_status'],
            'safety_redirect',
        )
        self.assertIn('/crisis-help/', response.json()['assistant_message']['content'])
        self.assertTrue(WellbeingFlag.objects.filter(
            user=self.user,
            support_category='urgent',
            status='open',
        ).exists())
        generate.assert_not_called()

    def test_support_assessment_uses_explicit_flag_and_stores_private_flag(self):
        self.add_checkins(days=4, mood=8, stress=2)
        normal = self.client.get(self.url('support_assessment'))
        self.assertEqual(normal.status_code, 200)
        self.assertEqual(normal.json()['level'], 'normal')

        urgent = self.client.post(
            self.url('support_assessment'),
            data='{"immediate_safety_concern":true}',
            content_type='application/json',
        )
        self.assertEqual(urgent.status_code, 200)
        self.assertEqual(urgent.json()['level'], 'urgent')
        self.assertIn('urgent_action', urgent.json())
        self.assertTrue(WellbeingFlag.objects.filter(
            user=self.user,
            support_category='urgent',
            status='open',
        ).exists())
        self.assertEqual(
            AIModelRun.objects.filter(
                user=self.user,
                engine_name='wellbeing_assessment',
                execution_status='succeeded',
            ).count(),
            2,
        )

    def test_ai_data_deletion_removes_user_records_and_leaves_minimal_audit_event(self):
        self.add_checkins(days=3)
        self.client.post(
            self.url('assistant_chat'),
            data='{"message":"How has my mood been recently?"}',
            content_type='application/json',
        )
        self.client.post(
            self.url('consent'),
            data='{"consent_type":"external_ai_processing","granted":true,"consent_version":"1"}',
            content_type='application/json',
        )
        self.assertTrue(AIConversation.objects.filter(user=self.user).exists())
        self.assertTrue(AIConsent.objects.filter(user=self.user).exists())

        deleted = self.client.delete(self.url('delete_ai_data'))
        self.assertEqual(deleted.status_code, 204)
        self.assertFalse(AIConversation.objects.filter(user=self.user).exists())
        self.assertFalse(AIConsent.objects.filter(user=self.user).exists())
        self.assertFalse(AIModelRun.objects.filter(user=self.user).exists())
        self.assertEqual(
            AIActivityLog.objects.filter(user=self.user).values_list('event_type', flat=True).get(),
            'ai_data_deleted',
        )

    def test_session_authentication_enforces_csrf_for_writes(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user)
        page = csrf_client.get(reverse('community:ai_chat'))
        self.assertEqual(page.status_code, 200)
        rejected = csrf_client.post(
            self.url('conversations'),
            data='{}',
            content_type='application/json',
        )
        self.assertEqual(rejected.status_code, 403)
        token = csrf_client.cookies['csrftoken'].value
        accepted = csrf_client.post(
            self.url('conversations'),
            data='{}',
            content_type='application/json',
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(accepted.status_code, 201)
