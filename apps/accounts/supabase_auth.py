import logging
import os

import requests
from django.conf import settings


logger = logging.getLogger(__name__)


class SupabaseAuthError(Exception):
    def __init__(self, message, *, code='', status_code=None):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _request(
    path,
    payload,
    *,
    params=None,
    admin=False,
    method='post',
    access_token='',
    timeout=10,
):
    if getattr(settings, 'EMAIL_BACKEND', '') == 'django.core.mail.backends.locmem.EmailBackend':
        raise SupabaseAuthError(
            'Supabase Auth requests are disabled in the local email-test environment.',
            code='not_configured',
        )

    base_url = getattr(settings, 'SUPABASE_URL', '').rstrip('/')
    if admin:
        api_key = (
            os.environ.get('SUPABASE_SERVICE_ROLE_KEY')
            or os.environ.get('SUPABASE_SECRET_KEY')
            or os.environ.get('SUPABASE_SERVICE_KEY')
            or ''
        ).strip()
    else:
        api_key = getattr(settings, 'SUPABASE_ANON_KEY', '').strip()

    if not base_url or not api_key:
        raise SupabaseAuthError('Supabase Auth is not configured.', code='not_configured')

    try:
        request = getattr(requests, method)
        response = request(
            f'{base_url}/auth/v1/{path.lstrip("/")}',
            params=params,
            json=payload,
            headers={
                'apikey': api_key,
                'Authorization': f'Bearer {access_token or api_key}',
                'Content-Type': 'application/json',
            },
            timeout=timeout,
        )
    except requests.RequestException as error:
        logger.warning(
            'Supabase Auth request failed before receiving a response '
            '(path=%s, error_type=%s): %s',
            path,
            type(error).__name__,
            error,
        )
        raise SupabaseAuthError(
            'Supabase Auth is temporarily unavailable.',
            code='service_unavailable',
        ) from error

    try:
        data = response.json()
    except ValueError:
        data = {}

    if not isinstance(data, dict):
        data = {}
    if response.status_code >= 400:
        message = data.get('msg') or data.get('message') or data.get('error_description')
        code = data.get('code') or data.get('error') or ''
        raise SupabaseAuthError(
            str(message or 'Supabase Auth rejected the request.'),
            code=str(code),
            status_code=response.status_code,
        )
    return data


def sign_up(email, password, metadata, redirect_to):
    return _request(
        'signup',
        {'email': email, 'password': password, 'data': metadata},
        params={'redirect_to': redirect_to},
        timeout=30,
    )


def resend_signup_confirmation(email, redirect_to):
    return _request(
        'resend',
        {'type': 'signup', 'email': email},
        params={'redirect_to': redirect_to},
    )


def sign_in_with_password(email, password):
    return _request(
        'token',
        {'email': email, 'password': password},
        params={'grant_type': 'password'},
    )


def verify_otp(token_hash, token_type):
    return _request('verify', {'token_hash': token_hash, 'type': token_type})


def request_password_reset(email, redirect_to):
    return _request('recover', {'email': email}, params={'redirect_to': redirect_to})


def create_confirmed_legacy_user(user, password):
    return _request(
        'admin/users',
        {
            'email': user.email,
            'password': password,
            'email_confirm': True,
            'user_metadata': {
                'full_name': user.full_name or user.username,
                'username': user.username,
            },
        },
        admin=True,
    )


def update_user_password(supabase_auth_id, password):
    return _request(
        f'admin/users/{supabase_auth_id}',
        {'password': password},
        admin=True,
    )


def update_password(access_token, password):
    return _request(
        'user',
        {'password': password},
        method='put',
        access_token=access_token,
    )
