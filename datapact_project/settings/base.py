"""
Shared Django settings for datapact_project.

Never point DJANGO_SETTINGS_MODULE at this module directly. Choose a mode:

    datapact_project.settings.development   (manage.py default)
    datapact_project.settings.production    (wsgi.py / asgi.py default)

Secrets and host names are read from the environment, normally via the
repository-level .env file. See .env.example for the expected variables.

For the full list of settings and their values, see
https://docs.djangoproject.com/en/5.2/ref/settings/
"""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

# Build paths inside the project like this: BASE_DIR / 'subdir'.
# This file is <repo>/datapact_project/settings/base.py, so the repository
# root is three levels up (settings/ -> datapact_project/ -> <repo>).
BASE_DIR = Path(__file__).resolve().parent.parent.parent

# Load <repo>/.env if present. Variables already set in the real environment
# take precedence over values in the file (python-dotenv default).
load_dotenv(BASE_DIR / '.env')


def require_env(name):
    """Return the value of environment variable `name`, or fail loudly.

    Raises ImproperlyConfigured with instructions when the variable is missing
    or blank, so a missing .env is an obvious setup error rather than a silent
    fallback to an insecure default.
    """
    value = os.getenv(name, '').strip()
    if not value:
        raise ImproperlyConfigured(
            f"{name} is not set. Copy .env.example to .env in the project root "
            f"and give {name} a value (see README.md, 'Environment variables')."
        )
    return value


# SECURITY WARNING: keep the secret key used in production secret!
# It is never written in source; it comes from .env / the environment.
SECRET_KEY = require_env('SECRET_KEY')

# DEBUG is intentionally not defined here. development.py sets it to True and
# production.py sets it to False, so neither mode can inherit the wrong value.

# Comma-separated in the environment, e.g. "localhost,127.0.0.1".
# development.py supplies a local fallback; production.py requires a value.
ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv('ALLOWED_HOSTS', '').split(',')
    if host.strip()
]

# No feature calls an external API yet. Read here so that when one does, the
# key already lives in .env rather than in code (A2 Section 1B).
API_KEY = os.getenv('API_KEY', '')


# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.sites',
    'data_quality',
    # After data_quality on purpose: Django's app template loader tries apps
    # in this order, so data_quality's own copies of allauth's templates win.
    'allauth',
    'allauth.account',
    'allauth.socialaccount',
    'allauth.socialaccount.providers.google',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    # Serves everything under STATIC_ROOT. Django's own static handling only
    # works while DEBUG is on, so without this production mode returns 404 for
    # the stylesheet and the site renders unstyled. Must sit directly after
    # SecurityMiddleware. (Section 3, Ashok)
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'allauth.account.middleware.AccountMiddleware',
]

ROOT_URLCONF = 'datapact_project.urls'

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
                'data_quality.context_processors.registration',
            ],
        },
    },
]

WSGI_APPLICATION = 'datapact_project.wsgi.application'


# Database
# https://docs.djangoproject.com/en/5.2/ref/settings/#databases

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
    }
}


# Password validation
# https://docs.djangoproject.com/en/5.2/ref/settings/#auth-password-validators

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


# Authentication (A5.1 Part 1, Tejas)
#
# LOGIN_URL is where @login_required sends an anonymous visitor. It is given
# as a URL *name* rather than a path so the route can move without this
# becoming a silent 404 - a literal '/accounts/login/' here would keep
# "working" by redirecting to a page that no longer exists.
#
# LOGIN_REDIRECT_URL and LOGOUT_REDIRECT_URL are deliberately NOT set here.
# allauth reads the same two settings and defines them in the Google sign-in
# section at the bottom of this file. Setting them in both places means the
# lower one silently wins, so a later edit up here would appear to do nothing.
# AuthSettingsTests asserts all three are present and reversible.
LOGIN_URL = 'data_quality:login'


# Internationalization
# https://docs.djangoproject.com/en/5.2/topics/i18n/

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'UTC'

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/5.2/howto/static-files/

STATIC_URL = 'static/'

# Where collectstatic gathers every app's static/ folder. Generated output, so
# it is git-ignored; run `python manage.py collectstatic` before serving in
# production mode. Application CSS and images live in data_quality/static/,
# found automatically by the app-directories finder. (Section 3, Ashok)
STATIC_ROOT = BASE_DIR / 'staticfiles'

# Default primary key field type
# https://docs.djangoproject.com/en/5.2/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'


# Google sign-in (django-allauth)
# https://docs.allauth.org/en/latest/socialaccount/providers/google.html
#
# The client ID and secret come from the Google Cloud Console and live in .env,
# never in code. Both are optional so the site still starts without them; the
# Google button then simply does not appear.

SITE_ID = 1

AUTHENTICATION_BACKENDS = [
    # Username/password logins (and /admin/) keep working next to Google.
    'django.contrib.auth.backends.ModelBackend',
    'allauth.account.auth_backends.AuthenticationBackend',
]

# Where allauth sends the browser after a Google sign-in or a sign-out. Without
# these it falls back to /accounts/profile/, which does not exist.
LOGIN_REDIRECT_URL = 'data_quality:home'
LOGOUT_REDIRECT_URL = 'data_quality:home'

# Google has already verified the address; this also keeps allauth from trying
# to send a confirmation email, which this project has no mail server for.
ACCOUNT_EMAIL_VERIFICATION = 'none'

# Matching a Google sign-in to an existing account purely by email address is
# OFF. (A5.1 integration, Tejas - this reverses the two settings Part 2
# shipped with, and the reason is specific to this repository rather than a
# general objection to the feature.)
#
# db.sqlite3 is tracked in Git and the seeded demo accounts are superusers
# whose email addresses are real, guessable university addresses. With email
# authentication on, anyone who controls one of those addresses could press
# "Continue with Google" on the deployed site and be signed straight into a
# superuser account, with /admin/ attached - no password needed. The email
# would be genuinely verified by Google, so no amount of provider-side
# checking prevents it; the weak link is that the stored address, not the
# person, is what gets trusted.
#
# With these off, a Google sign-in whose email is unknown to us creates its
# own ordinary account, and one that collides with an existing address is
# sent to allauth's connect/signup page instead of being handed the account.
# Linking Google to an existing login stays possible - it just has to be done
# from inside that account, by someone who could already log into it.
#
# Local email verification is deliberately NOT enabled to compensate: there is
# no mail backend configured, so turning it on would leave new accounts stuck
# waiting for a confirmation message that is never sent.
SOCIALACCOUNT_EMAIL_AUTHENTICATION = False
SOCIALACCOUNT_EMAIL_AUTHENTICATION_AUTO_CONNECT = False

# Public registration (closed for the December 2026 presentation).
#
# Off unless the environment sets DATAPACT_SIGNUP_OPEN=true. While it is off:
# our own /accounts/signup/ shows a "registration is closed" page and refuses
# POSTs with 403, and allauth's adapter reports signup as closed, which is the
# check allauth's social flow makes before it would create an account for a
# first-time Google user. Existing password accounts and Google accounts that
# are already linked still sign in. Nothing about the Google OAuth client
# itself (credentials, callback URL, scopes) changes.
DATAPACT_SIGNUP_OPEN = os.getenv('DATAPACT_SIGNUP_OPEN', 'false').strip().lower() in ('1', 'true', 'yes')
ACCOUNT_ADAPTER = 'data_quality.adapters.DataPactAccountAdapter'

# A6: local text-intelligence model (data_quality/ai/). No secrets here: the
# model is public and downloads by name. The model and the few-shot prompt come
# from the benchmark notebook, llm-test/ai_prototype.ipynb. AI_LOCAL_DEVICE is "auto" (GPU if
# there is one), "cuda" or "cpu". production.py switches the model off unless
# AI_LOCAL_ENABLED is set, because a 1.7B model does not fit a small host.
AI_LOCAL_ENABLED = os.getenv('AI_LOCAL_ENABLED', 'true').strip().lower() in ('1', 'true', 'yes')
AI_LOCAL_MODEL_ID = os.getenv('AI_LOCAL_MODEL_ID', '').strip() or 'HuggingFaceTB/SmolLM2-1.7B-Instruct'
AI_LOCAL_DEVICE = os.getenv('AI_LOCAL_DEVICE', '').strip().lower() or 'auto'
AI_MAX_NEW_TOKENS = 160

# A9: the handbook Q&A page (data_quality/ai/retrieval.py, handbook.py). It
# searches the A8 knowledge base and answers with the local model above, so it
# is off wherever AI_LOCAL_ENABLED is (production's default). The embedding
# model is empty by default, so the page says the handbook is not configured
# until .env names one. A8 compared sentence-transformers/all-MiniLM-L6-v2,
# sentence-transformers/all-mpnet-base-v2 and BAAI/bge-large-en-v1.5 and
# recommends mpnet; A9 was evaluated with MiniLM as a fallback, because mpnet
# was not downloaded (README_AI.md, A9 section).
# RAG_QUERY_PREFIX unset uses the prefix A8 gave that model. RAG_TOP_K is the
# A8 notebook's TOP_K. RAG_CHUNKING "hybrid" is the strategy A9 chose from its
# own retrieval test on the real handbook. RAG_MIN_SCORE: scores below it are
# not shown to the model, and with none left nothing is generated. A8 found no
# cutoff that separates in-scope from out-of-scope questions, so the A9
# evaluation set it to -1 (keep all); the 0.3 default predates that.
RAG_EMBEDDING_MODEL_ID = os.getenv('RAG_EMBEDDING_MODEL_ID', '').strip()
RAG_QUERY_PREFIX = os.getenv('RAG_QUERY_PREFIX')
RAG_EMBEDDING_DEVICE = os.getenv('RAG_EMBEDDING_DEVICE', '').strip().lower() or 'cpu'
RAG_KB_DIR = BASE_DIR / (os.getenv('RAG_KB_DIR', '').strip() or 'rag_system/knowledge_base')
RAG_CHUNKING = os.getenv('RAG_CHUNKING', '').strip().lower() or 'hybrid'
RAG_TOP_K = int(os.getenv('RAG_TOP_K', '').strip() or 3)
RAG_MIN_SCORE = float(os.getenv('RAG_MIN_SCORE', '').strip() or 0.3)

# A6 Part 2.3: the external-API explanation (data_quality/ai/groq_client.py).
# The key lives only in .env; with it blank the Groq button answers "not
# available" and nothing is sent. Values from the file are sent only when they
# are known status codes (groq_client.SAFE_CODES) or NOT_NULL blanks; answers
# are cached for an hour.
GROQ_API_KEY = os.getenv('GROQ_API_KEY', '').strip()
GROQ_MODEL = os.getenv('GROQ_MODEL', '').strip() or 'openai/gpt-oss-20b'
GROQ_TIMEOUT_SECONDS = 20

# Explain requests per signed-in user per rolling hour (both engines). Counted
# from the live AIRequestLog rows each request writes, so every web worker
# sees the same count. Generous on purpose: a booth shares one demo account.
def env_int(name, default):
    """A whole number >= 0 from the environment; the default when unset or not a number,
    so a typo in .env cannot stop the site from starting."""
    try:
        return max(0, int(os.getenv(name, '').strip()))
    except ValueError:
        return default


# 0 switches explanations off (every request gets the limit page).
AI_EXPLAIN_LIMIT_PER_HOUR = env_int('AI_EXPLAIN_LIMIT_PER_HOUR', 40)

# A10: analytics dashboard (data_quality/analytics/). Prices used to work out
# cost_usd when a request is logged. Groq's published price for gpt-oss-20b is
# $0.075 per million input tokens and $0.30 per million output tokens. A local
# request has no bill, so its cost is the electricity it used: GPU watts x time
# x price per kWh. 355 W is an RX 7900 XTX under load; 0.15 $/kWh is an
# assumed Illinois home rate. All four can be changed in .env.
ANALYTICS_GROQ_INPUT_PER_M = float(os.getenv('ANALYTICS_GROQ_INPUT_PER_M', '').strip() or 0.075)
ANALYTICS_GROQ_OUTPUT_PER_M = float(os.getenv('ANALYTICS_GROQ_OUTPUT_PER_M', '').strip() or 0.30)
ANALYTICS_GPU_WATTS = float(os.getenv('ANALYTICS_GPU_WATTS', '').strip() or 355)
ANALYTICS_KWH_PRICE = float(os.getenv('ANALYTICS_KWH_PRICE', '').strip() or 0.15)

GOOGLE_CLIENT_ID = os.getenv('GOOGLE_CLIENT_ID', '').strip()
GOOGLE_CLIENT_SECRET = os.getenv('GOOGLE_CLIENT_SECRET', '').strip()
GOOGLE_OAUTH_CONFIGURED = bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)

SOCIALACCOUNT_PROVIDERS = {
    'google': {
        'SCOPE': ['profile', 'email'],
        'AUTH_PARAMS': {'access_type': 'online'},
    }
}
if GOOGLE_OAUTH_CONFIGURED:
    SOCIALACCOUNT_PROVIDERS['google']['APP'] = {
        'client_id': GOOGLE_CLIENT_ID,
        'secret': GOOGLE_CLIENT_SECRET,
        'key': '',
    }
