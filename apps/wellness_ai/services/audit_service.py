from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser

from apps.wellness_ai.models import AIActivityLog


def record_ai_activity(
    user: AbstractBaseUser,
    event_type: str,
    *,
    object_id: str = '',
    metadata: dict[str, Any] | None = None,
) -> AIActivityLog:
    if not getattr(user, 'is_authenticated', False):
        raise PermissionError('An authenticated user is required for AI audit events.')
    return AIActivityLog.objects.create(
        user=user,
        event_type=event_type,
        object_id=object_id,
        metadata=metadata or {},
    )
