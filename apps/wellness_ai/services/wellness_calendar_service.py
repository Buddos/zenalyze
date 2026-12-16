import calendar
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils import timezone

from apps.wellness.models import (
    DailyMotivation,
    JournalEntry,
    MoodEntry,
    UserExerciseSession,
    WellnessGoalProgressSnapshot,
)


_ACTIVITY_LABELS = (
    'Mood check-ins',
    'Journal entries',
    'Completed practices',
    'Goal progress updates',
    'Goal completion updates',
    'Completed daily activities',
)


def _date_for_timestamp(value: datetime) -> date:
    return timezone.localtime(value).date() if timezone.is_aware(value) else value.date()


def _previous_month(month: date) -> date | None:
    if month == date.min.replace(day=1):
        return None
    return (month - timedelta(days=1)).replace(day=1)


def _next_month(month: date) -> date:
    next_month_day = month.replace(day=28) + timedelta(days=4)
    return next_month_day.replace(day=1)


def get_wellness_calendar(
    user: AbstractBaseUser,
    *,
    month: date,
    selected_date: date | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Return user-scoped daily activity counts without record content or ratings."""
    if not getattr(user, 'is_authenticated', False):
        raise PermissionError('An authenticated user is required for the wellness calendar.')
    if not isinstance(month, date) or isinstance(month, datetime) or month.day != 1:
        raise ValueError('month must be the first day of a month.')
    if selected_date is not None and (
        not isinstance(selected_date, date) or isinstance(selected_date, datetime)
    ):
        raise ValueError('selected_date must be a date.')

    today = today or timezone.localdate()
    current_month = today.replace(day=1)
    if month > current_month:
        raise ValueError('Future months are not available in the wellness calendar.')
    month_end = date(month.year, month.month, calendar.monthrange(month.year, month.month)[1])
    if selected_date is not None and (
        selected_date < month
        or selected_date > month_end
        or selected_date > today
    ):
        raise ValueError('selected_date must be within the selected month and not in the future.')

    activity_by_day: dict[date, Counter[str]] = defaultdict(Counter)

    def add_dates(values, label: str) -> None:
        for value in values:
            activity_date = _date_for_timestamp(value)
            if month <= activity_date <= month_end and activity_date <= today:
                activity_by_day[activity_date][label] += 1

    created_date_range = {'created_at__date__range': (month, month_end)}
    add_dates(
        MoodEntry.objects.filter(
            user=user,
            **created_date_range,
        ).values_list('created_at', flat=True),
        'Mood check-ins',
    )
    add_dates(
        JournalEntry.objects.filter(
            user=user,
            **created_date_range,
        ).values_list('created_at', flat=True),
        'Journal entries',
    )
    add_dates(
        UserExerciseSession.objects.filter(
            user=user,
            completed=True,
            started_at__date__range=(month, month_end),
        ).values_list('started_at', flat=True),
        'Completed practices',
    )
    goal_snapshots = WellnessGoalProgressSnapshot.objects.filter(
        goal__user=user,
        recorded_at__date__range=(month, month_end),
    )
    add_dates(
        goal_snapshots.filter(is_completed=False).values_list('recorded_at', flat=True),
        'Goal progress updates',
    )
    add_dates(
        goal_snapshots.filter(is_completed=True).values_list('recorded_at', flat=True),
        'Goal completion updates',
    )
    add_dates(
        DailyMotivation.objects.filter(
            user=user,
            is_completed=True,
            completed_at__date__range=(month, month_end),
        ).values_list('completed_at', flat=True),
        'Completed daily activities',
    )

    weeks = []
    for week in calendar.Calendar(firstweekday=0).monthdayscalendar(month.year, month.month):
        week_cells = []
        for day_number in week:
            if day_number == 0:
                week_cells.append(None)
                continue
            current_date = date(month.year, month.month, day_number)
            counts = activity_by_day[current_date]
            daily_activities = [
                {'label': label, 'count': counts[label]}
                for label in _ACTIVITY_LABELS
                if counts[label]
            ]
            week_cells.append({
                'date': current_date.isoformat(),
                'day_number': day_number,
                'is_future': current_date > today,
                'is_selected': current_date == selected_date,
                'activity_count': sum(item['count'] for item in daily_activities),
                'activities': daily_activities,
            })
        weeks.append(week_cells)

    selected_activities = (
        [
            {'label': label, 'count': activity_by_day[selected_date][label]}
            for label in _ACTIVITY_LABELS
            if activity_by_day[selected_date][label]
        ]
        if selected_date is not None
        else []
    )
    previous_month = _previous_month(month)

    return {
        'month': month,
        'month_label': month.strftime('%B %Y'),
        'month_value': month.strftime('%Y-%m'),
        'previous_month_value': (
            previous_month.strftime('%Y-%m') if previous_month is not None else None
        ),
        'next_month_value': (
            _next_month(month).strftime('%Y-%m')
            if month < current_month
            else None
        ),
        'weekdays': ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'),
        'weeks': weeks,
        'selected_date': selected_date,
        'selected_activities': selected_activities,
    }
