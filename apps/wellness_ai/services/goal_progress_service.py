from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.db import transaction
from django.utils import timezone

from apps.wellness.models import WellnessGoal, WellnessGoalProgressSnapshot


def _validated_date(value: date | None, field_name: str) -> date | None:
    if value is None:
        return value
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError(f'{field_name} must be a date.')
    return value


def _progress_percent(current_value: int, target_value: int, is_completed: bool) -> int:
    if is_completed:
        return 100
    if target_value <= 0:
        return 0
    return min(100, max(0, int(round(current_value / target_value * 100))))


@transaction.atomic
def record_goal_progress(goal: WellnessGoal) -> WellnessGoalProgressSnapshot:
    """Persist a snapshot only when the goal's progress state has changed."""
    snapshot = WellnessGoalProgressSnapshot.objects.filter(
        goal=goal,
    ).order_by('-recorded_at', '-pk').first()
    if (
        snapshot is not None
        and snapshot.current_value == goal.current_value
        and snapshot.target_value == goal.target_value
        and snapshot.is_completed == goal.is_completed
    ):
        return snapshot
    return WellnessGoalProgressSnapshot.objects.create(
        goal=goal,
        current_value=goal.current_value,
        target_value=goal.target_value,
        is_completed=goal.is_completed,
    )


def get_goal_progress_summary(
    user: AbstractBaseUser,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[str, Any]:
    """Return private, title-free goal progress and snapshots for one user."""
    if not getattr(user, 'is_authenticated', False):
        raise PermissionError('An authenticated user is required for goal progress.')
    start_date = _validated_date(start_date, 'start_date')
    end_date = _validated_date(end_date, 'end_date')
    today = timezone.localdate()
    end_date = end_date or today
    start_date = start_date or end_date - timedelta(days=29)
    if start_date > end_date:
        raise ValueError('start_date must be on or before end_date.')

    goals = list(
        WellnessGoal.objects.filter(user=user).values(
            'id',
            'current_value',
            'target_value',
            'is_completed',
            'target_date',
        )
    )
    total = len(goals)
    completed = sum(goal['is_completed'] for goal in goals)
    progress_values = [
        _progress_percent(
            goal['current_value'],
            goal['target_value'],
            goal['is_completed'],
        )
        for goal in goals
    ]
    overdue = sum(
        not goal['is_completed']
        and goal['target_date'] is not None
        and goal['target_date'] < today
        for goal in goals
    )
    due_soon_end = today + timedelta(days=7)
    due_soon = sum(
        not goal['is_completed']
        and goal['target_date'] is not None
        and today <= goal['target_date'] <= due_soon_end
        for goal in goals
    )

    snapshots = list(
        WellnessGoalProgressSnapshot.objects.filter(
            goal__user=user,
            recorded_at__date__range=(start_date, end_date),
        ).values(
            'goal_id',
            'current_value',
            'target_value',
            'is_completed',
            'recorded_at',
        )
    )
    history_by_day: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for snapshot in snapshots:
        recorded_at = snapshot['recorded_at']
        recorded_date = (
            timezone.localtime(recorded_at).date()
            if timezone.is_aware(recorded_at)
            else recorded_at.date()
        )
        history_by_day[recorded_date].append(snapshot)

    progress_history = []
    for recorded_date, day_snapshots in sorted(history_by_day.items()):
        progresses = [
            _progress_percent(
                item['current_value'],
                item['target_value'],
                item['is_completed'],
            )
            for item in day_snapshots
        ]
        progress_history.append({
            'date': recorded_date.isoformat(),
            'goal_update_count': len(day_snapshots),
            'completed_goal_state_count': sum(
                item['is_completed'] for item in day_snapshots
            ),
            'average_updated_goal_progress_percent': round(
                sum(progresses) / len(progresses)
            ),
        })

    goals_with_snapshots = set(
        WellnessGoalProgressSnapshot.objects.filter(
            goal__user=user,
        ).values_list('goal_id', flat=True).distinct()
    )
    if not total:
        sufficiency_level = 'insufficient'
    elif not snapshots:
        sufficiency_level = 'limited'
    elif len(snapshots) < 3:
        sufficiency_level = 'developing'
    else:
        sufficiency_level = 'adequate'

    return {
        'period': {
            'start_date': start_date.isoformat(),
            'end_date': end_date.isoformat(),
            'days': (end_date - start_date).days + 1,
        },
        'summary': {
            'total': total,
            'completed': completed,
            'active': total - completed,
            'average_progress': (
                round(sum(progress_values) / total) if total else 0
            ),
        },
        'due_soon_count': due_soon,
        'overdue_count': overdue,
        'progress_history': progress_history,
        'goal_update_count': len(snapshots),
        'goals_with_history': len(goals_with_snapshots),
        'goals_without_history': total - len(goals_with_snapshots),
        'data_sufficiency': {
            'level': sufficiency_level,
            'goal_count': total,
            'snapshot_count_in_period': len(snapshots),
        },
        'limitations': [
            'Goal titles, descriptions, categories, and personal notes are not included in this summary.',
            'Progress history starts when a goal is created or its progress changes after tracking is enabled; older values cannot be reconstructed.',
            'Due dates are reminders for the user and are not an assessment of wellbeing.',
        ],
    }
