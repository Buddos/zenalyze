from datetime import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.utils import timezone

from apps.wellness.models import FinancialEntry
from apps.wellness.services.financial_intelligence import (
    analyze_budget,
    analyze_cash_flow,
    analyze_finances,
    analyze_savings,
    analyze_spending,
    detect_expense_anomalies,
    detect_financial_trends,
    detect_isolation_forest_anomalies,
    exponential_smoothing,
    forecast_finances,
    generate_recommendations,
    moving_average,
)
from apps.wellness.services.financial_intelligence.common import (
    FinancialDataset,
    safe_percentage,
)


User = get_user_model()


class FinancialIntelligenceServiceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='finance-engine-user',
            email='finance-engine@example.test',
            password='safe-test-pass-123',
        )
        self.other_user = User.objects.create_user(
            username='other-finance-user',
            email='other-finance@example.test',
            password='safe-test-pass-123',
        )
        self.as_of = timezone.make_aware(
            datetime(2026, 12, 10, 12, 0),
            timezone.get_current_timezone(),
        )

    def create_entry(
        self,
        amount,
        category,
        *,
        user=None,
        currency='KES',
        created_at=None,
        subcategory='',
    ):
        entry = FinancialEntry.objects.create(
            user=user or self.user,
            amount=Decimal(amount),
            category=category,
            currency=currency,
            subcategory=subcategory,
        )
        entry.created_at = created_at or self.as_of
        entry.save(update_fields=['created_at'])
        return entry

    def dataset(self, *, user=None, currency='KES', as_of=None):
        return FinancialDataset.for_user(
            user or self.user,
            currency,
            as_of=as_of or self.as_of,
        )

    def test_dataset_requires_authenticated_user_and_supported_currency(self):
        with self.assertRaises(PermissionDenied):
            FinancialDataset.for_user(AnonymousUser(), 'KES', as_of=self.as_of)
        with self.assertRaises(ValueError):
            FinancialDataset.for_user(self.user, 'GBP', as_of=self.as_of)

    def test_dataset_scopes_rows_to_user_and_currency(self):
        self.create_entry('500.00', 'Income')
        self.create_entry('25.00', 'Food', currency='EUR')
        self.create_entry('900.00', 'Income', user=self.other_user)

        dataset = self.dataset()

        self.assertEqual(len(dataset.entries), 1)
        self.assertEqual(dataset.entries[0].amount, Decimal('500.00'))
        self.assertEqual(dataset.currency, 'KES')

    def test_budget_spending_cash_flow_and_savings_use_decimal_amounts(self):
        self.create_entry('50000.00', 'Income')
        self.create_entry('15000.00', 'Housing')
        self.create_entry('10000.00', 'Food', subcategory='Groceries')
        self.create_entry('20000.00', 'Entertainment')
        self.create_entry('10000.00', 'Savings')
        dataset = self.dataset()

        budget = analyze_budget(dataset)
        spending = analyze_spending(dataset)
        cash_flow = analyze_cash_flow(dataset, spending)
        savings = analyze_savings(dataset)

        self.assertEqual(budget['needs_pct'], Decimal('50.00'))
        self.assertEqual(budget['wants_pct'], Decimal('40.00'))
        self.assertEqual(spending['month_expenses'], Decimal('45000.00'))
        self.assertEqual(spending['daily_burn_rate'], Decimal('4500.00'))
        groceries = next(
            item for item in spending['subcategory_breakdown']
            if item['name'] == 'Groceries'
        )
        self.assertEqual(groceries['amount'], Decimal('10000.00'))
        self.assertEqual(cash_flow['remaining'], Decimal('-5000.00'))
        self.assertEqual(savings['savings_rate'], Decimal('20.00'))
        self.assertEqual(cash_flow['month_income'], Decimal('50000.00'))

    def test_empty_data_returns_zero_safe_results_and_no_anomalies(self):
        dataset = self.dataset()
        result = analyze_finances(
            self.user,
            'KES',
            as_of=self.as_of,
            display_symbol='KSh',
        )

        self.assertEqual(safe_percentage(Decimal('0'), Decimal('0')), Decimal('0'))
        self.assertFalse(result['has_current_month_entries'])
        self.assertEqual(result['month_expenses'], Decimal('0'))
        self.assertEqual(result['savings_rate'], Decimal('0'))
        self.assertEqual(detect_expense_anomalies(dataset), [])
        self.assertEqual(result['expense_direction'], 'insufficient_history')

    def test_cash_flow_uses_previous_and_current_local_months(self):
        self.create_entry('1000.00', 'Income', created_at=timezone.make_aware(
            datetime(2026, 11, 12, 12, 0), timezone.get_current_timezone()
        ))
        self.create_entry('400.00', 'Food', created_at=timezone.make_aware(
            datetime(2026, 11, 12, 12, 0), timezone.get_current_timezone()
        ))
        self.create_entry('2000.00', 'Income')
        self.create_entry('500.00', 'Food')
        dataset = self.dataset()

        cash_flow = analyze_cash_flow(dataset, analyze_spending(dataset))

        self.assertEqual(cash_flow['previous_income'], Decimal('1000.00'))
        self.assertEqual(cash_flow['previous_expenses'], Decimal('400.00'))
        self.assertEqual(cash_flow['month_income'], Decimal('2000.00'))
        self.assertEqual(cash_flow['month_expenses'], Decimal('500.00'))
        self.assertEqual(cash_flow['expense_change'], Decimal('25'))

    def test_trend_detection_requires_history_and_detects_monotonic_expenses(self):
        for month, amount in ((9, '100.00'), (10, '200.00'), (11, '300.00')):
            self.create_entry(
                amount,
                'Food',
                created_at=timezone.make_aware(
                    datetime(2026, month, 15, 12, 0),
                    timezone.get_current_timezone(),
                ),
            )

        trends = detect_financial_trends(self.dataset())

        self.assertEqual(trends['expense_direction'], 'increasing')
        self.assertEqual(trends['expense_trend_months'], 3)
        self.assertEqual(trends['expense_trend_change_pct'], Decimal('200'))

    def test_anomaly_detection_needs_three_observed_months_and_flags_a_spike(self):
        for month in (9, 10, 11):
            self.create_entry(
                '3000.00',
                'Food',
                created_at=timezone.make_aware(
                    datetime(2026, month, 15, 12, 0),
                    timezone.get_current_timezone(),
                ),
            )
        self.create_entry('3000.00', 'Food')

        anomalies = detect_expense_anomalies(self.dataset())

        self.assertEqual(len(anomalies), 1)
        self.assertEqual(anomalies[0]['category'], 'Food')
        self.assertEqual(anomalies[0]['expected_amount'], Decimal('1000.00'))
        self.assertEqual(anomalies[0]['multiple'], Decimal('3.00'))
        self.assertEqual(anomalies[0]['baseline_months'], 3)

    def test_missing_historical_months_do_not_create_anomaly_baselines(self):
        self.create_entry(
            '3000.00',
            'Food',
            created_at=timezone.make_aware(
                datetime(2026, 11, 15, 12, 0),
                timezone.get_current_timezone(),
            ),
        )
        self.create_entry('3000.00', 'Food')

        self.assertEqual(detect_expense_anomalies(self.dataset()), [])

    def test_recommendations_include_what_why_and_action(self):
        self.create_entry('10000.00', 'Income')
        self.create_entry('8000.00', 'Food')
        dataset = self.dataset()
        budget = analyze_budget(dataset)
        spending = analyze_spending(dataset)
        cash_flow = analyze_cash_flow(dataset, spending)
        trends = detect_financial_trends(dataset)
        savings = analyze_savings(dataset)

        recommendations = generate_recommendations(
            budget,
            spending,
            cash_flow,
            trends,
            [],
            savings,
            'KSh',
        )

        self.assertTrue(recommendations)
        self.assertTrue(all(
            recommendation['what']
            and recommendation['why']
            and recommendation['action']
            for recommendation in recommendations
        ))

    def test_recommendations_flag_category_concentration_and_monthly_change(self):
        self.create_entry(
            '1000.00',
            'Food',
            created_at=timezone.make_aware(
                datetime(2026, 11, 12, 12, 0),
                timezone.get_current_timezone(),
            ),
        )
        self.create_entry('10000.00', 'Income')
        self.create_entry('6000.00', 'Food')
        dataset = self.dataset()
        budget = analyze_budget(dataset)
        spending = analyze_spending(dataset)
        cash_flow = analyze_cash_flow(dataset, spending)
        trends = detect_financial_trends(dataset)
        savings = analyze_savings(dataset)

        recommendations = generate_recommendations(
            budget,
            spending,
            cash_flow,
            trends,
            [],
            savings,
            'KSh',
        )
        titles = {item['title'] for item in recommendations}

        self.assertIn('Review spending on food', titles)
        self.assertIn('Spending is up from last month', titles)

    def test_moving_average_and_exponential_smoothing_are_decimal_based(self):
        values = [
            Decimal('100.00'),
            Decimal('200.00'),
            Decimal('300.00'),
            Decimal('400.00'),
        ]

        self.assertEqual(moving_average(values), Decimal('300.00'))
        self.assertEqual(exponential_smoothing(values), Decimal('312.50'))

    def test_forecast_uses_completed_user_history_and_evaluates_holdouts(self):
        for month in range(1, 12):
            date_in_month = timezone.make_aware(
                datetime(2026, month, 10, 12, 0),
                timezone.get_current_timezone(),
            )
            self.create_entry('5000.00', 'Income', created_at=date_in_month)
            self.create_entry(str(month * 100), 'Food', created_at=date_in_month)
            self.create_entry('500.00', 'Savings', created_at=date_in_month)
        self.create_entry('99999.00', 'Food')

        forecast = forecast_finances(self.dataset())

        self.assertEqual(forecast['status'], 'available')
        self.assertEqual(forecast['history_months'], 11)
        self.assertEqual(forecast['series']['expenses']['observations'], 11)
        self.assertNotIn(
            '2026-12',
            [point['month'] for point in forecast['series']['expenses']['history']],
        )
        self.assertEqual(
            [item['month'] for item in forecast['monthly_projections']],
            ['2027-01', '2027-02', '2027-03'],
        )
        self.assertEqual(
            forecast['series']['expenses']['evaluation']['moving_average']['holdout_months'],
            3,
        )
        self.assertIsNotNone(forecast['series']['expenses']['evaluation']['moving_average']['mae'])
        self.assertIsNotNone(forecast['series']['expenses']['evaluation']['moving_average']['rmse'])
        self.assertEqual(
            forecast['monthly_projections'][0]['net_cash_flow'],
            forecast['monthly_projections'][0]['income']
            - forecast['monthly_projections'][0]['expenses']
            - forecast['monthly_projections'][0]['savings'],
        )

    def test_forecast_uses_last_observed_baseline_for_sparse_history(self):
        for month, amount in ((10, '150.00'), (11, '250.00')):
            self.create_entry(
                amount,
                'Food',
                created_at=timezone.make_aware(
                    datetime(2026, month, 10, 12, 0),
                    timezone.get_current_timezone(),
                ),
            )

        forecast = forecast_finances(self.dataset())

        self.assertEqual(forecast['series']['expenses']['status'], 'baseline')
        self.assertEqual(
            forecast['series']['expenses']['selected_method'],
            'last_observed_baseline',
        )
        self.assertEqual(
            forecast['series']['expenses']['predictions'][0]['amount'],
            Decimal('250.00'),
        )
        self.assertEqual(
            forecast['series']['expenses']['evaluation']['moving_average']['status'],
            'insufficient_history',
        )

    def test_forecast_does_not_bridge_missing_months_as_adjacent_observations(self):
        for month, amount in ((9, '150.00'), (10, '250.00')):
            self.create_entry(
                amount,
                'Food',
                created_at=timezone.make_aware(
                    datetime(2026, month, 10, 12, 0),
                    timezone.get_current_timezone(),
                ),
            )

        forecast = forecast_finances(self.dataset())

        self.assertEqual(forecast['status'], 'insufficient_history')
        self.assertEqual(forecast['missing_record_months'], 9)
        self.assertTrue(all(
            item['expenses'] is None
            for item in forecast['monthly_projections']
        ))

    def test_isolation_forest_reports_insufficient_history_without_training(self):
        self.create_entry('100.00', 'Food')

        result = detect_isolation_forest_anomalies(self.dataset())

        self.assertEqual(result['status'], 'insufficient_history')
        self.assertEqual(result['training_observations'], 0)
        self.assertEqual(result['anomalies'], [])

    def test_isolation_forest_trains_on_only_current_user_currency_history(self):
        for index in range(30):
            historical_date = timezone.make_aware(
                datetime(2026, 11, 5 + index % 20, 12, 0),
                timezone.get_current_timezone(),
            )
            self.create_entry(
                str(100 + index % 10),
                'Food',
                created_at=historical_date,
            )
        self.create_entry('50000.00', 'Food')
        for index in range(50):
            self.create_entry(
                str(500 + index),
                'Food',
                user=self.other_user,
                created_at=timezone.make_aware(
                    datetime(2026, 11, 5 + index % 20, 12, 0),
                    timezone.get_current_timezone(),
                ),
            )
        self.create_entry('90000.00', 'Food', currency='USD')

        result = detect_isolation_forest_anomalies(self.dataset())

        self.assertEqual(result['status'], 'analyzed')
        self.assertEqual(result['training_observations'], 30)
        self.assertEqual(result['training_scope'], 'one_authenticated_user_and_one_currency')
        self.assertTrue(any(
            anomaly['amount'] == Decimal('50000.00')
            for anomaly in result['anomalies']
        ))
        self.assertTrue(all(
            anomaly['currency'] == 'KES'
            and 'description' not in anomaly
            and 'user_id' not in anomaly
            for anomaly in result['anomalies']
        ))
