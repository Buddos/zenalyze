from django.core.cache import cache


def notifications_context(request):
    if not request.user.is_authenticated:
        return {
            'unread_notifications_count': 0,
            'recent_notifications': [],
            'unread_notifications': 0,
        }

    cache_key = f'ctx_notifs_{request.user.pk}'
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        from apps.notifications.models import Notification
        from django.db.models import Q

        unread_qs = Notification.objects.filter(
            Q(user=request.user) | Q(is_global=True),
            is_read=False
        )
        rows = list(unread_qs.order_by('-created_at')[:6])
        recent = rows[:5]
        count = len(rows) if len(rows) < 6 else unread_qs.count()

        result = {
            'unread_notifications_count': count,
            'unread_notifications': count,
            'recent_notifications': recent,
        }
        cache.set(cache_key, result, 20)
        return result
    except Exception:
        return {
            'unread_notifications_count': 0,
            'unread_notifications': 0,
            'recent_notifications': [],
        }
