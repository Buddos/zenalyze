from datetime import date
import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.timesince import timesince
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .models import Notification, UserReminder
from .services import dispatch_group_session_reminders, dispatch_group_session_start_reminders


@login_required
def notifications_view(request):
    user = request.user
    dispatch_group_session_reminders()
    now_local = timezone.localtime()
    notifications = Notification.objects.filter(
        Q(user=user) | Q(is_global=True)
    ).order_by('-created_at')[:40]

    reminders = list(
        UserReminder.objects.filter(user=user, is_active=True).filter(
            Q(reminder_type='custom')
            | Q(is_recurring=True)
            | Q(reminder_date__isnull=True)
            | Q(reminder_date__gt=now_local.date())
            | Q(
                reminder_date=now_local.date(),
                reminder_time__isnull=True,
            )
            | Q(
                reminder_date=now_local.date(),
                reminder_time__gt=now_local.time(),
            )
        ).order_by('reminder_date', 'reminder_time', '-created_at')
    )
    reminders_payload = [
        {
            'id': r.id,
            'title': r.title,
            'type': r.reminder_type,
            'date': r.reminder_date.isoformat() if r.reminder_date else '',
            'time': r.reminder_time.strftime('%H:%M') if r.reminder_time else '',
            'time_display': r.reminder_time.strftime('%I:%M %p') if r.reminder_time else 'All day',
            'is_recurring': r.is_recurring,
            'message': r.message,
        }
        for r in reminders
    ]

    return render(request, 'notifications/notifications.html', {
        'active_nav': 'notifications',
        'notifications': notifications,
        'reminders': reminders,
        'reminders_json': json.dumps(reminders_payload),
        'today_iso': timezone.localdate().isoformat(),
    })


@login_required
@require_POST
def mark_read_view(request, notif_id):
    notif = get_object_or_404(Notification, id=notif_id)
    if notif.user == request.user or notif.is_global:
        notif.is_read = True
        notif.read_at = timezone.now()
        notif.save(update_fields=['is_read', 'read_at'])
        cache.delete(f'ctx_notifs_{request.user.pk}')
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'status': 'ok'})
    return redirect('notifications:notifications')


@login_required
@require_POST
def mark_all_read_view(request):
    Notification.objects.filter(
        Q(user=request.user) | Q(is_global=True),
        is_read=False,
    ).update(
        is_read=True, read_at=timezone.now()
    )
    cache.delete(f'ctx_notifs_{request.user.pk}')
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'status': 'ok'})
    messages.success(request, "All notifications marked as read.")
    return redirect('notifications:notifications')


@login_required
@require_POST
def add_reminder_view(request):
    title = request.POST.get('title', '').strip()
    reminder_type = request.POST.get('reminder_type', 'custom')
    reminder_time = request.POST.get('reminder_time', '').strip() or None
    reminder_date_raw = request.POST.get('reminder_date', '').strip()
    message = request.POST.get('message', '').strip()
    is_recurring = request.POST.get('is_recurring') in ('on', 'true', '1', 'yes')

    parsed_date = None
    if reminder_date_raw:
        try:
            parsed_date = date.fromisoformat(reminder_date_raw)
        except ValueError:
            messages.error(request, 'Enter a valid calendar date for your reminder.')
            return redirect('notifications:notifications')

    if not parsed_date and not is_recurring:
        is_recurring = True

    if title and (reminder_time or parsed_date):
        UserReminder.objects.create(
            user=request.user,
            title=title[:255],
            message=message,
            reminder_type=reminder_type,
            reminder_date=parsed_date,
            reminder_time=reminder_time,
            is_recurring=is_recurring,
            recurrence_pattern='daily' if is_recurring else 'once',
            is_active=True,
        )
        when_label = parsed_date.strftime('%b %d, %Y') if parsed_date else 'Daily'
        messages.success(request, f"Reminder '{title}' scheduled ({when_label}).")
    else:
        messages.error(request, 'Please provide a reminder name and a calendar date or time.')

    return redirect('notifications:notifications')


@login_required
@require_POST
def delete_reminder_view(request, reminder_id):
    reminder = get_object_or_404(UserReminder, id=reminder_id, user=request.user)
    reminder.delete()
    messages.success(request, 'Reminder removed.')
    return redirect('notifications:notifications')


def _dispatch_due_reminders(user):
    """Trigger in-app notifications for due calendar or daily reminders and return triggered list."""
    now_local = timezone.localtime()
    today = now_local.date()
    now_time = now_local.time()
    due_candidates = UserReminder.objects.filter(
        user=user,
        is_active=True,
    ).filter(
        Q(reminder_date=today) | Q(is_recurring=True)
    )
    due_triggered = []
    for rem in due_candidates:
        if rem.last_sent and timezone.localtime(rem.last_sent).date() == today:
            continue
        if rem.reminder_time and rem.reminder_time > now_time:
            continue
        note_msg = rem.message or f'Time for your {rem.get_reminder_type_display().lower()} routine.'
        notif = Notification.objects.create(
            user=user,
            type='reminder',
            title=f'Reminder: {rem.title}',
            message=note_msg,
            link='/notifications/',
            icon='alarm',
        )
        rem.last_sent = timezone.now()
        rem.save(update_fields=['last_sent'])
        due_triggered.append({
            'id': notif.id,
            'title': rem.title,
            'message': note_msg,
        })
    if due_triggered:
        cache.delete(f'ctx_notifs_{user.pk}')
    return due_triggered


@login_required
@never_cache
def live_pulse_api(request):
    """Realtime polling endpoint for platform notifications and WhatsApp-style community chat alerts."""
    user = request.user
    dispatch_group_session_reminders()
    due_triggered = _dispatch_due_reminders(user)
    due_triggered.extend(dispatch_group_session_start_reminders(user))
    unread_qs = Notification.objects.filter(
        Q(user=user) | Q(is_global=True),
        is_read=False,
    )
    rows = list(unread_qs.order_by('-created_at')[:6])
    unread_count = len(rows) if len(rows) < 6 else unread_qs.count()
    notifications_payload = [
        {
            'id': n.id,
            'type': n.type,
            'icon_class': n.icon_class,
            'title': n.title,
            'message': n.message,
            'link': n.link or '#',
            'is_read': n.is_read,
            'time_ago': f'{timesince(n.created_at)} ago',
        }
        for n in rows[:5]
    ]

    all_notifications_payload = None
    if request.GET.get('include_all') == '1':
        all_rows = (
            Notification.objects.filter(Q(user=user) | Q(is_global=True))
            .order_by('-created_at')[:40]
        )
        all_notifications_payload = [
            {
                'id': n.id,
                'type': n.type,
                'icon_class': n.icon_class,
                'title': n.title,
                'message': n.message,
                'link': n.link or '',
                'is_read': n.is_read,
                'time_ago': f'{timesince(n.created_at)} ago',
            }
            for n in all_rows
        ]

    latest_chat_payload = None
    latest_chat_id = 0
    try:
        from apps.community.models import CommunityMessage

        since_chat_raw = request.GET.get('since_chat_id', 0)
        try:
            since_chat_id = int(since_chat_raw)
        except (TypeError, ValueError):
            since_chat_id = 0

        recent_cutoff = timezone.now() - timedelta(seconds=30)
        chat_qs = (
            CommunityMessage.objects.filter(created_at__gte=recent_cutoff)
            .exclude(user=user)
            .select_related('user')
            .order_by('-id')
        )
        if since_chat_id > 0:
            chat_qs = chat_qs.filter(id__gt=since_chat_id)
        latest_msg = chat_qs.first()
        if latest_msg:
            latest_chat_id = latest_msg.id
            sender = latest_msg.user
            sender_name = sender.display_title or sender.username
            latest_chat_payload = {
                'id': latest_msg.id,
                'sender_name': sender_name,
                'sender_initials': sender_name[:1].upper(),
                'sender_avatar': sender.avatar_display_url or '',
                'message': latest_msg.message[:140],
                'url': '/community/chat/',
            }
    except Exception:
        latest_chat_payload = None

    return JsonResponse({
        'status': 'ok',
        'unread_count': unread_count,
        'notifications': notifications_payload,
        'all_notifications': all_notifications_payload,
        'due_reminders': due_triggered,
        'latest_community_message': latest_chat_payload,
        'latest_chat_id': latest_chat_id,
    })
