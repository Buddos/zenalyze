from decimal import Decimal

from .common import month_entries, month_starts, transaction_totals


def detect_financial_trends(dataset):
    months = month_starts(dataset)
    monthly_totals = []
    for month in months:
        entries = month_entries(dataset, month)
        totals = transaction_totals(entries)
        monthly_totals.append({
            'label': month.strftime('%b'),
            'year': month.year,
            'income': float(totals.income),
            'expenses': float(totals.expenses),
            'savings': float(totals.savings),
            'has_records': bool(entries),
        })

    completed_months = [
        (month, transaction_totals(month_entries(dataset, month)).expenses)
        for month in months[:-1]
        if month_entries(dataset, month)
    ]
    recorded_expense_months = [
        amount for _, amount in completed_months
        if amount > 0
    ]
    direction = 'insufficient_history'
    change_pct = None
    if len(recorded_expense_months) >= 3:
        first, middle, latest = recorded_expense_months[-3:]
        if first < middle < latest:
            direction = 'increasing'
        elif first > middle > latest:
            direction = 'decreasing'
        else:
            direction = 'variable'
        change_pct = (
            (latest - first) / first * Decimal('100')
            if first > 0
            else None
        )

    return {
        'trend': monthly_totals,
        'trend_labels': [item['label'] for item in monthly_totals],
        'trend_income': [item['income'] for item in monthly_totals],
        'trend_expenses': [item['expenses'] for item in monthly_totals],
        'trend_savings': [item['savings'] for item in monthly_totals],
        'expense_direction': direction,
        'expense_trend_change_pct': change_pct,
        'expense_trend_months': len(recorded_expense_months),
    }
