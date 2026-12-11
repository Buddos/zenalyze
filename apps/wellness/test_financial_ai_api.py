from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.wellness.models import FinancialEntry


User = get_user_model()


GET_ENDPOINTS = (
    'overview',
    'summary',
    'trends',
    'budgets',
    'spending_analysis',
    'spending_comparison',
    'spending_anomalies',
    'forecast',
    'insights',
    'monthly_report',
    'recommendations',
)

ALL_ENDPOINTS = GET_ENDPOINTS + (
    'budgets_analyze',
    'insights_generate',
    'monthly_report_generate',
)


class FinancialAIAPITests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='finance-api-user',
            email='finance-api@example.test',
            password='safe-test-pass-123',
        )
        self.other_user = User.objects.create_user(
            username='finance-api-other',
            email='finance-api-other@example.test',
            password='safe-test-pass-123',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.today = timezone.localdate()

    def url(self, endpoint):
        return reverse(f'financial_ai:{endpoint}')

    def create_entry(self, user, amount, category, *, currency='KES', description='private memo'):
        entry = FinancialEntry.objects.create(
            user=user,
            amount=Decimal(amount),
            category=category,
            currency=currency,
            description=description,
        )
        entry.created_at = timezone.make_aware(
            datetime.combine(self.today, datetime.min.time()),
            timezone.get_current_timezone(),
        )
        entry.save(update_fields=['created_at'])
        return entry

    def test_all_get_endpoints_return_consistent_json(self):
        for endpoint in GET_ENDPOINTS:
            with self.subTest(endpoint=endpoint):
                response = self.client.get(self.url(endpoint))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data['status'], 'success')
                self.assertIsInstance(response.data['data'], dict)

    def test_analysis_post_endpoints_are_read_only(self):
        self.create_entry(self.user, '2500.00', 'Income')
        initial_count = FinancialEntry.objects.count()

        for endpoint in ('budgets_analyze', 'insights_generate', 'monthly_report_generate'):
            with self.subTest(endpoint=endpoint):
                response = self.client.post(
                    self.url(endpoint),
                    {'currency': 'KES'},
                    format='json',
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data['status'], 'success')
                self.assertIsInstance(response.data['data'], dict)

        self.assertEqual(FinancialEntry.objects.count(), initial_count)

    def test_all_endpoints_require_authentication(self):
        anonymous_client = APIClient()
        for endpoint in ALL_ENDPOINTS:
            with self.subTest(endpoint=endpoint):
                if endpoint in {'budgets_analyze', 'insights_generate', 'monthly_report_generate'}:
                    response = anonymous_client.post(self.url(endpoint), {}, format='json')
                else:
                    response = anonymous_client.get(self.url(endpoint))
                self.assertIn(response.status_code, (401, 403))
                self.assertEqual(response.data['status'], 'error')
                self.assertIn('error', response.data)

    def test_financial_data_is_scoped_to_authenticated_user_and_currency(self):
        self.create_entry(self.user, '1000.00', 'Income', currency='KES')
        self.create_entry(self.user, '50.00', 'Food', currency='USD')
        self.create_entry(self.other_user, '9000.00', 'Income', currency='KES')

        response = self.client.get(self.url('summary'), {'currency': 'KES'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['data']['income'], '1000.00')
        self.assertEqual(response.data['data']['expenses'], '0')

    def test_overview_excludes_sensitive_transaction_descriptions_and_user_ids(self):
        self.create_entry(self.user, '250.00', 'Food')

        response = self.client.get(self.url('overview'))
        data = response.data['data']
        transaction = data['recent_transactions'][0]

        self.assertNotIn('private memo', response.content.decode())
        self.assertNotIn('user_id', data)
        self.assertNotIn('id', transaction)
        self.assertNotIn('description', transaction)
        self.assertEqual(transaction['amount'], '250.00')
        evidence = data['financial_explanation']
        self.assertEqual(evidence['source_of_truth'], 'financial_intelligence_engine')
        self.assertTrue(evidence['facts'])
        self.assertTrue(evidence['recommendations'])
        self.assertTrue(all(source['evidence_ids'] for source in evidence['recommendations']))
        self.assertTrue(data['summary']['has_current_month_entries'])
        self.assertFalse(data['cash_flow']['previous_period']['has_entries'])

    def test_date_range_filters_data_and_is_returned_in_response(self):
        self.create_entry(self.user, '100.00', 'Food')
        start = self.today.replace(day=1).isoformat()
        end = self.today.isoformat()

        response = self.client.get(
            self.url('spending_analysis'),
            {'start_date': start, 'end_date': end},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['data']['month_expenses'], '100.00')
        self.assertEqual(response.data['data']['period']['start_date'], start)
        self.assertEqual(response.data['data']['period']['end_date'], end)

    def test_invalid_currency_dates_ranges_and_unknown_parameters_are_rejected(self):
        invalid_queries = (
            {'currency': 'GBP'},
            {'start_date': 'not-a-date'},
            {'start_date': '2026-02-30'},
            {'start_date': '2026-12-11', 'end_date': '2026-12-10'},
            {'start_date': '2026-01-01', 'end_date': '2026-08-01'},
            {'end_date': (self.today + timedelta(days=1)).isoformat()},
            {'start_date': '2026-12-11', 'end_date': self.today.isoformat()},
            {'user_id': str(self.user.pk)},
        )
        for query in invalid_queries:
            with self.subTest(query=query):
                response = self.client.get(self.url('overview'), query)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.data['status'], 'error')
                self.assertIn('error', response.data)

    def test_post_body_validation_uses_same_error_shape(self):
        response = self.client.post(
            self.url('budgets_analyze'),
            {'currency': 'GBP'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['status'], 'error')
        self.assertEqual(response.data['error']['code'], 'invalid_request')

    def test_forecast_endpoint_exposes_statistical_assumptions_and_holdout_metrics(self):
        response = self.client.get(self.url('forecast'))
        projection = response.data['data']['statistical_projection']

        self.assertEqual(response.status_code, 200)
        self.assertEqual(projection['status'], 'insufficient_history')
        self.assertEqual(projection['forecast_horizon_months'], 3)
        self.assertTrue(projection['assumptions'])
        self.assertIn('evaluation', projection)

    def test_explicit_insight_generation_sends_only_current_users_aggregates(self):
        self.create_entry(self.user, '1000.00', 'Income', description='private memo')
        self.create_entry(self.other_user, '9000.00', 'Income', description='other private memo')

        class Provider:
            name = 'test_provider'

            def explain(inner_self, context, *, mode):
                inner_self.context = context
                return {
                    'explanations': [
                        {
                            'insight_id': insight['insight_id'],
                            'text': 'This refers to recorded income activity.',
                            'evidence_ids': [insight['evidence_ids'][0]],
                        }
                        for insight in context['insights']
                    ],
                    'answer': {
                        'text': 'This answer follows the verified records.',
                        'evidence_ids': [context['answer_evidence_ids'][0]],
                    },
                }

        provider = Provider()
        with patch(
            'apps.wellness.services.financial_intelligence.explanations.'
            'configured_financial_explanation_provider',
            return_value=provider,
        ):
            response = self.client.post(
                self.url('insights_generate'),
                {'mode': 'question', 'question': 'How much income did I record?'},
                format='json',
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['data']['explanation']['status'], 'generated')
        self.assertNotIn('question', provider.context)
        self.assertNotIn('private memo', str(provider.context))
        self.assertNotIn('other private memo', str(provider.context))
        self.assertNotIn('9000.00', str(provider.context))
        self.assertNotIn('How much income', response.content.decode())

    def test_monthly_report_endpoints_and_question_validation(self):
        self.create_entry(self.user, '1000.00', 'Income')

        report = self.client.get(self.url('monthly_report'))
        generated = self.client.post(
            self.url('monthly_report_generate'),
            {'currency': 'KES'},
            format='json',
        )
        invalid_question = self.client.post(
            self.url('insights_generate'),
            {'question': 'x' * 501},
            format='json',
        )

        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.data['data']['explanation']['status'], 'disabled')
        self.assertEqual(generated.status_code, 200)
        self.assertIn('summary', generated.data['data'])
        self.assertEqual(invalid_question.status_code, 400)
        self.assertEqual(invalid_question.data['status'], 'error')

    def test_repeated_and_conflicting_parameters_are_rejected(self):
        repeated = self.client.get(
            self.url('overview'),
            [('currency', 'KES'), ('currency', 'USD')],
        )
        conflicting = self.client.post(
            f'{self.url("insights_generate")}?currency=KES',
            {'currency': 'USD'},
            format='json',
        )

        self.assertEqual(repeated.status_code, 400)
        self.assertEqual(conflicting.status_code, 400)
        self.assertEqual(repeated.data['status'], 'error')
        self.assertEqual(conflicting.data['status'], 'error')

    def test_only_declared_methods_are_accepted(self):
        get_response = self.client.get(self.url('budgets_analyze'))
        post_response = self.client.post(self.url('summary'), {}, format='json')

        self.assertEqual(get_response.status_code, 405)
        self.assertEqual(post_response.status_code, 405)
        self.assertEqual(get_response.data['status'], 'error')
        self.assertEqual(post_response.data['status'], 'error')
