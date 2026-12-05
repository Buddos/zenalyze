from datetime import timedelta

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


@login_required
def notifications_view(request):
    user = request.user
    notifications = Notification.objects.filter(
        Q(user=user) | Q(is_global=True)
    ).order_by('-created_at')[:40]

    reminders = UserReminder.objects.filter(user=user, is_active=True)

    return render(request, 'notifications/notifications.html', {
        'notifications': notifications,
        'reminders': reminders,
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
    Notification.objects.filter(user=request.user, is_read=False).update(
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
    reminder_time = request.POST.get('reminder_time')

    if title and reminder_time:
        UserReminder.objects.create(
            user=request.user,
            title=title,
            reminder_type=reminder_type,
            reminder_time=reminder_time,
            is_active=True
        )
        messages.success(request, f"Daily reminder '{title}' saved!")

    return redirect('notifications:notifications')


@login_required
@never_cache
def live_pulse_api(request):
    """Realtime polling endpoint for platform notifications and WhatsApp-style community chat alerts."""
    user = request.user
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
        'latest_community_message': latest_chat_payload,
        'latest_chat_id': latest_chat_id,
    })
