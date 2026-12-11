from decimal import Decimal

from .common import (
    DEFAULT_HISTORY_MONTHS,
    ZERO,
    month_entries,
    month_starts,
    transaction_totals,
    shift_month,
)


FORECAST_HORIZON_MONTHS = 3
MOVING_AVERAGE_WINDOW = 3
MINIMUM_MODEL_OBSERVATIONS = 3
HOLDOUT_MONTHS = 3
EXPONENTIAL_SMOOTHING_ALPHA = Decimal('0.5')
MONEY_QUANTUM = Decimal('0.01')


def _bounded_prediction(value):
    return max(ZERO, value).quantize(MONEY_QUANTUM)


def moving_average(values, window=MOVING_AVERAGE_WINDOW):
    if not values:
        return None
    observations = values[-window:]
    return _bounded_prediction(sum(observations, ZERO) / Decimal(len(observations)))


def exponential_smoothing(values, alpha=EXPONENTIAL_SMOOTHING_ALPHA):
    if not values:
        return None
    level = values[0]
    for observation in values[1:]:
        level = alpha * observation + (Decimal('1') - alpha) * level
    return _bounded_prediction(level)


def _evaluate(values, predictor):
    if len(values) < MINIMUM_MODEL_OBSERVATIONS:
        return {
            'mae': None,
            'rmse': None,
            'holdout_months': 0,
            'status': 'insufficient_history',
        }

    holdout_count = min(HOLDOUT_MONTHS, len(values) - 2)
    errors = []
    first_holdout_index = len(values) - holdout_count
    for index in range(first_holdout_index, len(values)):
        prediction = predictor(values[:index])
        errors.append(values[index] - prediction)

    absolute_error = sum((abs(error) for error in errors), ZERO) / Decimal(len(errors))
    mean_squared_error = sum((error * error for error in errors), ZERO) / Decimal(len(errors))
    return {
        'mae': absolute_error.quantize(MONEY_QUANTUM),
        'rmse': mean_squared_error.sqrt().quantize(MONEY_QUANTUM),
        'holdout_months': len(errors),
        'status': 'evaluated',
    }


def _series_forecast(points, forecast_months):
    values = [point['value'] for point in points]
    if not values:
        return {
            'status': 'insufficient_history',
            'observations': 0,
            'history': [],
            'baseline': None,
            'moving_average': None,
            'exponential_smoothing': None,
            'moving_average_predictions': [],
            'exponential_smoothing_predictions': [],
            'selected_method': None,
            'selection_reason': 'No completed months contain recorded transactions.',
            'predictions': [],
            'evaluation': {
                'moving_average': _evaluate([], moving_average),
                'exponential_smoothing': _evaluate([], exponential_smoothing),
            },
        }

    moving_evaluation = _evaluate(values, moving_average)
    smoothing_evaluation = _evaluate(values, exponential_smoothing)
    if len(values) < MINIMUM_MODEL_OBSERVATIONS:
        selected_method = 'last_observed_baseline'
        selected_value = _bounded_prediction(values[-1])
        status = 'baseline'
        selection_reason = (
            'Fewer than three completed months are available; the last recorded month is used as a baseline.'
        )
    else:
        evaluations = {
            'moving_average': moving_evaluation,
            'exponential_smoothing': smoothing_evaluation,
        }
        selected_method = min(
            evaluations,
            key=lambda method: (
                evaluations[method]['mae'],
                evaluations[method]['rmse'],
                method,
            ),
        )
        selected_value = (
            moving_average(values)
            if selected_method == 'moving_average'
            else exponential_smoothing(values)
        )
        status = 'model'
        selection_reason = (
            'Selected the model with the lower rolling holdout MAE on this user’s recorded monthly history.'
        )

    return {
        'status': status,
        'observations': len(values),
        'history': points,
        'baseline': _bounded_prediction(values[-1]),
        'moving_average': moving_average(values),
        'exponential_smoothing': exponential_smoothing(values),
        'moving_average_predictions': [
            {
                'month': month.strftime('%Y-%m'),
                'amount': moving_average(values),
            }
            for month in forecast_months
        ],
        'exponential_smoothing_predictions': [
            {
                'month': month.strftime('%Y-%m'),
                'amount': exponential_smoothing(values),
            }
            for month in forecast_months
        ],
        'selected_method': selected_method,
        'selection_reason': selection_reason,
        'predictions': [
            {
                'month': month.strftime('%Y-%m'),
                'amount': selected_value,
            }
            for month in forecast_months
        ],
        'evaluation': {
            'moving_average': moving_evaluation,
            'exponential_smoothing': smoothing_evaluation,
        },
    }


def _monthly_history(dataset):
    completed_months = month_starts(dataset, DEFAULT_HISTORY_MONTHS)[:-1]
    observations = []
    missing_months = 0
    latest_contiguous_history = []
    for month in completed_months:
        entries = month_entries(dataset, month)
        if not entries:
            missing_months += 1
            latest_contiguous_history = []
            continue
        totals = transaction_totals(entries)
        observation = {
            'month': month.strftime('%Y-%m'),
            'income': totals.income,
            'expenses': totals.expenses,
            'savings': totals.savings,
        }
        observations.append(observation)
        latest_contiguous_history.append(observation)
    return latest_contiguous_history, missing_months, len(observations)


def forecast_finances(dataset):
    history, missing_months, recorded_months = _monthly_history(dataset)
    forecast_months = [
        shift_month(dataset.as_of, offset)
        for offset in range(1, FORECAST_HORIZON_MONTHS + 1)
    ]
    series = {}
    for name in ('income', 'expenses', 'savings'):
        points = [
            {'month': item['month'], 'value': item[name]}
            for item in history
        ]
        series[name] = _series_forecast(points, forecast_months)

    monthly_projections = []
    for horizon_index, month in enumerate(forecast_months):
        income = series['income']['predictions'][horizon_index]['amount'] if history else None
        expenses = series['expenses']['predictions'][horizon_index]['amount'] if history else None
        savings = series['savings']['predictions'][horizon_index]['amount'] if history else None
        moving_average_expenses = (
            series['expenses']['moving_average_predictions'][horizon_index]['amount']
            if history
            else None
        )
        exponential_smoothing_expenses = (
            series['expenses']['exponential_smoothing_predictions'][horizon_index]['amount']
            if history
            else None
        )
        net_cash_flow = (
            income - expenses - savings
            if income is not None and expenses is not None and savings is not None
            else None
        )
        monthly_projections.append({
            'month': month.strftime('%Y-%m'),
            'income': income,
            'expenses': expenses,
            'expenses_moving_average': moving_average_expenses,
            'expenses_exponential_smoothing': exponential_smoothing_expenses,
            'savings': savings,
            'net_cash_flow': net_cash_flow,
        })

    total_observations = len(history)
    return {
        'status': 'available' if total_observations else 'insufficient_history',
        'forecast_horizon_months': FORECAST_HORIZON_MONTHS,
        'history_months': total_observations,
        'recorded_months_in_window': recorded_months,
        'missing_record_months': missing_months,
        'monthly_projections': monthly_projections,
        'series': series,
        'evaluation': {
            name: result['evaluation']
            for name, result in series.items()
        },
        'assumptions': [
            'Uses only this user’s recorded transactions in the selected currency.',
            'Excludes the current incomplete month from model fitting.',
            'Missing months are omitted rather than treated as zero spending or income.',
            'Moving averages and simple exponential smoothing do not know about future events or seasonality.',
            'Holdout MAE and RMSE are retrospective measures, not guarantees of future accuracy.',
            'Net cash flow is projected income minus expenses and recorded savings; no bank opening balance is available.',
        ],
    }
