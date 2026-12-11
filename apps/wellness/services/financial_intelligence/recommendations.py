from decimal import Decimal


def _recommendation(title, what, why, action, icon, tone):
    return {
        'title': title,
        'what': what,
        'why': why,
        'action': action,
        'detail': f'{what} {why}',
        'icon': icon,
        'tone': tone,
    }


def generate_recommendations(budget, spending, cash_flow, trends, anomalies, savings, display_symbol):
    recommendations = []
    if not cash_flow['has_current_month_entries']:
        return [_recommendation(
            'Start with a clear picture',
            'There are no financial entries recorded this month.',
            'Without current entries, this page cannot assess this month’s spending or cash flow.',
            'Record income, expenses, and savings when you are ready.',
            'bi-journal-plus',
            'primary',
        )]

    if cash_flow['month_income'] <= 0:
        recommendations.append(_recommendation(
            'Add income for context',
            'No positive income is recorded this month.',
            'Income helps calculate savings and compare spending with your available resources.',
            'Add any income you want included in your overview.',
            'bi-cash-coin',
            'primary',
        ))
    elif savings['savings_below_benchmark']:
        recommendations.append(_recommendation(
            'Review your savings pace',
            f'Recorded savings are {savings["savings_rate"]:.0f}% of this month’s income.',
            f'That is below the illustrative 20% benchmark by {display_symbol} {savings["savings_gap"]:,.2f}.',
            'Consider a savings amount that fits your current needs and obligations.',
            'bi-piggy-bank',
            'warning',
        ))
    else:
        recommendations.append(_recommendation(
            'Keep tracking your savings',
            f'Recorded savings are {savings["savings_rate"]:.0f}% of this month’s income.',
            'Consistent records make month-to-month comparisons more useful.',
            'Continue recording savings entries if you want them reflected here.',
            'bi-piggy-bank',
            'success',
        ))

    if cash_flow['remaining'] < 0:
        recommendations.append(_recommendation(
            'Review this month’s cash flow',
            'Recorded expenses and savings are greater than recorded income.',
            f'The difference is {display_symbol} {abs(cash_flow["remaining"]):,.2f}.',
            'Check that entries are complete and categorized correctly before drawing conclusions.',
            'bi-exclamation-triangle',
            'danger',
        ))
    elif spending['top_category'] and spending['top_category_share'] >= Decimal('40'):
        category = spending['top_category']
        share = spending['top_category_share']
        recommendations.append(_recommendation(
            f'Review spending on {category.lower()}',
            f'{category} accounts for {share:.0f}% of recorded expenses.',
            'A large share in one category can make your monthly spending less flexible.',
            'Review recent entries and consider whether a practical limit would help.',
            'bi-pie-chart',
            'info',
        ))

    expense_change = cash_flow['expense_change']
    if expense_change is not None and expense_change > Decimal('15'):
        recommendations.append(_recommendation(
            'Spending is up from last month',
            f'Recorded expenses are {expense_change:.0f}% higher than last month.',
            'This comparison includes only transactions recorded in each month.',
            'Compare recent transactions to identify what changed.',
            'bi-graph-up-arrow',
            'warning',
        ))
    elif expense_change is not None and expense_change < Decimal('-10'):
        recommendations.append(_recommendation(
            'Recorded expenses are down',
            f'Expenses are {abs(expense_change):.0f}% lower than last month.',
            'This comparison includes only transactions recorded in each month.',
            'Keep tracking to see whether the change continues.',
            'bi-graph-down-arrow',
            'success',
        ))

    if budget['has_income_for_budget']:
        if budget['needs_pct'] > Decimal('55'):
            recommendations.append(_recommendation(
                'Essentials are above the benchmark',
                f'Needs categories account for {budget["needs_pct"]:.0f}% of recorded income.',
                'The 50% needs share is a general budgeting benchmark, not a personalized limit.',
                'Review essential expenses for changes that are practical for you.',
                'bi-house-exclamation',
                'warning',
            ))
        if budget['wants_pct'] > Decimal('30'):
            recommendations.append(_recommendation(
                'Discretionary spending is above the benchmark',
                f'Wants categories account for {budget["wants_pct"]:.0f}% of recorded income.',
                'The 30% wants share is a general budgeting benchmark, not a saved budget.',
                'Review discretionary spending if you want to adjust your monthly plan.',
                'bi-bag-dash',
                'warning',
            ))

    if cash_flow['projected_month_expenses'] > cash_flow['month_income'] > 0:
        recommendations.append(_recommendation(
            'Spending pace may exceed recorded income',
            f'At the current daily pace, expenses could reach {display_symbol} {cash_flow["projected_month_expenses"]:,.2f}.',
            'This projection assumes the recorded daily expense pace continues through month-end.',
            'Treat this as an estimate and review upcoming expenses and income entries.',
            'bi-speedometer2',
            'danger',
        ))

    if trends['expense_direction'] == 'increasing':
        recommendations.append(_recommendation(
            'Recorded expenses have risen',
            'Expenses increased in each of the latest three recorded months.',
            'The comparison uses recorded months and may not reflect unrecorded transactions.',
            'Compare categories across those months to see what changed.',
            'bi-graph-up-arrow',
            'warning',
        ))
    elif trends['expense_direction'] == 'decreasing':
        recommendations.append(_recommendation(
            'Recorded expenses have declined',
            'Expenses decreased in each of the latest three recorded months.',
            'The comparison uses recorded months and may not reflect unrecorded transactions.',
            'Keep tracking to see whether this pattern continues.',
            'bi-graph-down-arrow',
            'success',
        ))

    for anomaly in anomalies:
        recommendations.append(_recommendation(
            f'Review {anomaly["category"].lower()} spending',
            f'This month’s recorded amount is {anomaly["multiple"]:.1f}× its estimated pace from prior recorded months.',
            f'The estimate uses {anomaly["baseline_months"]} prior months and is a prompt to review, not a fraud finding.',
            'Check the category and transactions for context or recording errors.',
            'bi-exclamation-circle',
            'warning',
        ))

    return recommendations
