"""
Django settings for Zenalyze Platform.

"""

from pathlib import Path
import os
import sys
from urllib.parse import urlsplit
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Load environment variables from .env
load_dotenv(BASE_DIR / '.env')

# Add apps to sys.path
sys.path.insert(0, str(BASE_DIR / 'apps'))

IS_VERCEL = bool(os.environ.get('VERCEL'))


def _environment_bool(name, default):
    value = os.environ.get(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {'1', 'true', 'yes', 'on'}:
        return True
    if normalized in {'0', 'false', 'no', 'off', ''}:
        return False
    raise ImproperlyConfigured(f'{name} must be a boolean value.')


def _environment_csv(name):
    return [
        item.strip()
        for item in os.environ.get(name, '').split(',')
        if item.strip()
    ]


DEBUG = (
    _environment_bool('VERCEL_DEBUG', False)
    if IS_VERCEL
    else _environment_bool('DEBUG', True)
)
if IS_VERCEL and DEBUG:
    raise ImproperlyConfigured('DEBUG must be disabled on Vercel.')

SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', '').strip()
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured(
            'Set DJANGO_SECRET_KEY to a unique, random value in production.'
        )
    SECRET_KEY = 'django-insecure-local-development-only-key'
elif not DEBUG and (
    len(SECRET_KEY) < 50
    or len(set(SECRET_KEY)) < 5
    or SECRET_KEY.startswith('django-insecure-')
):
    raise ImproperlyConfigured(
        'DJANGO_SECRET_KEY must be at least 50 characters and contain at least five distinct characters.'
    )

SESSION_NOTE_ENCRYPTION_KEY = os.environ.get(
    'SESSION_NOTE_ENCRYPTION_KEY',
    '',
).strip()
ANONYMOUS_CHAT_ENCRYPTION_KEY = os.environ.get(
    'ANONYMOUS_CHAT_ENCRYPTION_KEY',
    '',
).strip()
LIVEKIT_URL = os.environ.get('LIVEKIT_URL', '').strip().rstrip('/')
LIVEKIT_API_KEY = os.environ.get('LIVEKIT_API_KEY', '').strip()
LIVEKIT_API_SECRET = os.environ.get('LIVEKIT_API_SECRET', '').strip()

if IS_VERCEL:
    if not SESSION_NOTE_ENCRYPTION_KEY.strip():
        raise ImproperlyConfigured(
            'Set SESSION_NOTE_ENCRYPTION_KEY to the stable key used for therapist notes.'
        )
    if not ANONYMOUS_CHAT_ENCRYPTION_KEY.strip():
        raise ImproperlyConfigured(
            'Set ANONYMOUS_CHAT_ENCRYPTION_KEY to the stable key used for anonymous chat.'
        )

ALLOWED_HOSTS = _environment_csv('ALLOWED_HOSTS')
vercel_hostname = os.environ.get('VERCEL_URL', '').strip().strip('/')
if IS_VERCEL and vercel_hostname and vercel_hostname not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(vercel_hostname)
if not ALLOWED_HOSTS:
    if DEBUG:
        ALLOWED_HOSTS = ['localhost', '127.0.0.1']
    else:
        raise ImproperlyConfigured(
            'Set ALLOWED_HOSTS to the exact hostnames served by this deployment.'
        )
if not DEBUG and any(
    '*' in host or host.startswith('.')
    for host in ALLOWED_HOSTS
):
    raise ImproperlyConfigured(
        'Use exact hostnames in ALLOWED_HOSTS; wildcard hosts are not allowed in production.'
    )

# CSRF trusted origins — required for Vercel / any HTTPS reverse-proxy
CSRF_TRUSTED_ORIGINS = _environment_csv('CSRF_TRUSTED_ORIGINS')
if not CSRF_TRUSTED_ORIGINS and DEBUG:
    CSRF_TRUSTED_ORIGINS = [
        'http://localhost:8000',
        'http://127.0.0.1:8000',
    ]
if DEBUG:
    for origin in ('http://localhost:8080', 'http://127.0.0.1:8080'):
        if origin not in CSRF_TRUSTED_ORIGINS:
            CSRF_TRUSTED_ORIGINS.append(origin)
if not DEBUG and any('*' in origin for origin in CSRF_TRUSTED_ORIGINS):
    raise ImproperlyConfigured(
        'Use exact origins in CSRF_TRUSTED_ORIGINS; wildcard origins are not allowed in production.'
    )

SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SECURE_SSL_REDIRECT = _environment_bool('SECURE_SSL_REDIRECT', not DEBUG)
try:
    SECURE_HSTS_SECONDS = int(os.environ.get(
        'SECURE_HSTS_SECONDS',
        '31536000' if not DEBUG else '0',
    ))
except ValueError as error:
    raise ImproperlyConfigured('SECURE_HSTS_SECONDS must be an integer.') from error
if SECURE_HSTS_SECONDS < 0:
    raise ImproperlyConfigured('SECURE_HSTS_SECONDS cannot be negative.')
SECURE_HSTS_INCLUDE_SUBDOMAINS = _environment_bool(
    'SECURE_HSTS_INCLUDE_SUBDOMAINS',
    False,
)
SECURE_HSTS_PRELOAD = _environment_bool('SECURE_HSTS_PRELOAD', False)
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'same-origin'
CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_FAILURE_VIEW = 'apps.accounts.views.csrf_failure_view'
SECURE_CROSS_ORIGIN_OPENER_POLICY = 'same-origin-allow-popups'

# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    
    # Zenalyze Custom Apps
    'apps.accounts.apps.AccountsConfig',
    'apps.core.apps.CoreConfig',
    'apps.wellness.apps.WellnessConfig',
    'apps.wellness_ai.apps.WellnessAIConfig',
    'apps.community.apps.CommunityConfig',
    'apps.quotes.apps.QuotesConfig',
    'apps.therapists.apps.TherapistsConfig',
    'apps.professional_portal.apps.ProfessionalPortalConfig',
    'apps.administration.apps.AdministrationConfig',
    'apps.notifications.apps.NotificationsConfig',
    'apps.zena_ai.apps.ZenaAiConfig',
]

REST_FRAMEWORK = {
    'EXCEPTION_HANDLER': 'apps.wellness_ai.exceptions.wellness_ai_exception_handler',
    'DEFAULT_THROTTLE_RATES': {
        'wellness_ai': '60/hour',
    },
}

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'apps.accounts.middleware.ActiveUserMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'zenalyze_project.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'apps.core.context_processors.theme_context',
                'apps.notifications.context_processors.notifications_context',
            ],
        },
    },
]

WSGI_APPLICATION = 'zenalyze_project.wsgi.application'

# Database
# If DATABASE_URL is provided, connect to Supabase PostgreSQL.
# Otherwise, fall back gracefully to local SQLite for development.
DATABASE_URL = os.environ.get('DATABASE_URL', '').strip() or None
SUPABASE_DB_PASSWORD = os.environ.get('SUPABASE_DB_PASSWORD')

if DATABASE_URL:
    try:
        database_url_scheme = urlsplit(DATABASE_URL).scheme.lower()
    except ValueError as error:
        raise ImproperlyConfigured(
            'DATABASE_URL must be a valid PostgreSQL connection URI.'
        ) from error
    if database_url_scheme in {'http', 'https'}:
        if SUPABASE_DB_PASSWORD:
            DATABASE_URL = None
        else:
            raise ImproperlyConfigured(
                'DATABASE_URL must be a PostgreSQL connection URI, not the Supabase '
                'HTTPS API URL. Use SUPABASE_URL for the API endpoint.'
            )

if DATABASE_URL:
    import dj_database_url
    DATABASES = {
        'default': dj_database_url.config(
            default=DATABASE_URL,
            conn_max_age=0 if IS_VERCEL else 600,
            conn_health_checks=True,
        )
    }
    if DATABASES['default'].get('ENGINE') == 'django.db.backends.postgresql':
        DATABASES['default'].setdefault('DISABLE_SERVER_SIDE_CURSORS', True)
        if IS_VERCEL:
            DATABASES['default'].setdefault('OPTIONS', {})['sslmode'] = 'require'
elif SUPABASE_DB_PASSWORD:
    SUPABASE_DB_HOST = os.environ.get('SUPABASE_DB_HOST')
    SUPABASE_DB_USER = os.environ.get('SUPABASE_DB_USER')
    if not SUPABASE_DB_HOST or not SUPABASE_DB_USER:
        raise ImproperlyConfigured(
            'Set SUPABASE_DB_HOST and SUPABASE_DB_USER from the active Supabase '
            'project connection details, or configure DATABASE_URL.'
        )

    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': os.environ.get('SUPABASE_DB_NAME', 'postgres'),
            'USER': SUPABASE_DB_USER,
            'PASSWORD': SUPABASE_DB_PASSWORD,
            'HOST': SUPABASE_DB_HOST,
            'PORT': os.environ.get('SUPABASE_DB_PORT', '6543'),
            'CONN_MAX_AGE': 0 if IS_VERCEL else 600,
            'CONN_HEALTH_CHECKS': True,
            'OPTIONS': {'sslmode': 'require'},
        }
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }

if IS_VERCEL and DATABASES['default']['ENGINE'] != 'django.db.backends.postgresql':
    raise ImproperlyConfigured(
        'Vercel requires Supabase PostgreSQL. Configure DATABASE_URL or '
        'SUPABASE_DB_PASSWORD in the Vercel project environment variables.'
    )

# Supabase API Configuration
SUPABASE_URL = os.environ.get('SUPABASE_URL', '').strip().rstrip('/')
SUPABASE_ANON_KEY = (
    os.environ.get('SUPABASE_ANON_KEY')
    or os.environ.get('SUPABASE_PUBLISHABLE_KEY')
    or ''
).strip()
SUPABASE_PROJECT_ID = os.environ.get('SUPABASE_PROJECT_ID', '').strip()
SUPABASE_AUTH_REDIRECT_URL = os.environ.get('SUPABASE_AUTH_REDIRECT_URL', '').strip()
if IS_VERCEL and (not SUPABASE_URL or not SUPABASE_ANON_KEY):
    raise ImproperlyConfigured(
        'Set SUPABASE_URL and SUPABASE_ANON_KEY (or SUPABASE_PUBLISHABLE_KEY) on Vercel.'
    )
if IS_VERCEL and not SUPABASE_URL.startswith('https://'):
    raise ImproperlyConfigured('SUPABASE_URL must use HTTPS on Vercel.')

# Google Identity Services uses a public OAuth client ID in the browser.
GOOGLE_CLIENT_ID = os.environ.get('GOOGLE_CLIENT_ID', '').strip()

# Custom User Model
AUTH_USER_MODEL = 'accounts.User'

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {
            'min_length': 6,
        }
    },
]

# Internationalization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Africa/Nairobi'
USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Images)
STATIC_URL = '/static/'
STATICFILES_DIRS = [
    BASE_DIR / 'static',
    ('uploads', BASE_DIR / 'uploads'),
]
STATIC_ROOT = BASE_DIR / 'staticfiles'

# Media files (User uploads, avatars, videos)
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Authentication URLs
LOGIN_URL = '/auth/login/'
LOGIN_REDIRECT_URL = '/dashboard/'
LOGOUT_REDIRECT_URL = '/'

# Fast in-memory per-worker cache to avoid repeated context/lookup queries on Vercel
CACHES = {
    'default': (
        {'BACKEND': 'django.core.cache.backends.dummy.DummyCache'}
        if 'test' in sys.argv
        else {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'zenalyze-default',
        }
    )
}

# Store authenticated sessions in the configured database, which is Supabase PostgreSQL on Vercel.
SESSION_ENGINE = 'django.contrib.sessions.backends.db'
SESSION_COOKIE_AGE = 1800      # 30-minute session timeout (matches legacy PHP)
# Avoid writing django_session on every single GET request; ActiveUserMiddleware slides expiry every 5 mins.
SESSION_SAVE_EVERY_REQUEST = False
SESSION_COOKIE_HTTPONLY = True

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Django SMTP configuration for non-auth transactional mail.
GMAIL_USER = os.environ.get('GMAIL_USER', '').strip()
GMAIL_APP_PASSWORD = os.environ.get('GMAIL_APP_PASSWORD', '').strip()
EMAIL_HOST = os.environ.get('EMAIL_HOST', '').strip()
if not EMAIL_HOST and GMAIL_USER and GMAIL_APP_PASSWORD:
    EMAIL_HOST = 'smtp.gmail.com'
try:
    EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '587'))
except ValueError as error:
    raise ImproperlyConfigured('EMAIL_PORT must be an integer.') from error
EMAIL_USE_TLS = _environment_bool('EMAIL_USE_TLS', True)
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '').strip() or GMAIL_USER
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '').strip() or GMAIL_APP_PASSWORD
DEFAULT_FROM_EMAIL = (
    os.environ.get('DEFAULT_FROM_EMAIL', '').strip()
    or EMAIL_HOST_USER
    or 'Zenalyze <noreply@zenalyze.app>'
)
EMAIL_USE_SSL = _environment_bool('EMAIL_USE_SSL', False)
if EMAIL_USE_TLS and EMAIL_USE_SSL:
    raise ImproperlyConfigured('Set only one of EMAIL_USE_TLS or EMAIL_USE_SSL.')
if EMAIL_PORT == 587 and EMAIL_USE_SSL:
    raise ImproperlyConfigured('Port 587 requires STARTTLS; set EMAIL_USE_TLS=True and EMAIL_USE_SSL=False.')
if not DEBUG and not ('test' in sys.argv) and not (
    EMAIL_HOST and EMAIL_HOST_USER and EMAIL_HOST_PASSWORD
):
    raise ImproperlyConfigured(
        'Configure SMTP credentials for Django transactional email; the console backend is development-only.'
    )
if not DEBUG and not ('test' in sys.argv) and not (EMAIL_USE_TLS or EMAIL_USE_SSL):
    raise ImproperlyConfigured('Enable TLS or SSL for production SMTP.')
if 'test' in sys.argv:
    EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
elif EMAIL_HOST and EMAIL_HOST_USER and EMAIL_HOST_PASSWORD:
    EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
else:
    EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'
