from decimal import Decimal

from .common import days_in_month, month_entries, month_starts, transaction_totals


def analyze_cash_flow(dataset, spending):
    previous_month, current_month = month_starts(dataset, 2)
    current_entries = month_entries(dataset, current_month)
    previous_entries = month_entries(dataset, previous_month)
    current = transaction_totals(current_entries)
    previous = transaction_totals(previous_entries)
    expense_change = (
        (current.expenses - previous.expenses) / previous.expenses * Decimal('100')
        if previous.expenses > 0
        else None
    )
    month_days = days_in_month(dataset.as_of)
    projected_expenses = (
        spending['daily_burn_rate'] * Decimal(month_days)
    ).quantize(Decimal('0.01'))

    return {
        'month_income': current.income,
        'month_expenses': current.expenses,
        'month_savings': current.savings,
        'remaining': current.income - current.expenses - current.savings,
        'previous_income': previous.income,
        'previous_expenses': previous.expenses,
        'previous_savings': previous.savings,
        'has_previous_month_entries': bool(previous_entries),
        'expense_change': expense_change,
        'projected_month_expenses': projected_expenses,
        'estimated_month_end_balance': current.income - current.savings - projected_expenses,
        'month_transaction_count': len(current_entries),
        'has_current_month_entries': bool(current_entries),
    }
