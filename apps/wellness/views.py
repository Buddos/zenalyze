from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST
from datetime import date, datetime, timedelta
from collections import Counter, defaultdict
import json
import random

from .models import (
    MoodEntry, JournalEntry, Exercise, UserExerciseSession,
    DailyMotivation, RelationshipEntry, WellnessGoal,
    WellnessRecommendationFeedback,
)
from django.core.paginator import Paginator
from apps.quotes.models import Quote, QuoteUserInteraction
from apps.accounts.models import User, UserActivityLog
from apps.wellness_ai.services.recommendation_service import get_personalized_recommendations
from apps.wellness_ai.services.goal_progress_service import (
    get_goal_progress_summary,
    record_goal_progress,
)
from apps.wellness_ai.services.wellness_calendar_service import get_wellness_calendar
from apps.wellness_ai.services.support_service import get_professional_support_summary
from apps.wellness_ai.services.report_service import build_wellness_report
from apps.administration.platform_settings import get_platform_settings


def _pick_random_obj(cache_key, queryset, ttl=300):
    ids = cache.get(cache_key)
    if not ids:
        ids = list(queryset.values_list('id', flat=True))
        if ids:
            cache.set(cache_key, ids, ttl)
    if not ids:
        return None
    obj = queryset.filter(id=random.choice(ids)).first()
    if obj is None:
        cache.delete(cache_key)
        ids = list(queryset.values_list('id', flat=True))
        if ids:
            cache.set(cache_key, ids, ttl)
            return queryset.filter(id=random.choice(ids)).first()
    return obj


def _get_random_active_quote():
    return _pick_random_obj('active_quote_ids_v1', Quote.objects.filter(is_active=True), 300)


def _get_or_create_today_motivation(user):
    """Return today's DailyMotivation for the user, creating one if needed."""
    today = timezone.localdate()
    latest = DailyMotivation.objects.filter(user=user).order_by('-created_at').first()
    if latest and timezone.localtime(latest.created_at).date() == today:
        return latest

    default_type = get_platform_settings()['default_motivation']
    pool_mot = _pick_random_obj(
        f'pool_motivation_ids_v2_{default_type}',
        DailyMotivation.objects.filter(user=None, motivation_type=default_type),
        300,
    )
    if pool_mot:
        return DailyMotivation.objects.create(
            user=user,
            text=pool_mot.text,
            motivation_type=pool_mot.motivation_type,
        )

    fallback_quote = _get_random_active_quote() if default_type == 'affirmation' else None
    if fallback_quote:
        return DailyMotivation.objects.create(
            user=user,
            text=f"{fallback_quote.quote_text} — {fallback_quote.author}",
            motivation_type='affirmation',
        )

    return DailyMotivation.objects.create(
        user=user,
        text={
            'affirmation': 'Take one gentle breath at a time. Small steady steps create lasting calm.',
            'mindfulness': 'Pause and notice one thing you can see, hear, and feel in this moment.',
            'tip': 'Try taking a short, comfortable break between tasks today.',
        }[default_type],
        motivation_type=default_type,
    )


def _clamp_int(raw_value, default, min_val, max_val):
    try:
        val = int(raw_value)
    except (TypeError, ValueError):
        return default
    return max(min_val, min(max_val, val))


def _sync_mood_streak(user):
    """Compute consecutive daily mood check-in streak and persist it on User."""
    timestamps = MoodEntry.objects.filter(user=user).values_list('created_at', flat=True)
    logged_dates = {timezone.localtime(dt).date() for dt in timestamps}
    today = timezone.localdate()

    streak = 0
    if today in logged_dates:
        cursor = today
    elif (today - timedelta(days=1)) in logged_dates:
        cursor = today - timedelta(days=1)
    else:
        cursor = None

    while cursor is not None and cursor in logged_dates:
        streak += 1
        cursor -= timedelta(days=1)

    if user.streak_days != streak:
        user.streak_days = streak
        user.save(update_fields=['streak_days'])

    week_days = []
    for offset in range(6, -1, -1):
        d = today - timedelta(days=offset)
        week_days.append({
            'label': d.strftime('%a'),
            'day_num': d.strftime('%d'),
            'logged': d in logged_dates,
            'is_today': d == today,
        })

    return streak, (today in logged_dates), week_days


def _build_user_activities(user, limit=40):
    """Build unified activity stream across moods, journals, practices, and relationships."""
    items = []
    for m in MoodEntry.objects.filter(user=user)[:limit]:
        items.append({
            'type': 'mood',
            'title': f"Mood Check-in: {m.mood_score}/10 • {m.primary_emotion or 'Check-in'}",
            'description': (
                f"Stress {m.stress_level}/10 • Energy {m.energy_level}/10"
                + (f" — {m.journal_entry[:120]}" if m.journal_entry else "")
            ),
            'created_at': m.created_at,
            'mood_entry': m,
        })
    for j in JournalEntry.objects.filter(user=user)[:limit]:
        items.append({
            'type': 'journal',
            'title': f"Journal: {j.title or 'Reflection'}",
            'description': (j.content[:140] + '...') if len(j.content) > 140 else j.content,
            'created_at': j.created_at,
        })
    for s in UserExerciseSession.objects.filter(user=user).select_related('exercise')[:limit]:
        items.append({
            'type': 'exercise',
            'title': f"Practice: {s.exercise.title}",
            'description': f"{s.duration_minutes} min • {'Completed' if s.completed else 'In progress'}",
            'created_at': s.created_at,
        })
    for r in RelationshipEntry.objects.filter(user=user)[:limit]:
        items.append({
            'type': 'relationship',
            'title': f"Relationship: {r.person_name} ({r.get_relationship_type_display()})",
            'description': f"Quality {r.interaction_quality}/10 • {r.get_emotional_energy_display()}",
            'created_at': r.created_at,
        })
    items.sort(key=lambda item: item['created_at'], reverse=True)
    return items[:limit]


@login_required
def dashboard_view(request):
    user = request.user
    today = timezone.localdate()
    now_local = timezone.localtime()
    hour = now_local.hour
    if hour < 12:
        greeting, greeting_icon = 'Morning', '☀️'
    elif hour < 17:
        greeting, greeting_icon = 'Afternoon', '🌤️'
    else:
        greeting, greeting_icon = 'Evening', '🌙'

    streak, logged_today, _ = _sync_mood_streak(user)

    # Mood trend & stats from a single recent MoodEntry query
    seven_days_ago = today - timedelta(days=6)
    recent_moods_list = list(MoodEntry.objects.filter(user=user).order_by('-created_at')[:30])

    day_scores = {}
    for m in reversed(recent_moods_list):
        d = timezone.localtime(m.created_at).date()
        if d >= seven_days_ago:
            day_scores.setdefault(d, []).append(m.mood_score)

    weekly_mood = []
    date_map = {}
    for i in range(7):
        d = seven_days_ago + timedelta(days=i)
        scores_for_day = day_scores.get(d, [])
        avg_day = round(sum(scores_for_day) / len(scores_for_day), 1) if scores_for_day else 5
        date_map[d.strftime('%a')] = avg_day if scores_for_day else None
        weekly_mood.append({
            'day_name': d.strftime('%a'),
            'avg_mood': avg_day,
        })

    chart_labels = list(date_map.keys())
    chart_values = [v if v is not None else 5 for v in date_map.values()]

    total_moods = (
        len(recent_moods_list)
        if len(recent_moods_list) < 30
        else MoodEntry.objects.filter(user=user).count()
    )
    today_mood = next(
        (m for m in recent_moods_list[:10] if timezone.localtime(m.created_at).date() == today),
        None,
    )

    avg_mood = 0.0
    if recent_moods_list:
        avg_mood = round(sum(m.mood_score for m in recent_moods_list) / len(recent_moods_list), 1)

    # Journal & Exercise counts
    journal_count = JournalEntry.objects.filter(user=user).count()
    exercise_count = UserExerciseSession.objects.filter(user=user).count()
    continue_session = UserExerciseSession.objects.filter(
        user=user,
        completed=False,
        progress_seconds__gt=0,
        exercise__status='published',
        exercise__is_active=True,
    ).select_related('exercise').order_by('-started_at').first()

    # Recent activities
    recent_entries = recent_moods_list[:5]
    latest_journals = list(JournalEntry.objects.filter(user=user)[:3])
    recent_activities = _build_user_activities(user, limit=6)

    # Active users on Zenalyze (cached 30s)
    active_users = cache.get('dashboard_active_users')
    if active_users is None:
        active_users = max(
            1,
            User.objects.filter(
                is_active=True,
                last_active__gte=timezone.now() - timedelta(minutes=10),
            ).count(),
        )
        cache.set('dashboard_active_users', active_users, 30)

    # Daily quote & today's motivation
    daily_quote = _get_random_active_quote()
    daily_motivation = _get_or_create_today_motivation(user)

    context = {
        'active_nav': 'dashboard',
        'greeting': greeting,
        'greeting_icon': greeting_icon,
        'greeting_name': user.registered_first_name,
        'chart_labels': json.dumps(chart_labels),
        'chart_values': json.dumps(chart_values),
        'weekly_mood': weekly_mood,
        'today_mood': today_mood,
        'wellness_score': user.wellness_score,
        'active_users': active_users,
        'total_moods': total_moods,
        'avg_mood': avg_mood,
        'journal_count': journal_count,
        'exercise_count': exercise_count,
        'continue_session': continue_session,
        'streak': streak,
        'logged_today': logged_today,
        'recent_entries': recent_entries,
        'recent_activities': recent_activities,
        'latest_journals': latest_journals,
        'daily_quote': daily_quote,
        'daily_motivation': daily_motivation,
    }
    return render(request, 'wellness/dashboard.html', context)


@login_required
def mood_log_view(request):
    user = request.user

    if request.method == 'POST':
        mood_score = _clamp_int(request.POST.get('mood_score'), 5, 1, 10)
        primary_emotion = request.POST.get('primary_emotion', '').strip()
        secondary_emotion = request.POST.get('secondary_emotion', '').strip()
        stress_level = _clamp_int(request.POST.get('stress_level'), 5, 1, 10)
        energy_level = _clamp_int(request.POST.get('energy_level'), 5, 1, 10)
        sleep_quality = _clamp_int(request.POST.get('sleep_quality'), 3, 1, 5)
        triggers_factors = request.POST.get('triggers_factors', '').strip()
        gratitude = request.POST.get('gratitude', '').strip()
        journal_entry = request.POST.get('journal_entry', '').strip()

        MoodEntry.objects.create(
            user=user,
            mood_score=mood_score,
            primary_emotion=primary_emotion,
            secondary_emotion=secondary_emotion,
            stress_level=stress_level,
            energy_level=energy_level,
            sleep_quality=sleep_quality,
            triggers_factors=triggers_factors,
            gratitude=gratitude,
            journal_entry=journal_entry,
        )

        streak, _logged_today, _week = _sync_mood_streak(user)
        UserActivityLog.objects.create(
            user=user,
            action='mood_log',
            details='Mood check-in recorded.',
            ip_address=request.META.get('REMOTE_ADDR'),
            user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
        )

        messages.success(
            request,
            f"Mood entry saved! Current daily streak: {streak} day{'s' if streak != 1 else ''}.",
        )
        return redirect('wellness:mood_log')

    streak, logged_today, week_days = _sync_mood_streak(user)
    recent_moods = MoodEntry.objects.filter(user=user)[:10]
    return render(request, 'wellness/mood_log.html', {
        'active_nav': 'mood_log',
        'recent_moods': recent_moods,
        'recent_entries': recent_moods,
        'streak': streak,
        'logged_today': logged_today,
        'week_days': week_days,
    })


@login_required
@require_POST
def edit_mood_view(request, entry_id):
    entry = get_object_or_404(MoodEntry, id=entry_id, user=request.user)
    entry.mood_score = _clamp_int(request.POST.get('mood_score'), entry.mood_score, 1, 10)
    entry.primary_emotion = request.POST.get('primary_emotion', '').strip()
    entry.secondary_emotion = request.POST.get('secondary_emotion', '').strip()
    entry.stress_level = _clamp_int(request.POST.get('stress_level'), entry.stress_level, 1, 10)
    entry.energy_level = _clamp_int(request.POST.get('energy_level'), entry.energy_level, 1, 10)
    entry.sleep_quality = _clamp_int(request.POST.get('sleep_quality'), entry.sleep_quality, 1, 5)
    entry.triggers_factors = request.POST.get('triggers_factors', '').strip()
    entry.gratitude = request.POST.get('gratitude', '').strip()
    entry.journal_entry = request.POST.get('journal_entry', '').strip()
    entry.save()

    _sync_mood_streak(request.user)
    UserActivityLog.objects.create(
        user=request.user,
        action='mood_edit',
        details='Mood check-in updated.',
        ip_address=request.META.get('REMOTE_ADDR'),
        user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
    )
    messages.success(request, "Mood entry updated!")

    next_url = request.POST.get('next', '').strip()
    if next_url in {reverse('wellness:history'), reverse('wellness:mood_log'), reverse('wellness:dashboard')}:
        return redirect(next_url)
    return redirect('wellness:mood_log')


@login_required
@require_POST
def delete_mood_entry_view(request, entry_id):
    entry = get_object_or_404(MoodEntry, id=entry_id, user=request.user)
    entry.delete()
    _sync_mood_streak(request.user)
    messages.success(request, 'Mood check-in deleted.')
    next_url = request.POST.get('next', '').strip()
    if next_url in {reverse('wellness:history'), reverse('wellness:mood_log')}:
        return redirect(next_url)
    return redirect('wellness:history')


@login_required
def journal_view(request):
    user = request.user
    
    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        content = request.POST.get('content', '').strip()
        entry_type = request.POST.get('entry_type', 'reflection')
        mood = request.POST.get('mood', '')
        tags = request.POST.get('tags', '').strip()
        is_favorite = 'is_favorite' in request.POST
        
        if content:
            JournalEntry.objects.create(
                user=user,
                title=title or "Untitled Reflection",
                content=content,
                entry_type=entry_type,
                mood=mood,
                tags=tags,
                is_favorite=is_favorite
            )
            messages.success(request, "Journal reflection recorded.")
            return redirect('wellness:journal')
            
    entries = JournalEntry.objects.filter(user=user)
    fav_only = request.GET.get('favorites') == 'true'
    if fav_only:
        entries = entries.filter(is_favorite=True)
        
    return render(request, 'wellness/journal.html', {
        'entries': entries,
        'fav_only': fav_only,
        'total_entries': JournalEntry.objects.filter(user=user).count(),
        'fav_count': JournalEntry.objects.filter(user=user, is_favorite=True).count(),
    })


@login_required
@require_http_methods(['GET', 'POST'])
def edit_journal_entry_view(request, entry_id):
    entry = get_object_or_404(JournalEntry, id=entry_id, user=request.user)
    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        content = request.POST.get('content', '').strip()
        entry_type = request.POST.get('entry_type', entry.entry_type).strip()
        valid_entry_types = {choice[0] for choice in JournalEntry.ENTRY_TYPE_CHOICES}
        if entry_type not in valid_entry_types:
            messages.error(request, 'Choose a valid journal entry type.')
            return render(request, 'wellness/edit_journal.html', {'entry': entry})
        if not content:
            messages.error(request, 'Journal content cannot be empty.')
            return render(request, 'wellness/edit_journal.html', {'entry': entry})

        entry.title = title[:255]
        entry.content = content
        entry.entry_type = entry_type
        entry.mood = request.POST.get('mood', '').strip()[:50]
        entry.tags = request.POST.get('tags', '').strip()[:500]
        entry.save()
        messages.success(request, 'Journal entry updated.')
        return redirect('wellness:journal')

    return render(request, 'wellness/edit_journal.html', {'entry': entry})


@login_required
def toggle_journal_favorite(request, entry_id):
    entry = get_object_or_404(JournalEntry, id=entry_id, user=request.user)
    entry.is_favorite = not entry.is_favorite
    entry.save(update_fields=['is_favorite'])
    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Accept', ''):
        return JsonResponse({'status': 'ok', 'is_favorite': entry.is_favorite})
    return redirect('wellness:journal')

@login_required
def delete_journal_entry(request, entry_id):
    if request.method == 'POST':
        entry = get_object_or_404(JournalEntry, id=entry_id, user=request.user)
        entry.delete()
        messages.success(request, "Journal reflection deleted.")
    return redirect('wellness:journal')

@login_required
def exercises_view(request):
    selected_cat = request.GET.get('cat', '').strip()
    exercises = Exercise.objects.filter(is_active=True, status='published').select_related('media_asset')
    if selected_cat == 'grounding':
        exercises = exercises.filter(category__in=['grounding', 'mindfulness'])
    elif selected_cat == 'yoga_flow':
        exercises = exercises.filter(category__in=['yoga_flow', 'yoga'])
    elif selected_cat:
        exercises = exercises.filter(category=selected_cat)
    exercises = exercises.order_by('-published_at', '-is_featured', 'display_order')
    user_sessions = UserExerciseSession.objects.filter(user=request.user)[:5]
    continue_sessions = UserExerciseSession.objects.filter(
        user=request.user,
        exercise__in=exercises,
        completed=False,
        progress_seconds__gt=0,
        exercise__status='published',
        exercise__is_active=True,
    ).select_related('exercise', 'exercise__media_asset').order_by('-started_at')
    resume_id = request.GET.get('resume')
    continue_session = continue_sessions.filter(id=resume_id).first() if resume_id else None
    continue_session = continue_session or continue_sessions.first()
    completed_sessions = UserExerciseSession.objects.filter(
        user=request.user,
        completed=True,
    ).select_related('exercise')[:5]
    
    if request.method == 'POST':
        exercise_id = request.POST.get('exercise_id')
        duration = _clamp_int(
            request.POST.get('duration_minutes') or request.POST.get('duration'),
            5, 1, 240,
        )
        mood_before = _clamp_int(request.POST.get('mood_before'), 5, 1, 10)
        mood_after = _clamp_int(request.POST.get('mood_after'), 7, 1, 10)
        if exercise_id:
            ex = get_object_or_404(Exercise, id=exercise_id)
            UserExerciseSession.objects.create(
                user=request.user,
                exercise=ex,
                duration_minutes=duration,
                mood_before=mood_before,
                mood_after=mood_after,
                completed=True,
            )
            messages.success(request, f"Completed {ex.title}! Great focus and mindfulness.")
            return redirect('wellness:exercises')

    exercises_list = list(exercises)
    featured_video_ex = next(
        (
            ex for ex in exercises_list
            if (ex.video_type == 'file' and ex.video_url)
            or (ex.media_asset_id and ex.media_asset.asset_type == 'video' and ex.media_asset.processing_status == 'ready' and ex.media_asset.file)
            or ex.video_file
        ),
        None,
    )

    return render(request, 'wellness/exercises.html', {
        'active_nav': 'exercises',
        'exercises': exercises_list,
        'featured_video_ex': featured_video_ex,
        'sessions': user_sessions,
        'continue_session': continue_session,
        'history': completed_sessions,
        'selected_cat': selected_cat,
        'completed_count': UserExerciseSession.objects.filter(user=request.user).count(),
    })


@login_required
@require_POST
def start_exercise_session_api(request, exercise_id):
    exercise = get_object_or_404(Exercise, id=exercise_id, status='published', is_active=True)
    session = UserExerciseSession.objects.filter(
        user=request.user,
        exercise=exercise,
        completed=False,
    ).order_by('-started_at').first()
    if session is None:
        session = UserExerciseSession.objects.create(
            user=request.user,
            exercise=exercise,
            completed=False,
            started_at=timezone.now(),
        )
    return JsonResponse({'status': 'ok', 'session_id': session.id, 'progress_seconds': session.progress_seconds})


@login_required
@require_POST
def update_exercise_session_api(request, session_id):
    session = get_object_or_404(UserExerciseSession, id=session_id, user=request.user)
    try:
        payload = json.loads(request.body or '{}')
        progress_seconds = max(0, int(float(payload.get('progress_seconds', 0))))
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid progress value.'}, status=400)

    media_duration = session.exercise.media_asset.duration_seconds if session.exercise.media_asset_id else None
    expected_duration = media_duration or session.exercise.duration_minutes * 60
    session.progress_seconds = min(progress_seconds, expected_duration)
    session.duration_minutes = max(session.duration_minutes, session.progress_seconds // 60)
    session.completed = session.progress_seconds >= max(1, int(expected_duration * 0.9))
    session.save(update_fields=['progress_seconds', 'duration_minutes', 'completed'])
    return JsonResponse({
        'status': 'ok',
        'completed': session.completed,
        'progress_seconds': session.progress_seconds,
    })

@login_required
def complete_exercise_api(request, exercise_id):
    ex = get_object_or_404(Exercise, id=exercise_id)
    duration = 5
    if request.body:
        try:
            data = json.loads(request.body)
            duration = int(data.get('duration_minutes', 5))
        except Exception:
            pass
            
    UserExerciseSession.objects.create(
        user=request.user,
        exercise=ex,
        duration_minutes=duration,
        completed=True
    )
    return JsonResponse({'status': 'ok', 'title': ex.title})

@login_required
def analytics_view(request):
    periods = {'7days': 7, '30days': 30, '90days': 90, 'year': 365}
    period = request.GET.get('period', '30days')
    if period not in periods:
        period = '30days'

    today = timezone.localdate()
    current_month = today.replace(day=1)
    try:
        calendar_month = datetime.strptime(
            request.GET.get('calendar_month', ''),
            '%Y-%m',
        ).date().replace(day=1)
    except ValueError:
        calendar_month = current_month
    if calendar_month > current_month:
        calendar_month = current_month

    try:
        calendar_selected_date = date.fromisoformat(
            request.GET.get('calendar_date', ''),
        )
    except ValueError:
        calendar_selected_date = None
    if calendar_selected_date is not None and (
        calendar_selected_date.replace(day=1) != calendar_month
        or calendar_selected_date > today
    ):
        calendar_selected_date = None
    if calendar_selected_date is None and calendar_month == current_month:
        calendar_selected_date = today

    wellness_calendar = get_wellness_calendar(
        request.user,
        month=calendar_month,
        selected_date=calendar_selected_date,
        today=today,
    )
    immediate_safety_concern = (
        request.method == 'POST'
        and request.POST.get('immediate_safety_concern') == '1'
    )

    period_days = periods[period]
    start_date = today - timedelta(days=period_days - 1)
    previous_end = start_date - timedelta(days=1)
    previous_start = previous_end - timedelta(days=period_days - 1)
    if period_days <= 30:
        bucket_starts = [start_date + timedelta(days=offset) for offset in range(period_days)]
        bucket_size = 'day'
    elif period_days <= 90:
        bucket_starts = [
            start_date + timedelta(days=offset)
            for offset in range(0, period_days, 7)
        ]
        bucket_size = 'week'
    else:
        bucket_starts = []
        month_start = start_date.replace(day=1)
        while month_start <= today:
            bucket_starts.append(month_start)
            month_index = month_start.year * 12 + month_start.month
            next_year, next_month = divmod(month_index, 12)
            month_start = date(next_year, next_month + 1, 1)
        bucket_size = 'month'

    user = request.user
    structured_fields = (
        'created_at',
        'mood_score',
        'primary_emotion',
        'secondary_emotion',
        'stress_level',
        'energy_level',
        'sleep_quality',
    )

    def get_mood_rows(range_start, range_end):
        return list(
            MoodEntry.objects.filter(
                user=user,
                created_at__date__range=(range_start, range_end),
            ).values(*structured_fields)
        )

    current_rows = get_mood_rows(start_date, today)
    previous_rows = get_mood_rows(previous_start, previous_end)

    def average(values):
        values = list(values)
        return round(sum(values) / len(values), 1) if values else None

    def mean(rows, field):
        return average(row[field] for row in rows)

    def bucket_for(day):
        if bucket_size == 'day':
            return day
        if bucket_size == 'week':
            return start_date + timedelta(days=((day - start_date).days // 7) * 7)
        return day.replace(day=1)

    trend_metrics = defaultdict(lambda: defaultdict(list))
    daily_moods = defaultdict(list)
    emotion_counts = Counter()
    for row in current_rows:
        entry_date = timezone.localtime(row['created_at']).date()
        trend_bucket = bucket_for(entry_date)
        for field in ('mood_score', 'stress_level', 'sleep_quality', 'energy_level'):
            trend_metrics[trend_bucket][field].append(row[field])
        daily_moods[entry_date].append(row['mood_score'])
        for field in ('primary_emotion', 'secondary_emotion'):
            emotion = row[field].strip()
            if emotion:
                emotion_counts[emotion] += 1

    mood_trend = []
    for bucket in bucket_starts:
        if bucket_size == 'month':
            label = bucket.strftime('%b %Y')
        elif bucket_size == 'week':
            label = f'Week of {bucket.strftime("%b")} {bucket.day}'
        else:
            label = f'{bucket.strftime("%b")} {bucket.day}'
        bucket_metrics = trend_metrics[bucket]
        mood_trend.append({
            'date': label,
            'mood': average(bucket_metrics['mood_score']),
            'stress': average(bucket_metrics['stress_level']),
            'sleep': average(bucket_metrics['sleep_quality']),
            'energy': average(bucket_metrics['energy_level']),
        })

    mood_average = mean(current_rows, 'mood_score')
    stress_average = mean(current_rows, 'stress_level')
    sleep_average = mean(current_rows, 'sleep_quality')
    energy_average = mean(current_rows, 'energy_level')
    previous_mood_average = mean(previous_rows, 'mood_score')
    mood_change = (
        round(mood_average - previous_mood_average, 1)
        if mood_average is not None and previous_mood_average is not None
        else None
    )
    mood_days = [
        {'date': day, 'average': round(sum(scores) / len(scores), 1)}
        for day, scores in daily_moods.items()
    ]
    highest_mood_day = max(mood_days, key=lambda item: item['average'], default=None)
    lowest_mood_day = min(mood_days, key=lambda item: item['average'], default=None)

    period_label = {
        '7days': 'the last 7 days',
        '30days': 'the last 30 days',
        '90days': 'the last 90 days',
        'year': 'the last year',
    }[period]
    observations = []
    data_count = len(current_rows)
    if data_count:
        coverage = 'limited' if data_count < 3 else 'developing' if data_count < 7 else 'strong'
        if data_count < 3:
            observations.append({
                'title': 'Build a clearer picture',
                'observation': f'You recorded {data_count} check-in{"s" if data_count != 1 else ""} during {period_label}.',
                'period': period_label,
                'evidence': f'{data_count} mood record{"s" if data_count != 1 else ""}; at least 3 are needed for a basic trend comparison.',
                'confidence': 'Limited data',
                'next_step': 'Keep checking in when it feels useful; there is no need to log every day.',
            })
        if mood_change is not None and data_count >= 3:
            if mood_change >= 0.5:
                observation = f'Your average recorded mood was {mood_change} points higher than in the preceding {period_days} days.'
            elif mood_change <= -0.5:
                observation = f'Your average recorded mood was {abs(mood_change)} points lower than in the preceding {period_days} days.'
            else:
                observation = 'Your average recorded mood was broadly similar to the preceding period.'
            observations.append({
                'title': 'Mood across periods',
                'observation': observation,
                'period': period_label,
                'evidence': f'{data_count} records now; {len(previous_rows)} records in the previous comparison period.',
                'confidence': f'{coverage.title()} data',
                'next_step': 'Consider what routines or supports felt helpful to you during this period.',
            })
        if stress_average is not None and stress_average >= 7 and data_count >= 3:
            observations.append({
                'title': 'Recorded stress is elevated',
                'observation': f'Your average recorded stress was {stress_average}/10 across {data_count} check-ins.',
                'period': period_label,
                'evidence': f'{data_count} stress ratings; this reflects your entries and is not a clinical assessment.',
                'confidence': f'{coverage.title()} data',
                'next_step': 'A short breathing or grounding exercise may be worth trying. You can also explore professional support.',
            })

    higher_sleep_moods = [
        row['mood_score'] for row in current_rows if row['sleep_quality'] >= 4
    ]
    lower_sleep_moods = [
        row['mood_score'] for row in current_rows if row['sleep_quality'] <= 2
    ]
    if len(higher_sleep_moods) >= 2 and len(lower_sleep_moods) >= 2:
        sleep_mood_difference = round(
            sum(higher_sleep_moods) / len(higher_sleep_moods)
            - sum(lower_sleep_moods) / len(lower_sleep_moods),
            1,
        )
        observations.append({
            'title': 'Sleep and mood records',
            'observation': (
                f'Check-ins with higher sleep ratings had an average mood '
                f'{abs(sleep_mood_difference)} points {"higher" if sleep_mood_difference >= 0 else "lower"} '
                'than check-ins with lower sleep ratings.'
            ),
            'period': period_label,
            'evidence': (
                f'{len(higher_sleep_moods)} higher-sleep and {len(lower_sleep_moods)} '
                'lower-sleep records; this is an association, not evidence of cause.'
            ),
            'confidence': 'Limited comparison',
            'next_step': 'Use this as a reflection prompt rather than a prediction about future mood.',
        })

    goal_progress = get_goal_progress_summary(
        user,
        start_date=start_date,
        end_date=today,
    )
    goal_summary = goal_progress['summary']

    activity_filter = {'created_at__date__range': (start_date, today)}
    practice_summary = UserExerciseSession.objects.filter(
        user=user, **activity_filter,
    ).aggregate(
        sessions=Count('pk'),
        completed_sessions=Count('pk', filter=Q(completed=True)),
        minutes=Sum('duration_minutes', filter=Q(completed=True)),
    )
    journal_count = JournalEntry.objects.filter(user=user, **activity_filter).count()
    recommendation_result = get_personalized_recommendations(
        user,
        start_date=start_date,
        end_date=today,
        check_in_count=data_count,
        mood_average=mood_average,
        stress_average=stress_average,
        sleep_average=sleep_average,
        energy_average=energy_average,
        mood_change=mood_change,
    )
    recommendations = recommendation_result['recommendations']
    recommendation_history = recommendation_result['history']
    recommendation_feedback_summary = recommendation_result['feedback_summary']
    recommendation_reason = (
        'These optional practices were matched to patterns in your recorded check-ins.'
        if recommendations
        else ''
    )
    support_summary = get_professional_support_summary(
        user,
        start_date=start_date,
        end_date=today,
        immediate_safety_concern=immediate_safety_concern,
    )

    return render(request, 'wellness/analytics.html', {
        'active_nav': 'analytics',
        'period': period,
        'period_days': period_days,
        'period_label': period_label,
        'mood_count': data_count,
        'mood_average': mood_average,
        'stress_average': stress_average,
        'sleep_average': sleep_average,
        'energy_average': energy_average,
        'previous_mood_average': previous_mood_average,
        'mood_change': mood_change,
        'highest_mood_day': highest_mood_day,
        'lowest_mood_day': lowest_mood_day,
        'top_emotions': emotion_counts.most_common(6),
        'mood_trend': mood_trend,
        'observations': observations,
        'goal_summary': goal_summary,
        'goal_progress': goal_progress,
        'wellness_calendar': wellness_calendar,
        'support_summary': support_summary,
        'practice_summary': practice_summary,
        'journal_count': journal_count,
        'recommendations': recommendations,
        'recommendation_reason': recommendation_reason,
        'recommendation_history': recommendation_history,
        'recommendation_feedback_summary': recommendation_feedback_summary,
        'updated_at': timezone.localtime(),
    })


@login_required
@require_POST
def update_recommendation_feedback_view(request, exercise_id, status):
    allowed_statuses = {'completed', 'dismissed', 'restore'}
    allowed_periods = {'7days', '30days', '90days', 'year'}
    period = request.POST.get('period', '30days')
    analytics_url = reverse('wellness:analytics')
    if period not in allowed_periods:
        messages.error(request, 'The selected analytics period is invalid.')
        return redirect(f'{analytics_url}?period=30days')
    analytics_url = f'{analytics_url}?period={period}'

    if status not in allowed_statuses:
        messages.error(request, 'That recommendation action is not available.')
        return redirect(analytics_url)

    if status == 'restore':
        exercise = get_object_or_404(Exercise, pk=exercise_id)
    else:
        exercise = get_object_or_404(
            Exercise,
            pk=exercise_id,
            is_active=True,
            status='published',
        )
    feedback_query = WellnessRecommendationFeedback.objects.filter(
        user=request.user,
        exercise=exercise,
    )
    if status == 'restore':
        deleted_count, _ = feedback_query.delete()
        if deleted_count:
            messages.success(request, 'The recommendation is available again.')
        else:
            messages.info(request, 'There was no saved recommendation status to restore.')
    else:
        WellnessRecommendationFeedback.objects.update_or_create(
            user=request.user,
            exercise=exercise,
            defaults={'status': status},
        )
        messages.success(request, 'Your recommendation response was saved.')
    return redirect(analytics_url)


@login_required
def history_view(request):
    user = request.user
    mood_entries = MoodEntry.objects.filter(user=user)

    # Filter by emotion or score
    emotion_filter = request.GET.get('emotion')
    if emotion_filter:
        mood_entries = mood_entries.filter(primary_emotion__icontains=emotion_filter)

    streak, logged_today, week_days = _sync_mood_streak(user)
    activities = _build_user_activities(user, limit=50)

    return render(request, 'wellness/history.html', {
        'active_nav': 'history',
        'entries': mood_entries[:50],
        'total_count': mood_entries.count(),
        'activities': activities,
        'streak': streak,
        'logged_today': logged_today,
        'week_days': week_days,
    })

@login_required
def relationships_view(request):
    user = request.user
    allowed_types = {'family', 'friend', 'partner', 'colleague', 'other'}
    allowed_energies = {'energizing', 'neutral', 'draining'}

    if request.method == 'POST':
        person_name = request.POST.get('person_name', '').strip()
        relationship_type = request.POST.get('relationship_type', 'friend').strip()
        if relationship_type not in allowed_types:
            relationship_type = 'other'
        interaction_quality = _clamp_int(request.POST.get('interaction_quality'), 5, 1, 10)
        emotional_energy = request.POST.get('emotional_energy', 'neutral').strip()
        if emotional_energy not in allowed_energies:
            emotional_energy = 'neutral'
        notes = request.POST.get('notes', '').strip()

        if person_name:
            RelationshipEntry.objects.create(
                user=user,
                person_name=person_name[:100],
                relationship_type=relationship_type,
                interaction_quality=interaction_quality,
                emotional_energy=emotional_energy,
                notes=notes
            )
            messages.success(request, "Relationship energy log saved.")
            return redirect('wellness:relationships')
        messages.error(request, "Please enter the person's name.")

    entries = RelationshipEntry.objects.filter(user=user)
    energizing_count = entries.filter(emotional_energy='energizing').count()
    neutral_count = entries.filter(emotional_energy='neutral').count()
    draining_count = entries.filter(emotional_energy='draining').count()

    return render(request, 'wellness/relationships.html', {
        'active_nav': 'relationships',
        'entries': entries[:30],
        'energizing_count': energizing_count,
        'neutral_count': neutral_count,
        'draining_count': draining_count,
    })


@login_required
@require_POST
def edit_relationship_view(request, entry_id):
    entry = get_object_or_404(RelationshipEntry, id=entry_id, user=request.user)
    allowed_types = {'family', 'friend', 'partner', 'colleague', 'other'}
    allowed_energies = {'energizing', 'neutral', 'draining'}

    person_name = request.POST.get('person_name', '').strip()
    if not person_name:
        messages.error(request, "Person's name cannot be empty.")
        return redirect('wellness:relationships')

    relationship_type = request.POST.get('relationship_type', entry.relationship_type).strip()
    if relationship_type not in allowed_types:
        relationship_type = entry.relationship_type
    emotional_energy = request.POST.get('emotional_energy', entry.emotional_energy).strip()
    if emotional_energy not in allowed_energies:
        emotional_energy = entry.emotional_energy

    entry.person_name = person_name[:100]
    entry.relationship_type = relationship_type
    entry.interaction_quality = _clamp_int(request.POST.get('interaction_quality'), entry.interaction_quality, 1, 10)
    entry.emotional_energy = emotional_energy
    entry.notes = request.POST.get('notes', '').strip()
    entry.save()

    messages.success(request, "Relationship details updated.")
    return redirect('wellness:relationships')

@login_required
def motivations_view(request):
    user = request.user
    today_motivation = _get_or_create_today_motivation(user)

    history = list(DailyMotivation.objects.filter(user=user).order_by('-created_at')[:30])
    mot_stats = DailyMotivation.objects.filter(user=user).aggregate(
        total=Count('id'),
        completed=Count('id', filter=Q(is_completed=True)),
    )
    total_shown = mot_stats['total'] or 0
    completed_count = mot_stats['completed'] or 0
    streak, _, _ = _sync_mood_streak(user)

    # Integrated Inspirational Quotes library
    category = request.GET.get('category')
    fav_only = request.GET.get('favorite') == 'true'

    quotes_qs = Quote.objects.filter(is_active=True)
    if category and category != 'all':
        quotes_qs = quotes_qs.filter(category=category)

    user_fav_ids = list(
        QuoteUserInteraction.objects.filter(user=user, is_favorite=True).values_list('quote_id', flat=True)
    )
    if fav_only:
        quotes_qs = quotes_qs.filter(id__in=user_fav_ids)

    quotes_meta = cache.get('quotes_library_meta_v1')
    if quotes_meta is None:
        categories_list = list(
            Quote.objects.filter(is_active=True).values_list('category', flat=True).distinct().order_by('category')
        )
        featured_q = Quote.objects.filter(is_active=True, is_featured=True).first() or Quote.objects.filter(is_active=True).first()
        total_q_count = Quote.objects.filter(is_active=True).count()
        quotes_meta = (categories_list, featured_q, total_q_count)
        cache.set('quotes_library_meta_v1', quotes_meta, 300)
    categories, featured_quote, total_quotes_count = quotes_meta

    paginator = Paginator(quotes_qs, 18)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    return render(request, 'wellness/motivations.html', {
        'active_nav': 'motivations',
        'today_motivation': today_motivation,
        'history': history,
        'streak': streak,
        'total_shown': total_shown,
        'completed_count': completed_count,
        'page_obj': page_obj,
        'categories': categories,
        'current_category': category,
        'is_favorite_filter': fav_only,
        'user_fav_ids': user_fav_ids,
        'featured_quote': featured_quote,
        'total_quotes_count': total_quotes_count,
        'favorite_quotes_count': len(user_fav_ids),
    })

@login_required
def complete_motivation_view(request, motivation_id):
    mot = get_object_or_404(DailyMotivation, id=motivation_id, user=request.user)
    mot.is_completed = True
    mot.completed_at = timezone.now()
    mot.save(update_fields=['is_completed', 'completed_at'])

    _sync_mood_streak(request.user)

    return redirect('/motivations/?done=1')

@login_required
def generate_report_view(request):
    range_days = {
        '7days': 7,
        '30days': 30,
        '90days': 90,
        '6months': 180,
        'year': 365,
    }
    report_type = request.GET.get('type', 'comprehensive')
    if report_type not in {'comprehensive', 'mood', 'stress_sleep'}:
        report_type = 'comprehensive'
    date_range = request.GET.get('range', '30days')
    if date_range not in range_days:
        date_range = '30days'

    today = timezone.localdate()
    start_date = today - timedelta(days=range_days[date_range] - 1)
    report = build_wellness_report(
        request.user,
        start_date=start_date,
        end_date=today,
        report_type=report_type,
    )
    metrics = report['metrics']
    activities = report['activities']
    report_lines = [
        'ZENALYZE WELLNESS REPORT',
        f"Period: {report['period']['start_date']} to {report['period']['end_date']}",
        f"Report focus: {report_type.replace('_', ' ').title()}",
        '',
        'STRUCTURED CHECK-IN SUMMARY',
        f"Check-ins: {metrics['check_in_count']}",
    ]
    metric_labels = (
        ('average_mood', 'Average mood', '/10'),
        ('average_stress', 'Average stress', '/10'),
        ('average_sleep', 'Average sleep quality', '/5'),
        ('average_energy', 'Average energy', '/10'),
    )
    for key, label, scale in metric_labels:
        if report_type == 'mood' and key != 'average_mood':
            continue
        if report_type == 'stress_sleep' and key not in {
            'average_stress',
            'average_sleep',
            'average_energy',
        }:
            continue
        value = metrics[key]
        report_lines.append(f'{label}: {value if value is not None else "No data"}{scale if value is not None else ""}')

    report_lines.extend([
        '',
        'ACTIVITY SUMMARY',
        f"Completed guided practices: {activities['completed_practice_count']}",
        f"Practice minutes: {activities['completed_practice_minutes']}",
        f"Goal progress updates: {activities['goal_update_count']}",
        f"Goal completion updates: {activities['completed_goal_update_count']}",
        '',
        'OBSERVATIONS',
    ])
    if report['insights']:
        for insight in report['insights']:
            evidence = insight['supporting_records']
            report_lines.append(
                f"- {insight['title']}: {insight['what_was_observed']} "
                f"({evidence['evidence_count']} supporting records)"
            )
    else:
        report_lines.append('No observations were generated for this period.')
    report_lines.extend(['', 'PRIVACY AND LIMITATIONS', *(
        f'- {limitation}' for limitation in report['limitations']
    )])
    report_text = '\n'.join(report_lines)

    if request.GET.get('download') == 'true':
        response = HttpResponse(report_text, content_type='text/plain; charset=utf-8')
        response['Content-Disposition'] = (
            f'attachment; filename="zenalyze-wellness-report-{today.isoformat()}.txt"'
        )
        return response

    return render(request, 'wellness/generate_report.html', {
        'report': report,
        'stats': {
            'total_entries': metrics['check_in_count'],
            'avg_mood': metrics['average_mood'],
            'avg_stress': metrics['average_stress'],
            'avg_sleep': metrics['average_sleep'],
            'avg_energy': metrics['average_energy'],
        },
        'report_type': report_type,
        'date_range': date_range,
        'report_text': report_text,
    })


@login_required
def goals_view(request):
    user = request.user
    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        description = request.POST.get('description', '').strip()
        category = request.POST.get('category', 'personal_growth').strip()
        unit = request.POST.get('unit', 'steps').strip() or 'steps'
        target_date_str = request.POST.get('target_date', '').strip()
        valid_categories = {c[0] for c in WellnessGoal.CATEGORY_CHOICES}
        if category not in valid_categories:
            category = 'personal_growth'

        try:
            target_value = max(1, int(request.POST.get('target_value', 10) or 10))
        except (TypeError, ValueError):
            target_value = 10

        try:
            current_value = max(0, int(request.POST.get('current_value', 0) or 0))
        except (TypeError, ValueError):
            current_value = 0

        target_date = None
        if target_date_str:
            try:
                target_date = datetime.strptime(target_date_str, '%Y-%m-%d').date()
            except ValueError:
                target_date = None

        if title:
            is_completed = current_value >= target_value
            with transaction.atomic():
                goal = WellnessGoal.objects.create(
                    user=user,
                    title=title[:150],
                    description=description,
                    category=category,
                    goal_type=category,
                    target_value=target_value,
                    current_value=current_value,
                    unit=unit[:30],
                    target_date=target_date,
                    is_completed=is_completed,
                    completed_at=timezone.now() if is_completed else None,
                )
                record_goal_progress(goal)
            messages.success(request, f'Goal "{title[:60]}" added!')
        else:
            messages.error(request, 'Please enter a goal title.')
        return redirect('wellness:goals')

    status_filter = request.GET.get('status', 'all').strip()
    category_filter = request.GET.get('category', '').strip()

    all_goals = list(WellnessGoal.objects.filter(user=user))
    total_goals = len(all_goals)
    completed_goals = sum(1 for g in all_goals if g.is_completed)
    active_goals = total_goals - completed_goals
    avg_progress = int(round(sum(g.progress_percent for g in all_goals) / total_goals)) if total_goals else 0

    filtered_goals = all_goals
    if status_filter == 'active':
        filtered_goals = [g for g in filtered_goals if not g.is_completed]
    elif status_filter == 'completed':
        filtered_goals = [g for g in filtered_goals if g.is_completed]
    if category_filter:
        filtered_goals = [g for g in filtered_goals if g.category == category_filter]

    return render(request, 'wellness/goals.html', {
        'active_nav': 'goals',
        'goals': filtered_goals,
        'categories': WellnessGoal.CATEGORY_CHOICES,
        'status_filter': status_filter,
        'category_filter': category_filter,
        'total_goals': total_goals,
        'active_goals': active_goals,
        'completed_goals': completed_goals,
        'avg_progress': avg_progress,
        'today': timezone.localdate(),
    })


@login_required
@transaction.atomic
def update_goal_progress_view(request, goal_id):
    if request.method != 'POST':
        return redirect('wellness:goals')
    goal = get_object_or_404(
        WellnessGoal.objects.select_for_update(),
        id=goal_id,
        user=request.user,
    )
    previous_state = (goal.current_value, goal.target_value, goal.is_completed)

    if 'delta' in request.POST:
        try:
            delta = int(request.POST.get('delta', 0))
        except (TypeError, ValueError):
            delta = 0
        goal.current_value = max(0, goal.current_value + delta)
    elif 'current_value' in request.POST:
        try:
            goal.current_value = max(0, int(request.POST.get('current_value', 0)))
        except (TypeError, ValueError):
            pass

    if goal.target_value > 0 and goal.current_value >= goal.target_value:
        if not goal.is_completed:
            goal.is_completed = True
            goal.completed_at = timezone.now()
    else:
        goal.is_completed = False
        goal.completed_at = None

    goal.save(update_fields=['current_value', 'is_completed', 'completed_at', 'updated_at'])
    if previous_state != (goal.current_value, goal.target_value, goal.is_completed):
        record_goal_progress(goal)

    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Accept', ''):
        return JsonResponse({
            'status': 'ok',
            'goal_id': goal.id,
            'current_value': goal.current_value,
            'target_value': goal.target_value,
            'progress_percent': goal.progress_percent,
            'is_completed': goal.is_completed,
        })
    return redirect('wellness:goals')


@login_required
@transaction.atomic
def toggle_goal_complete_view(request, goal_id):
    if request.method != 'POST':
        return redirect('wellness:goals')
    goal = get_object_or_404(
        WellnessGoal.objects.select_for_update(),
        id=goal_id,
        user=request.user,
    )
    goal.is_completed = not goal.is_completed
    if goal.is_completed:
        goal.completed_at = timezone.now()
        if goal.current_value < goal.target_value:
            goal.current_value = goal.target_value
    else:
        goal.completed_at = None
        if goal.current_value >= goal.target_value and goal.target_value > 0:
            goal.current_value = max(0, goal.target_value - 1)
    goal.save(update_fields=['is_completed', 'completed_at', 'current_value', 'updated_at'])
    record_goal_progress(goal)

    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Accept', ''):
        return JsonResponse({
            'status': 'ok',
            'goal_id': goal.id,
            'current_value': goal.current_value,
            'progress_percent': goal.progress_percent,
            'is_completed': goal.is_completed,
        })
    return redirect('wellness:goals')


@login_required
def delete_goal_view(request, goal_id):
    if request.method == 'POST':
        goal = get_object_or_404(WellnessGoal, id=goal_id, user=request.user)
        goal.delete()
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Accept', ''):
            return JsonResponse({'status': 'ok', 'deleted': True})
        messages.success(request, 'Goal deleted.')
    return redirect('wellness:goals')
