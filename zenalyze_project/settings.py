"""
Django settings for Zenalyze Platform.
Converted from PHP to Python Django.
"""

from pathlib import Path
import os
import sys
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Load environment variables from .env
load_dotenv(BASE_DIR / '.env')

# Add apps to sys.path
sys.path.insert(0, str(BASE_DIR / 'apps'))

SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY') or 'django-insecure-zenalyze-mental-wellness-platform-2026-key'
SESSION_NOTE_ENCRYPTION_KEY = os.environ.get('SESSION_NOTE_ENCRYPTION_KEY', '')
ANONYMOUS_CHAT_ENCRYPTION_KEY = os.environ.get('ANONYMOUS_CHAT_ENCRYPTION_KEY', '')
LIVEKIT_URL = os.environ.get('LIVEKIT_URL', '').strip().rstrip('/')
LIVEKIT_API_KEY = os.environ.get('LIVEKIT_API_KEY', '').strip()
LIVEKIT_API_SECRET = os.environ.get('LIVEKIT_API_SECRET', '').strip()

debug_setting = os.environ.get('VERCEL_DEBUG', 'False') if os.environ.get('VERCEL') else os.environ.get('DEBUG', 'True')
DEBUG = debug_setting.lower() in ('true', '1', 'yes')

ALLOWED_HOSTS = ['*']

# CSRF trusted origins — required for Vercel / any HTTPS reverse-proxy
CSRF_TRUSTED_ORIGINS = [
    'https://zenalyze-six.vercel.app',
    'https://zenalyze-peach.vercel.app',
    'https://*.vercel.app',
    'http://localhost:8000',
    'http://127.0.0.1:8000',
]
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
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
]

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
DATABASE_URL = os.environ.get('DATABASE_URL')
SUPABASE_DB_PASSWORD = os.environ.get('SUPABASE_DB_PASSWORD')
IS_VERCEL = bool(os.environ.get('VERCEL'))

if DATABASE_URL:
    import dj_database_url
    DATABASES = {
        'default': dj_database_url.config(
            default=DATABASE_URL,
            conn_max_age=600,
            conn_health_checks=True,
        )
    }
    if DATABASES['default'].get('ENGINE') == 'django.db.backends.postgresql':
        DATABASES['default'].setdefault('DISABLE_SERVER_SIDE_CURSORS', True)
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
SUPABASE_URL = os.environ.get('SUPABASE_URL') or 'https://cpmjwdmjgkqxehjkvhgb.supabase.co'
SUPABASE_ANON_KEY = os.environ.get('SUPABASE_ANON_KEY') or os.environ.get('SUPABASE_PUBLISHABLE_KEY') or 'sb_publishable_XVquVHtAOOOi5UDp9N2O7w_RZCHK4uS'
SUPABASE_PROJECT_ID = os.environ.get('SUPABASE_PROJECT_ID') or 'cpmjwdmjgkqxehjkvhgb'
SUPABASE_AUTH_REDIRECT_URL = os.environ.get('SUPABASE_AUTH_REDIRECT_URL', '').strip()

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
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '587'))
EMAIL_USE_TLS = os.environ.get('EMAIL_USE_TLS', 'True').lower() in ('1', 'true', 'yes')
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '').strip() or GMAIL_USER
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '').strip() or GMAIL_APP_PASSWORD
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', '').strip() or GMAIL_USER or 'Zenalyze <noreply@zenalyze.app>'
EMAIL_USE_SSL = os.environ.get('EMAIL_USE_SSL', 'False').lower() in ('1', 'true', 'yes')
if EMAIL_USE_TLS and EMAIL_USE_SSL:
    raise ImproperlyConfigured('Set only one of EMAIL_USE_TLS or EMAIL_USE_SSL.')
if EMAIL_PORT == 587 and EMAIL_USE_SSL:
    raise ImproperlyConfigured('Port 587 requires STARTTLS; set EMAIL_USE_TLS=True and EMAIL_USE_SSL=False.')
if 'test' in sys.argv:
    EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
elif EMAIL_HOST:
    EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
else:
    EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'
