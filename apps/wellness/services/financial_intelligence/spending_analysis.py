from decimal import Decimal

from .common import month_entries, month_starts, safe_percentage, transaction_totals


def analyze_spending(dataset):
    current_month = month_starts(dataset, 1)[0]
    entries = month_entries(dataset, current_month)
    totals = transaction_totals(entries)
    categories = sorted(totals.categories.items(), key=lambda item: item[1], reverse=True)
    subcategory_totals = {}
    for entry in entries:
        if entry.category in {'Income', 'Savings'}:
            continue
        subcategory = entry.subcategory.strip() or entry.category
        key = (entry.category, subcategory)
        subcategory_totals[key] = subcategory_totals.get(key, Decimal('0')) + entry.amount
    elapsed_days = max(1, dataset.as_of.day)
    daily_burn_rate = (
        (totals.expenses / Decimal(elapsed_days)).quantize(Decimal('0.01'))
        if totals.expenses
        else Decimal('0.00')
    )
    breakdown = [
        {
            'name': category,
            'amount': amount,
            'percentage': safe_percentage(amount, totals.expenses),
        }
        for category, amount in categories
    ]

    return {
        'category_breakdown': breakdown,
        'category_labels': [item['name'] for item in breakdown],
        'category_values': [float(item['amount']) for item in breakdown],
        'subcategory_breakdown': [
            {
                'category': category,
                'name': subcategory,
                'amount': amount,
            }
            for (category, subcategory), amount in sorted(
                subcategory_totals.items(),
                key=lambda item: item[1],
                reverse=True,
            )
        ],
        'daily_burn_rate': daily_burn_rate,
        'month_expenses': totals.expenses,
        'top_category': categories[0][0] if categories else None,
        'top_category_share': safe_percentage(categories[0][1], totals.expenses) if categories else Decimal('0'),
    }
