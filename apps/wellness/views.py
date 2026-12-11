from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.cache import cache
from django.db.models import Count, Q, Sum
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_POST
from datetime import date, datetime, timedelta
from calendar import monthrange
import json
import random
from decimal import Decimal, InvalidOperation

from .models import (
    MoodEntry, JournalEntry, Exercise, UserExerciseSession,
    DailyMotivation, FinancialEntry, RelationshipEntry, WellnessGoal
)
from django.core.paginator import Paginator
from apps.quotes.models import Quote, QuoteUserInteraction
from apps.community.models import CommunityPost
from apps.accounts.models import User, UserActivityLog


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

    pool_mot = _pick_random_obj('pool_motivation_ids_v1', DailyMotivation.objects.filter(user=None), 300)
    if pool_mot:
        return DailyMotivation.objects.create(
            user=user,
            text=pool_mot.text,
            motivation_type=pool_mot.motivation_type,
        )

    fallback_quote = _get_random_active_quote()
    if fallback_quote:
        return DailyMotivation.objects.create(
            user=user,
            text=f"{fallback_quote.quote_text} — {fallback_quote.author}",
            motivation_type='affirmation',
        )

    return DailyMotivation.objects.create(
        user=user,
        text="Take one gentle breath at a time. Small steady steps create lasting calm.",
        motivation_type='affirmation',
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
            details=f"Logged mood {mood_score}/10 ({primary_emotion or 'Check-in'}) • {streak}-day streak",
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

    streak, _, _ = _sync_mood_streak(request.user)
    UserActivityLog.objects.create(
        user=request.user,
        action='mood_edit',
        details=f"Updated mood #{entry.id} to {entry.mood_score}/10 ({entry.primary_emotion or 'Check-in'}) • {streak}-day streak",
        ip_address=request.META.get('REMOTE_ADDR'),
        user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
    )
    messages.success(request, "Mood entry updated!")

    next_url = request.POST.get('next', '').strip()
    if next_url in {reverse('wellness:history'), reverse('wellness:mood_log'), reverse('wellness:dashboard')}:
        return redirect(next_url)
    return redirect('wellness:mood_log')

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
    period_days = periods[period]
    start_date = today - timedelta(days=period_days - 1)
    mood_entries = list(
        MoodEntry.objects.filter(
            user=request.user,
            created_at__date__gte=start_date,
            created_at__date__lte=today,
        ).values(
            'created_at',
            'mood_score',
            'stress_level',
            'energy_level',
            'sleep_quality',
            'primary_emotion',
        ).order_by('created_at')
    )

    def average(values):
        return round(sum(values) / len(values), 1) if values else None

    mood_stats = {
        'avg_mood': average([entry['mood_score'] for entry in mood_entries]),
        'avg_stress': average([entry['stress_level'] for entry in mood_entries]),
        'avg_energy': average([entry['energy_level'] for entry in mood_entries]),
        'avg_sleep': average([entry['sleep_quality'] for entry in mood_entries]),
        'total_entries': len(mood_entries),
        'logged_days': len({
            timezone.localtime(entry['created_at']).date()
            for entry in mood_entries
        }),
    }

    if period in ('7days', '30days'):
        bucket_starts = [
            start_date + timedelta(days=offset)
            for offset in range(period_days)
        ]
        bucket_size = 'day'
    elif period == '90days':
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

    bucket_moods = {bucket: [] for bucket in bucket_starts}
    weekday_moods = {weekday: [] for weekday in range(7)}
    for entry in mood_entries:
        entry_date = timezone.localtime(entry['created_at']).date()
        if bucket_size == 'day':
            bucket = entry_date
        elif bucket_size == 'week':
            bucket = start_date + timedelta(days=((entry_date - start_date).days // 7) * 7)
        else:
            bucket = entry_date.replace(day=1)
        bucket_moods[bucket].append(entry['mood_score'])
        weekday_moods[entry_date.weekday()].append(entry['mood_score'])

    trend_data = []
    for bucket, scores in bucket_moods.items():
        if bucket_size == 'month':
            label = bucket.strftime('%b %Y')
        else:
            label = f'{bucket.strftime("%b")} {bucket.day}'
        trend_data.append({'date': label, 'avg_mood': average(scores)})

    mood_by_day = [
        {
            'day_name': day_name,
            'avg_mood': average(weekday_moods[weekday]),
        }
        for weekday, day_name in enumerate(('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'))
    ]
    emotion_counts = {}
    for entry in mood_entries:
        emotion = entry['primary_emotion'].strip()
        if emotion:
            emotion_counts[emotion] = emotion_counts.get(emotion, 0) + 1
    top_emotions = sorted(
        emotion_counts.items(),
        key=lambda item: (-item[1], item[0].casefold()),
    )[:5]

    period_filter = {
        'user': request.user,
        'created_at__date__gte': start_date,
        'created_at__date__lte': today,
    }
    exercise_sessions = UserExerciseSession.objects.filter(
        **period_filter,
        completed=True,
    )
    exercise_stats = exercise_sessions.aggregate(
        total_sessions=Count('id'),
        total_minutes=Sum('duration_minutes'),
    )
    exercise_by_category = list(
        exercise_sessions.values('exercise__category').annotate(
            sessions=Count('id'),
            total_minutes=Sum('duration_minutes'),
        ).order_by('-sessions', 'exercise__category')
    )
    relationship_stats = RelationshipEntry.objects.filter(**period_filter).aggregate(
        energizing=Count('id', filter=Q(emotional_energy='energizing')),
        neutral=Count('id', filter=Q(emotional_energy='neutral')),
        draining=Count('id', filter=Q(emotional_energy='draining')),
    )

    return render(request, 'wellness/analytics.html', {
        'active_nav': 'analytics',
        'period': period,
        'period_days': period_days,
        'mood_stats': mood_stats,
        'trend_data': trend_data,
        'mood_by_day': mood_by_day,
        'top_emotions': top_emotions,
        'chart_data': {
            'trend': trend_data,
            'mood_by_day': mood_by_day,
        },
        'exercise_stats': exercise_stats,
        'exercise_by_category': exercise_by_category,
        'relationship_stats': relationship_stats,
    })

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
def financial_view(request):
    user = request.user
    supported_currencies = {
        'KES': ('KSh', 'Kenyan shilling'),
        'USD': ('$', 'US dollar'),
        'EUR': ('€', 'Euro'),
    }
    if request.method == 'POST' and request.POST.get('action') == 'create_entry':
        try:
            amount = Decimal(request.POST.get('amount', '').strip())
            if not amount.is_finite():
                amount = None
        except (InvalidOperation, ValueError):
            amount = None
        category = request.POST.get('category', '').strip()
        allowed_categories = {
            'Income', 'Housing', 'Food', 'Transportation', 'Health',
            'Savings', 'Entertainment', 'Other',
        }
        currency = request.POST.get('currency', 'KES').upper()
        if amount is None or amount <= 0 or amount > Decimal('9999999999.99') or amount.as_tuple().exponent < -2:
            messages.error(request, 'Enter a valid amount greater than zero with up to two decimal places.')
        elif category not in allowed_categories:
            messages.error(request, 'Choose a valid transaction category.')
        elif currency not in supported_currencies:
            messages.error(request, 'Choose a supported currency.')
        else:
            FinancialEntry.objects.create(
                user=user,
                amount=amount,
                category=category,
                subcategory=request.POST.get('subcategory', '').strip(),
                description=request.POST.get('description', '').strip(),
                currency=currency,
            )
            messages.success(request, 'Transaction added to your planner.')
            return redirect(f"{reverse('wellness:financial')}?currency={currency}")

    display_currency = request.GET.get('currency', 'KES').upper()
    if display_currency not in supported_currencies:
        display_currency = 'KES'
    display_symbol, currency_name = supported_currencies[display_currency]
    all_entries = list(FinancialEntry.objects.filter(user=user, currency=display_currency).order_by('-created_at'))
    today = timezone.localdate()
    total_income = Decimal('0')
    total_savings = Decimal('0')
    total_expenses = Decimal('0')
    spending_by_category = {}
    month_income = Decimal('0')
    month_savings = Decimal('0')
    month_expenses = Decimal('0')

    for entry in all_entries:
        local_dt = timezone.localtime(entry.created_at)
        in_month = (local_dt.year == today.year and local_dt.month == today.month)
        if entry.category == 'Income':
            total_income += entry.amount
            if in_month:
                month_income += entry.amount
        elif entry.category == 'Savings':
            total_savings += entry.amount
            if in_month:
                month_savings += entry.amount
        else:
            total_expenses += entry.amount
            spending_by_category[entry.category] = spending_by_category.get(entry.category, Decimal('0')) + entry.amount
            if in_month:
                month_expenses += entry.amount

    sorted_spending = sorted(spending_by_category.items(), key=lambda item: item[1], reverse=True)
    net_balance = total_income - total_expenses - total_savings
    savings_rate = month_savings / month_income * 100 if month_income else Decimal('0')

    return render(request, 'wellness/financial.html', {
        'active_nav': 'financial',
        'entries': all_entries[:30],
        'total_income': total_income,
        'total_expense': total_expenses,
        'total_savings': total_savings,
        'net_balance': net_balance,
        'display_currency': display_currency,
        'display_symbol': display_symbol,
        'currency_name': currency_name,
        'month_income': month_income,
        'month_expenses': month_expenses,
        'month_savings': month_savings,
        'savings_rate': savings_rate,
        'savings_progress': min(max(float(savings_rate), 0), 100),
        'month_label': timezone.localtime().strftime('%B %Y'),
        'spending_categories': [name for name, _ in sorted_spending],
        'spending_values': [float(value) for _, value in sorted_spending],
        'spending_total': sum(spending_by_category.values(), Decimal('0')),
    })


@login_required
def financial_insights_view(request):
    currencies = {'KES', 'USD', 'EUR'}
    currency = request.GET.get('currency', 'KES').upper()
    if currency not in currencies:
        currency = 'KES'

    today = timezone.localdate()
    current_month_index = today.year * 12 + today.month - 1
    periods = []
    for offset in range(6):
        year, month_index = divmod(current_month_index - offset, 12)
        month = month_index + 1
        last_day = monthrange(year, month)[1]
        end_day = min(today.day, last_day) if offset == 0 else last_day
        month_start = date(year, month, 1)
        periods.append({
            'value': month_start.strftime('%Y-%m'),
            'label': month_start.strftime('%B %Y'),
            'end_date': date(year, month, end_day).isoformat(),
        })
    requested_period = request.GET.get('period')
    selected_period = next(
        (period for period in periods if period['value'] == requested_period),
        periods[0],
    )

    return render(request, 'wellness/financial_insights.html', {
        'active_nav': 'financial_insights',
        'display_currency': currency,
        'financial_periods': periods,
        'selected_period': selected_period,
        'overview_api_url': reverse('financial_ai:overview'),
        'explanation_api_url': reverse('financial_ai:insights_generate'),
    })


@login_required
def delete_financial_entry(request, entry_id):
    if request.method != 'POST':
        return redirect('wellness:financial')

    currency = request.POST.get('currency', '').upper()
    if currency not in {'KES', 'USD', 'EUR'}:
        currency = ''

    entry = FinancialEntry.objects.filter(id=entry_id, user=request.user).first()
    if entry is None:
        messages.error(request, 'That transaction was not found in your account. It may have already been deleted.')
    else:
        entry.delete()
        messages.success(request, 'Financial transaction deleted.')

    if currency:
        return redirect(f"{reverse('wellness:financial')}?currency={currency}")
    return redirect('wellness:financial')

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
    user = request.user
    report_type = request.GET.get('type', 'comprehensive')
    date_range = request.GET.get('range', '30days')
    is_download = request.GET.get('download') == 'true'
    
    # Filter entries
    moods = MoodEntry.objects.filter(user=user)
    if date_range == '30days':
        moods = moods.filter(created_at__gte=timezone.now() - timedelta(days=30))
    elif date_range == '90days':
        moods = moods.filter(created_at__gte=timezone.now() - timedelta(days=90))
    elif date_range == '6months':
        moods = moods.filter(created_at__gte=timezone.now() - timedelta(days=180))
    elif date_range == 'year':
        moods = moods.filter(created_at__gte=timezone.now() - timedelta(days=365))
        
    total_entries = moods.count()
    avg_mood = 0.0
    avg_stress = 0.0
    avg_energy = 0.0
    
    if total_entries > 0:
        avg_mood = round(sum(m.mood_score for m in moods) / total_entries, 1)
        avg_stress = round(sum(m.stress_level for m in moods) / total_entries, 1)
        avg_energy = round(sum(m.energy_level for m in moods) / total_entries, 1)
        
    stats = {
        'total_entries': total_entries,
        'avg_mood': avg_mood,
        'avg_stress': avg_stress,
        'avg_energy': avg_energy,
    }
    
    report_lines = [
        "╔════════════════════════════════════════════════════════════════════════════╗",
        "║                         ZENALYZE MOOD ANALYSIS REPORT                      ║",
        "╚════════════════════════════════════════════════════════════════════════════╝\n",
        f"Generated For: {user.display_title}",
        f"Generated On : {timezone.now().strftime('%B %d, %Y %I:%M %p')}",
        f"Report Period: {date_range.upper()}",
        f"Report Scope : {report_type.upper()}\n",
        "─────────────────────────────────────────────────────────────────────────────",
        "SUMMARY METRICS",
        "─────────────────────────────────────────────────────────────────────────────",
        f"Total Logged Entries   : {total_entries}",
        f"Average Mood Score     : {avg_mood} / 10",
        f"Average Stress Level   : {avg_stress} / 10",
        f"Average Energy Level   : {avg_energy} / 10\n",
        "─────────────────────────────────────────────────────────────────────────────",
        "RECENT OBSERVATIONS",
        "─────────────────────────────────────────────────────────────────────────────"
    ]
    for m in moods[:10]:
        report_lines.append(f"- {m.created_at.strftime('%Y-%m-%d')}: Mood {m.mood_score}/10, Emotion: {m.primary_emotion or 'Neutral'}, Stress: {m.stress_level}/10")
        if m.gratitude:
            report_lines.append(f"  Gratitude: {m.gratitude}")
            
    report_lines.append("\n═════════════════════════════════════════════════════════════════════════════")
    report_lines.append("                    Thank you for using Zenalyze!                            ")
    report_lines.append("═════════════════════════════════════════════════════════════════════════════")
    report_text = "\n".join(report_lines)
    
    if is_download:
        response = HttpResponse(report_text, content_type='text/plain')
        response['Content-Disposition'] = f'attachment; filename="zenalyze-report-{timezone.now().strftime("%Y-%m-%d")}.txt"'
        return response
        
    return render(request, 'wellness/generate_report.html', {
        'stats': stats,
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
            WellnessGoal.objects.create(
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
def update_goal_progress_view(request, goal_id):
    if request.method != 'POST':
        return redirect('wellness:goals')
    goal = get_object_or_404(WellnessGoal, id=goal_id, user=request.user)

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
def toggle_goal_complete_view(request, goal_id):
    if request.method != 'POST':
        return redirect('wellness:goals')
    goal = get_object_or_404(WellnessGoal, id=goal_id, user=request.user)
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
