from decimal import Decimal

from .common import month_entries, month_starts, safe_percentage, transaction_totals


SAVINGS_BENCHMARK_PCT = Decimal('20')


def analyze_savings(dataset):
    current_month = month_starts(dataset, 1)[0]
    current = transaction_totals(month_entries(dataset, current_month))
    target_amount = current.income * SAVINGS_BENCHMARK_PCT / Decimal('100')
    gap = max(Decimal('0'), target_amount - current.savings)
    months_with_savings = 0
    months_with_records = 0
    for month in month_starts(dataset):
        entries = month_entries(dataset, month)
        if not entries:
            continue
        months_with_records += 1
        if transaction_totals(entries).savings > 0:
            months_with_savings += 1

    return {
        'month_savings': current.savings,
        'savings_rate': safe_percentage(current.savings, current.income),
        'savings_target_amount': target_amount,
        'savings_gap': gap,
        'savings_below_benchmark': current.income > 0 and current.savings < target_amount,
        'months_with_savings': months_with_savings,
        'months_with_records': months_with_records,
    }
