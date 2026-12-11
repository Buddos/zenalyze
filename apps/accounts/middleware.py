from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import OperationalError, ProgrammingError
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone


_SUSPENSION_EXEMPT_PREFIXES = (
    '/auth/logout/',
    '/suspended/',
    '/crisis-help/',
    '/static/',
    '/media/',
    '/favicon.ico',
    '/brand/',
)


class ActiveUserMiddleware:
    """Track live user presence and enforce temporary/permanent platform suspensions."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if user and user.is_authenticated:
            if not getattr(user, 'is_admin_user', False):
                cache_key = f'user_suspended_{user.pk}'
                cached_suspended = cache.get(cache_key)
                entry = None
                if cached_suspended is not False:
                    from apps.community.models import ChatBlacklist
                    try:
                        entry = ChatBlacklist.objects.filter(user=user, is_active=True).first()
                    except (ProgrammingError, OperationalError):
                        entry = None
                    if not (entry and entry.is_currently_suspended()):
                        cache.set(cache_key, False, 20)
                if entry and entry.is_currently_suspended():
                    path = request.path_info or request.path
                    if not path.startswith(_SUSPENSION_EXEMPT_PREFIXES):
                        accept_header = request.headers.get('Accept', '').lower()
                        is_api = (
                            'application/json' in accept_header
                            or '/api/' in path
                            or '/send/' in path
                            or '/messages/' in path
                            or '/online-users/' in path
                            or '/poll/' in path
                            or (
                                request.headers.get('X-Requested-With') == 'XMLHttpRequest'
                                and 'text/html' not in accept_header
                            )
                        )
                        if is_api:
                            return JsonResponse({
                                'status': 'blacklisted',
                                'kicked': True,
                                'is_permanent': entry.is_permanent,
                                'duration_label': entry.remaining_duration_label(),
                                'suspended_until': entry.suspended_until.isoformat() if entry.suspended_until else None,
                                'reason': entry.reason,
                                'message': (
                                    'Your account is permanently blocked pending admin review.'
                                    if entry.is_permanent
                                    else f'Your account is suspended for {entry.remaining_duration_label()}.'
                                ),
                            }, status=403)
                        return redirect(reverse('accounts:suspended'))

            now = timezone.now()
            now_ts = int(now.timestamp())
            last_ping = request.session.get('_last_active_ping')
            if not last_ping or (now_ts - int(last_ping)) >= 60:
                get_user_model().objects.filter(pk=user.pk).update(last_active=now)
                request.session['_last_active_ping'] = now_ts
            else:
                last_touch = request.session.get('_last_session_touch', now_ts)
                if (now_ts - int(last_touch)) >= 300:
                    request.session['_last_session_touch'] = now_ts
                    request.session.modified = True
        return self.get_response(request)
