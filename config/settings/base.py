"""
Shared Django settings for the Slot (demo) device-watch project.

development.py imports everything from here (production.py is still
empty). Which settings module is used is chosen by DJANGO_SETTINGS_MODULE
in .env, which manage.py, asgi.py and wsgi.py read.

Values that differ between machines or are secret (email provider key,
Chord credentials, the MCP bearer token, the public URL) are read from
.env with python-decouple. Django's settings reference:
https://docs.djangoproject.com/en/6.1/ref/settings/
"""

from pathlib import Path
from urllib.parse import urlparse

import dj_database_url
from decouple import config

BASE_DIR = Path(__file__).resolve().parent.parent.parent

SECRET_KEY = config("SECRET_KEY")

# On for local work. Set False anywhere public: the MCP token check and the
# debug static-file handler both follow this. Defaults to on so a checkout
# that has not set the variable behaves as it did before.
DEBUG = config("DEBUG", default=True, cast=bool)

ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]


INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    "chord",
    "notifications",
    "watches",
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'


# Database
DATABASES = {
    'default': dj_database_url.parse(config('DATABASE_URL')),
}


# Password validation
# https://docs.djangoproject.com/en/6.1/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# Internationalization
# https://docs.djangoproject.com/en/6.1/topics/i18n/

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'UTC'

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/6.1/howto/static-files/

STATIC_URL = '/static/'

MAILERS = {
    'default': {
        'BACKEND': 'django.core.mail.backends.console.EmailBackend',
    },
}

# Email notifications
# The backend is picked by name in notifications/email_backends/factory.py.
# It defaults to 'console', which only logs the email and never contacts a
# provider, so a fresh checkout or a test run can't send real email by
# accident. Set EMAIL_BACKEND_NAME=brevo (with BREVO_API_KEY and
# DEFAULT_FROM_EMAIL) to send for real.
EMAIL_BACKEND_NAME = config("EMAIL_BACKEND_NAME", default="console")  # brevo | console
DEFAULT_FROM_NAME = config("DEFAULT_FROM_NAME", default="Slot (demo)")
DEFAULT_FROM_EMAIL = config("DEFAULT_FROM_EMAIL", default="")
BREVO_API_KEY = config("BREVO_API_KEY", default="")

PUBLIC_BASE_URL = config("PUBLIC_BASE_URL", default="http://localhost:8000")  # origin used in email links


ALLOWED_HOSTS = [*ALLOWED_HOSTS, urlparse(PUBLIC_BASE_URL).hostname]

# Railway and ngrok terminate HTTPS and pass the request on to us as plain
# http, so Django thinks the site is http while the browser sends an https
# Origin header. Django's CSRF check compares the two, so without this every
# admin login on the public URL fails with "Origin checking failed".
CSRF_TRUSTED_ORIGINS = [PUBLIC_BASE_URL]


# Chord API
CHORD_API_BASE_URL = config(
    "CHORD_API_BASE_URL",
    default="https://api.chordhq.xyz",
).rstrip("/")
CHORD_API_KEY = config("CHORD_API_KEY", default="")
CHORD_WORKSPACE_ID = config("CHORD_WORKSPACE_ID", default="")
CHORD_TEAMMATE_ID = config("CHORD_TEAMMATE_ID", default="")

MCP_AUTH_TOKEN = config("MCP_AUTH_TOKEN", default="")  # Chord sends it as a Bearer token
