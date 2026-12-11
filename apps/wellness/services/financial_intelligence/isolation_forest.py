import math
from decimal import Decimal

from sklearn.ensemble import IsolationForest

from .common import month_starts


MINIMUM_TRAINING_EXPENSES = 30
MINIMUM_UNIQUE_AMOUNTS = 5
MAX_TRAINING_EXPENSES = 5000
MODEL_RANDOM_STATE = 23


def detect_isolation_forest_anomalies(dataset):
    current_month = month_starts(dataset, 1)[0].date()
    historical_expenses = [
        entry
        for entry in dataset.entries
        if entry.category not in {'Income', 'Savings'}
        and entry.amount > 0
        and entry.created_at.astimezone(dataset.as_of.tzinfo).date().replace(day=1) < current_month
    ]
    current_expenses = [
        entry
        for entry in dataset.entries
        if entry.category not in {'Income', 'Savings'}
        and entry.amount > 0
        and entry.created_at.astimezone(dataset.as_of.tzinfo).date().replace(day=1) == current_month
    ]

    available_historical_expenses = len(historical_expenses)
    if available_historical_expenses < MINIMUM_TRAINING_EXPENSES:
        return {
            'status': 'insufficient_history',
            'method': 'isolation_forest',
            'training_observations': available_historical_expenses,
            'available_historical_expenses': available_historical_expenses,
            'minimum_training_observations': MINIMUM_TRAINING_EXPENSES,
            'anomalies': [],
        }
    historical_expenses = historical_expenses[-MAX_TRAINING_EXPENSES:]
    if len({entry.amount for entry in historical_expenses}) < MINIMUM_UNIQUE_AMOUNTS:
        return {
            'status': 'insufficient_variation',
            'method': 'isolation_forest',
            'training_observations': len(historical_expenses),
            'available_historical_expenses': available_historical_expenses,
            'minimum_training_observations': MINIMUM_TRAINING_EXPENSES,
            'anomalies': [],
        }
    if not current_expenses:
        return {
            'status': 'no_current_expenses',
            'method': 'isolation_forest',
            'training_observations': len(historical_expenses),
            'available_historical_expenses': available_historical_expenses,
            'minimum_training_observations': MINIMUM_TRAINING_EXPENSES,
            'anomalies': [],
        }

    categories = sorted({entry.category for entry in historical_expenses})

    def features(entry):
        category_features = [
            1.0 if entry.category == category else 0.0
            for category in categories
        ]
        return [math.log1p(float(entry.amount)), *category_features]

    model = IsolationForest(
        n_estimators=100,
        contamination='auto',
        random_state=MODEL_RANDOM_STATE,
        n_jobs=1,
    )
    model.fit([features(entry) for entry in historical_expenses])
    predictions = model.predict([features(entry) for entry in current_expenses])
    scores = model.decision_function([features(entry) for entry in current_expenses])

    anomalies = []
    for entry, prediction, score in zip(current_expenses, predictions, scores):
        if prediction != -1:
            continue
        anomalies.append({
            'date': entry.created_at.astimezone(dataset.as_of.tzinfo).isoformat(),
            'category': entry.category,
            'amount': entry.amount,
            'currency': dataset.currency,
            'anomaly_score': Decimal(str(score)).quantize(Decimal('0.000001')),
        })

    return {
        'status': 'analyzed',
        'method': 'isolation_forest',
        'training_observations': len(historical_expenses),
        'available_historical_expenses': available_historical_expenses,
        'minimum_training_observations': MINIMUM_TRAINING_EXPENSES,
        'training_scope': 'one_authenticated_user_and_one_currency',
        'anomalies': anomalies,
        'explanation': 'Flags transactions that differ from this user’s own recorded expense patterns. These are review prompts, not fraud findings.',
    }
