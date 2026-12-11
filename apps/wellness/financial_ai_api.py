from datetime import date, datetime, time
from decimal import Decimal

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.utils import timezone
from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import APIException, MethodNotAllowed, ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from .services.financial_intelligence.engine import analyze_finances
from .services.financial_intelligence.common import SUPPORTED_CURRENCIES, shift_month
from .services.financial_intelligence.explanations import explain_financial_analysis


CURRENCY_SYMBOLS = {'KES': 'KSh', 'USD': '$', 'EUR': '€'}
ALLOWED_PARAMETERS = frozenset({'currency', 'start_date', 'end_date'})
EXPLANATION_PARAMETERS = frozenset({'mode', 'question'})
WRITE_ENDPOINTS = frozenset({
    'budgets_analyze',
    'insights_generate',
    'monthly_report_generate',
})
MAX_RANGE_MONTHS = 6


def _json_safe(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _serialize_transaction(entry):
    return {
        'date': timezone.localtime(entry.created_at).isoformat(),
        'category': entry.category,
        'subcategory': entry.subcategory,
        'amount': str(entry.amount),
        'currency': entry.currency,
    }


def _error_code(status_code):
    return {
        401: 'not_authenticated',
        403: 'permission_denied',
        405: 'method_not_allowed',
    }.get(status_code, 'invalid_request' if status_code < 500 else 'server_error')


class FinancialAIEndpoint(APIView):
    authentication_classes = [SessionAuthentication]
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]
    renderer_classes = [JSONRenderer]

    def handle_exception(self, exc):
        response = super().handle_exception(exc)
        if response is None:
            return None

        if isinstance(exc, DjangoPermissionDenied):
            message = 'You do not have permission to access this financial data.'
        elif isinstance(exc, APIException):
            detail = exc.detail
            message = str(detail) if not isinstance(detail, (dict, list)) else detail
        else:
            message = 'The request could not be completed.'

        response.data = {
            'status': 'error',
            'error': {
                'code': _error_code(response.status_code),
                'message': _json_safe(message),
            },
        }
        return response

    def get(self, request, endpoint):
        if endpoint in WRITE_ENDPOINTS:
            raise MethodNotAllowed('GET')
        return self._handle(request, endpoint, request.query_params)

    def post(self, request, endpoint):
        if endpoint not in WRITE_ENDPOINTS:
            raise MethodNotAllowed('POST')
        if not isinstance(request.data, dict):
            raise ValidationError({'body': 'A JSON object is required.'})
        query_params = self._validate_parameter_source(request.query_params)
        body_params = self._validate_parameter_source(request.data)
        duplicate_params = set(query_params) & set(body_params)
        if duplicate_params:
            raise ValidationError({
                key: 'Provide this parameter either in the query string or body, not both.'
                for key in sorted(duplicate_params)
            })
        return self._handle(request, endpoint, {**query_params, **body_params})

    def _handle(self, request, endpoint, raw_params):
        params = self._validate_params(raw_params, endpoint)
        currency = params['currency']
        analysis = analyze_finances(
            request.user,
            currency,
            as_of=params['as_of'],
            start_date=params['data_start_date'],
            display_symbol=CURRENCY_SYMBOLS[currency],
        )
        data = self._build_response(endpoint, analysis, params)
        return Response({'status': 'success', 'data': _json_safe(data)})

    def _validate_params(self, raw_params, endpoint):
        raw_params = self._validate_parameter_source(raw_params)
        keys = set(raw_params.keys())
        allowed_parameters = ALLOWED_PARAMETERS
        if endpoint in {'insights_generate', 'monthly_report_generate'}:
            allowed_parameters |= EXPLANATION_PARAMETERS
        unknown = keys - allowed_parameters
        if unknown:
            raise ValidationError({
                key: 'This query parameter is not supported.'
                for key in sorted(unknown)
            })

        currency = str(raw_params.get('currency', 'KES')).strip().upper()
        if currency not in SUPPORTED_CURRENCIES:
            raise ValidationError({'currency': 'Choose KES, USD or EUR.'})

        today = timezone.localdate()
        start_date = self._parse_date(raw_params.get('start_date'), 'start_date')
        data_start_date = start_date
        end_date = self._parse_date(raw_params.get('end_date'), 'end_date') or today
        if start_date is None:
            local_midnight = timezone.make_aware(
                datetime.combine(end_date, time.min),
                timezone.get_current_timezone(),
            )
            start_date = shift_month(local_midnight, -(MAX_RANGE_MONTHS - 1)).date()
        if start_date > end_date:
            raise ValidationError({'start_date': 'Start date must not be after end date.'})
        if end_date > today:
            raise ValidationError({'end_date': 'End date cannot be in the future.'})
        month_span = (end_date.year - start_date.year) * 12 + end_date.month - start_date.month
        if month_span >= MAX_RANGE_MONTHS:
            raise ValidationError({
                'date_range': 'Choose a range spanning no more than six calendar months.'
            })

        current_time = timezone.localtime()
        if end_date == today:
            as_of = current_time
        else:
            as_of = timezone.make_aware(
                datetime.combine(end_date, time.max),
                timezone.get_current_timezone(),
            )
        params = {
            'currency': currency,
            'start_date': start_date,
            'data_start_date': data_start_date,
            'end_date': end_date,
            'as_of': as_of,
        }
        if endpoint == 'insights_generate':
            question = raw_params.get('question')
            mode = raw_params.get('mode')
            if question is not None and (
                not isinstance(question, str)
                or not question.strip()
                or len(question.strip()) > 500
            ):
                raise ValidationError({'question': 'Enter a question of 500 characters or fewer.'})
            if mode is None:
                mode = 'question' if question is not None else 'insights'
            if not isinstance(mode, str) or mode not in {'insights', 'question'}:
                raise ValidationError({'mode': 'Choose insights or question.'})
            if (mode == 'question') != (question is not None):
                raise ValidationError({
                    'question': 'Provide a question only when mode is question.'
                })
            params.update({'mode': mode, 'question': question})
        elif endpoint == 'monthly_report_generate':
            if raw_params.get('mode') not in (None, 'monthly_report'):
                raise ValidationError({'mode': 'Monthly report generation only supports monthly_report.'})
            if raw_params.get('question') is not None:
                raise ValidationError({'question': 'Questions are not accepted for monthly reports.'})
        return params

    @staticmethod
    def _validate_parameter_source(params):
        if hasattr(params, 'getlist'):
            duplicates = [
                key for key in params.keys()
                if len(params.getlist(key)) != 1
            ]
            if duplicates:
                raise ValidationError({
                    key: 'Provide each parameter only once.'
                    for key in duplicates
                })
        return params

    @staticmethod
    def _parse_date(value, field):
        if value in (None, ''):
            return None
        if not isinstance(value, str) or len(value) != 10:
            raise ValidationError({field: 'Use an ISO date in YYYY-MM-DD format.'})
        try:
            parsed = date.fromisoformat(value)
        except ValueError as exc:
            raise ValidationError({field: 'Enter a valid calendar date.'}) from exc
        if parsed.isoformat() != value:
            raise ValidationError({field: 'Use an ISO date in YYYY-MM-DD format.'})
        return parsed

    def _build_response(self, endpoint, analysis, params):
        currency = analysis['currency']
        period = {
            'start_date': params['start_date'],
            'end_date': params['end_date'],
        }
        summary = {
            'currency': currency,
            'month_label': analysis['month_label'],
            'has_current_month_entries': analysis['has_current_month_entries'],
            'month_transaction_count': analysis['month_transaction_count'],
            'income': analysis['month_income'],
            'expenses': analysis['month_expenses'],
            'savings': analysis['month_savings'],
            'available_after_entries': analysis['remaining'],
            'savings_rate': analysis['savings_rate'],
        }
        trends = self._period_trends(analysis, params)
        budgets = {
            'currency': currency,
            'month_label': analysis['month_label'],
            'basis': 'illustrative_50_30_20_benchmarks',
            'budget_rules': analysis['budget_rules'],
            'needs_total': analysis['needs_total'],
            'needs_pct': analysis['needs_pct'],
            'wants_total': analysis['wants_total'],
            'wants_pct': analysis['wants_pct'],
            'unclassified_expenses': analysis['unclassified_expenses'],
            'has_income_for_budget': analysis['has_income_for_budget'],
        }
        spending = {
            'currency': currency,
            'period': period,
            'month_expenses': analysis['month_expenses'],
            'daily_burn_rate': analysis['daily_burn_rate'],
            'category_breakdown': analysis['category_breakdown'],
            'subcategory_breakdown': analysis['subcategory_breakdown'],
            'top_category': analysis['top_category'],
            'top_category_share': analysis['top_category_share'],
        }
        comparison = {
            'currency': currency,
            'current_period': {
                'month': analysis['month_label'],
                'has_entries': analysis['has_current_month_entries'],
                'income': analysis['month_income'],
                'expenses': analysis['month_expenses'],
                'savings': analysis['month_savings'],
            },
            'previous_period': {
                'month': analysis['previous_month_label'],
                'has_entries': analysis['has_previous_month_entries'],
                'income': analysis['previous_income'],
                'expenses': analysis['previous_expenses'],
                'savings': analysis['previous_savings'],
            },
            'expense_change_pct': analysis['expense_change'],
            'income_change_pct': self._percentage_change(
                analysis['previous_income'],
                analysis['month_income'],
            ),
            'savings_change_pct': self._percentage_change(
                analysis['previous_savings'],
                analysis['month_savings'],
            ),
        }
        forecast = {
            'currency': currency,
            'as_of': params['as_of'],
            'daily_expense_pace': analysis['daily_burn_rate'],
            'projected_month_expenses': analysis['projected_month_expenses'],
            'estimated_month_end_balance': analysis['estimated_month_end_balance'],
            'statistical_projection': analysis['forecast'],
            'assumptions': [
                'Recorded income and savings remain unchanged.',
                'Expenses continue at the recorded daily pace.',
                'This estimate is not a guaranteed outcome.',
            ],
        }
        recommendation_data = {
            'currency': currency,
            'recommendations': analysis['recommendations'],
        }
        insights_data = {
            **recommendation_data,
            'anomalies': {
                'historical_category_pace': analysis['anomalies'],
                'isolation_forest': analysis['isolation_forest'],
            },
            'basis': 'Rule-based analysis of the authenticated user’s recorded transactions.',
        }
        explanation = None

        if endpoint in {'overview', 'insights'}:
            explanation = explain_financial_analysis(
                analysis,
                mode='insights',
                provider=False,
            )
        elif endpoint == 'insights_generate':
            explanation = explain_financial_analysis(
                analysis,
                mode=params['mode'],
                question=params.get('question'),
            )
        elif endpoint in {'monthly_report', 'monthly_report_generate'}:
            explanation = explain_financial_analysis(
                analysis,
                mode='monthly_report',
                provider=False if endpoint == 'monthly_report' else None,
            )
            report = {
                'currency': currency,
                'period': period,
                'summary': summary,
                'explanation': explanation,
                'basis': 'Verified calculations from the authenticated user’s recorded transactions.',
            }
            return report

        if endpoint == 'overview':
            return {
                'currency': currency,
                'period': period,
                'summary': summary,
                'budgets': budgets,
                'spending': spending,
                'cash_flow': comparison,
                'trends': trends,
                'forecast': forecast,
                'anomalies': analysis['anomalies'],
                'isolation_forest': analysis['isolation_forest'],
                'recommendations': analysis['recommendations'],
                'financial_explanation': explanation,
                'recent_transactions': [
                    _serialize_transaction(entry)
                    for entry in analysis['recent_transactions']
                ],
            }
        if endpoint == 'summary':
            return summary
        if endpoint == 'trends':
            return trends
        if endpoint in {'budgets', 'budgets_analyze'}:
            return budgets
        if endpoint == 'spending_analysis':
            return spending
        if endpoint == 'spending_comparison':
            return comparison
        if endpoint == 'spending_anomalies':
            return {
                'currency': currency,
                'anomalies': {
                    'historical_category_pace': analysis['anomalies'],
                    'isolation_forest': analysis['isolation_forest'],
                },
                'minimum_history_months': 3,
            }
        if endpoint == 'forecast':
            return forecast
        if endpoint in {'insights', 'insights_generate'}:
            return {**insights_data, 'explanation': explanation}
        if endpoint == 'recommendations':
            return recommendation_data
        raise ValidationError({'endpoint': 'Unknown financial analysis endpoint.'})

    @staticmethod
    def _percentage_change(previous, current):
        if previous <= Decimal('0'):
            return None
        return (current - previous) / previous * Decimal('100')

    @staticmethod
    def _period_trends(analysis, params):
        start_month = params['start_date'].replace(day=1)
        end_month = params['end_date'].replace(day=1)
        trend_by_month = {
            (item['year'], datetime.strptime(item['label'], '%b').month): item
            for item in analysis['trend']
        }
        selected = [
            item
            for (year, month), item in trend_by_month.items()
            if (year, month) >= (start_month.year, start_month.month)
            and (year, month) <= (end_month.year, end_month.month)
        ]
        return {
            'currency': analysis['currency'],
            'period': {
                'start_date': params['start_date'],
                'end_date': params['end_date'],
            },
            'months': selected,
            'expense_direction': analysis['expense_direction'],
            'expense_trend_change_pct': analysis['expense_trend_change_pct'],
            'expense_trend_months': analysis['expense_trend_months'],
        }
