import hashlib
import hmac
from datetime import timedelta

from django.conf import settings
from django.utils import timezone


class LiveKitUnavailableError(RuntimeError):
    pass


def livekit_is_configured():
    url = settings.LIVEKIT_URL
    valid_url = url.startswith('wss://') or (
        settings.DEBUG
        and url.startswith(('ws://localhost', 'ws://127.0.0.1'))
    )
    return bool(
        valid_url
        and settings.LIVEKIT_API_KEY
        and settings.LIVEKIT_API_SECRET
    )


def _opaque_identifier(value):
    return hmac.new(
        settings.LIVEKIT_API_SECRET.encode('utf-8'),
        value.encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()[:32]


def issue_group_room_token(session, user, role, display_name=None):
    if not livekit_is_configured():
        raise LiveKitUnavailableError('Live video is not configured for this service yet.')
    try:
        from livekit import api
    except ImportError as error:
        raise LiveKitUnavailableError('The LiveKit server SDK is unavailable.') from error

    room_name = f'group-{_opaque_identifier(f"room:{session.pk}")}'
    identity = f'member-{_opaque_identifier(f"identity:{session.pk}:{user.pk}")}'
    display_name = display_name or (
        session.facilitator.name
        if role == 'facilitator'
        else user.display_title or 'Participant'
    )
    room_end = session.starts_at + timedelta(minutes=session.duration_minutes)
    ttl_seconds = max(60, int((room_end - timezone.now()).total_seconds()) + 300)
    grant = api.VideoGrants(
        room_join=True,
        room=room_name,
        can_publish=True,
        can_subscribe=True,
        can_publish_data=True,
    )
    return (
        api.AccessToken(settings.LIVEKIT_API_KEY, settings.LIVEKIT_API_SECRET)
        .with_identity(identity)
        .with_name(display_name)
        .with_ttl(timedelta(seconds=ttl_seconds))
        .with_grants(grant)
        .to_jwt()
    )
