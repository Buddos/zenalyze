from decimal import Decimal

from .common import days_in_month, median_decimal, month_entries, month_starts, transaction_totals


MINIMUM_BASELINE_MONTHS = 3
ANOMALY_MULTIPLE = Decimal('2')


def detect_expense_anomalies(dataset):
    current_month = month_starts(dataset, 1)[0]
    current_totals = transaction_totals(month_entries(dataset, current_month))
    historical_months = month_starts(dataset, MINIMUM_BASELINE_MONTHS + 1)[:-1]
    historical_entries = [month_entries(dataset, month) for month in historical_months]
    observed_months = [
        (month, entries)
        for month, entries in zip(historical_months, historical_entries)
        if entries
    ]
    if len(observed_months) < MINIMUM_BASELINE_MONTHS:
        return []

    anomalies = []
    for category, current_amount in current_totals.categories.items():
        daily_baselines = []
        for month, entries in observed_months:
            month_total = transaction_totals(entries)
            category_amount = month_total.categories.get(category, Decimal('0'))
            daily_baselines.append(category_amount / Decimal(days_in_month(month)))

        expected_month_to_date = (
            median_decimal(daily_baselines) * Decimal(dataset.as_of.day)
        )
        if expected_month_to_date <= 0 or current_amount < expected_month_to_date * ANOMALY_MULTIPLE:
            continue

        anomalies.append({
            'category': category,
            'current_amount': current_amount,
            'expected_amount': expected_month_to_date.quantize(Decimal('0.01')),
            'multiple': (current_amount / expected_month_to_date).quantize(Decimal('0.01')),
            'baseline_months': len(observed_months),
        })

    return sorted(anomalies, key=lambda item: item['multiple'], reverse=True)
