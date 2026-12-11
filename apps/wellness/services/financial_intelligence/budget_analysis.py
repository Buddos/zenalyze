from decimal import Decimal

from .common import month_entries, month_starts, safe_percentage, transaction_totals


NEEDS_CATEGORIES = frozenset({'Housing', 'Food', 'Transportation', 'Health'})
WANTS_CATEGORIES = frozenset({'Entertainment', 'Other'})


def analyze_budget(dataset):
    current_month = month_starts(dataset, 1)[0]
    totals = transaction_totals(month_entries(dataset, current_month))
    needs = sum(
        (amount for category, amount in totals.categories.items() if category in NEEDS_CATEGORIES),
        Decimal('0'),
    )
    wants = sum(
        (amount for category, amount in totals.categories.items() if category in WANTS_CATEGORIES),
        Decimal('0'),
    )
    needs_pct = safe_percentage(needs, totals.income)
    wants_pct = safe_percentage(wants, totals.income)
    savings_pct = safe_percentage(totals.savings, totals.income)
    benchmark_rules = (
        ('Needs (50% target)', needs, needs_pct, 50, '#0ea5e9'),
        ('Wants (30% target)', wants, wants_pct, 30, '#f59e0b'),
        ('Savings (20% target)', totals.savings, savings_pct, 20, '#10b981'),
    )

    return {
        'budget_rules': [
            {
                'label': label,
                'amount': amount,
                'actual_pct': min(max(float(actual_pct), 0.0), 100.0),
                'raw_pct': actual_pct,
                'target_pct': target_pct,
                'bar_color': color,
            }
            for label, amount, actual_pct, target_pct, color in benchmark_rules
        ],
        'needs_total': needs,
        'needs_pct': needs_pct,
        'wants_total': wants,
        'wants_pct': wants_pct,
        'unclassified_expenses': totals.expenses - needs - wants,
        'has_income_for_budget': totals.income > 0,
    }
