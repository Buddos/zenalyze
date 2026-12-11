from .anomaly_detection import detect_expense_anomalies
from .budget_analysis import analyze_budget
from .cash_flow_analysis import analyze_cash_flow
from .common import FinancialDataset, month_starts
from .forecasting import forecast_finances
from .isolation_forest import detect_isolation_forest_anomalies
from .recommendations import generate_recommendations
from .savings_analysis import analyze_savings
from .spending_analysis import analyze_spending
from .trend_detection import detect_financial_trends


def analyze_finances(user, currency, *, as_of=None, start_date=None, display_symbol):
    dataset = FinancialDataset.for_user(
        user,
        currency,
        as_of=as_of,
        start_date=start_date,
    )
    budget = analyze_budget(dataset)
    spending = analyze_spending(dataset)
    cash_flow = analyze_cash_flow(dataset, spending)
    trends = detect_financial_trends(dataset)
    anomalies = detect_expense_anomalies(dataset)
    isolation_forest = detect_isolation_forest_anomalies(dataset)
    forecast = forecast_finances(dataset)
    savings = analyze_savings(dataset)
    recommendations = generate_recommendations(
        budget,
        spending,
        cash_flow,
        trends,
        anomalies,
        savings,
        display_symbol,
    )
    for anomaly in isolation_forest['anomalies']:
        recommendations.append({
            'title': f'Review unusual {anomaly["category"].lower()} spending',
            'what': (
                f'A {display_symbol} {anomaly["amount"]:,.2f} {anomaly["category"].lower()} entry '
                'differs from your recorded pattern.'
            ),
            'why': 'Anomaly detection identifies unusual patterns; it does not determine fraud.',
            'action': 'Review the entry and its context if it does not look familiar.',
            'detail': 'Anomaly detection identifies unusual patterns; it does not determine fraud.',
            'icon': 'bi-exclamation-circle',
            'tone': 'warning',
        })
    current_month = month_starts(dataset, 1)[0]
    previous_month = month_starts(dataset, 2)[0]

    return {
        'month_label': dataset.as_of.strftime('%B %Y'),
        'previous_month_label': previous_month.strftime('%B %Y'),
        **budget,
        **spending,
        **cash_flow,
        **trends,
        **savings,
        'currency': dataset.currency,
        'anomalies': anomalies,
        'isolation_forest': isolation_forest,
        'forecast': forecast,
        'recommendations': recommendations,
        'recent_transactions': dataset.recent_transactions,
        'transaction_count': dataset.transaction_count,
        'month_transaction_count': cash_flow['month_transaction_count'],
        'has_current_month_entries': cash_flow['has_current_month_entries'],
        'current_month_start': current_month,
    }
