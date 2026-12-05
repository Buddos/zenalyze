from django.contrib.auth import get_user_model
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
                from apps.community.models import ChatBlacklist
                try:
                    entry = ChatBlacklist.objects.filter(user=user, is_active=True).first()
                except (ProgrammingError, OperationalError):
                    entry = None
                if entry and entry.is_currently_suspended():
                    path = request.path_info or request.path
                    if not path.startswith(_SUSPENSION_EXEMPT_PREFIXES):
                        is_api = (
                            request.headers.get('X-Requested-With') == 'XMLHttpRequest'
                            or 'application/json' in request.headers.get('Accept', '')
                            or '/api/' in path
                            or '/send/' in path
                            or '/messages/' in path
                            or '/online-users/' in path
                            or '/poll/' in path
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
            if not last_ping or (now_ts - int(last_ping)) >= 30:
                get_user_model().objects.filter(pk=user.pk).update(last_active=now)
                request.session['_last_active_ping'] = now_ts
        return self.get_response(request)
