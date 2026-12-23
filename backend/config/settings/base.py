"""Settings shared by every environment.

All configuration comes from environment variables. Required variables have no
defaults on purpose: a missing value must fail loudly at startup.
"""

from datetime import timedelta
from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()


def ensure_postgres(db_config: dict) -> dict:
    """Ledha runs on PostgreSQL only (never SQLite, not even in tests)."""
    if db_config.get("ENGINE") != "django.db.backends.postgresql":
        raise ImproperlyConfigured(
            f"DATABASE_URL must point to PostgreSQL, got engine {db_config.get('ENGINE')!r}."
        )
    return db_config


# --- Core ---------------------------------------------------------------------

SECRET_KEY = env("SECRET_KEY")
DEBUG = env.bool("DEBUG")
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "rest_framework",
    "drf_spectacular",
    "django_filters",
    "rest_framework_simplejwt.token_blacklist",
    "apps.core",
    "apps.accounts",
    "apps.tenancy",
    "apps.audit",
    "apps.numbering",
    "apps.reference",
    "apps.catalog",
    "apps.parties",
    "apps.inventory",
    "apps.ledger",
]

AUTH_USER_MODEL = "accounts.User"

# --- Authentication and passwords (development plan 3.2.6) ----------------------

# People log in with email or mobile number; ModelBackend keeps username login for admin.
AUTHENTICATION_BACKENDS = [
    "apps.accounts.backends.EmailOrPhoneBackend",
    "django.contrib.auth.backends.ModelBackend",
]

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    # Older algorithms stay so existing hashes still verify (and get upgraded on login).
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
]

_VALIDATORS = "django.contrib.auth.password_validation"
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": f"{_VALIDATORS}.UserAttributeSimilarityValidator",
        "OPTIONS": {"user_attributes": ("full_name", "email", "phone")},
    },
    {"NAME": f"{_VALIDATORS}.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": f"{_VALIDATORS}.CommonPasswordValidator"},
    {"NAME": f"{_VALIDATORS}.NumericPasswordValidator"},
]

# Password reset links (seconds). Each link also stops working once it is used.
PASSWORD_RESET_TIMEOUT = env.int("PASSWORD_RESET_TIMEOUT", default=60 * 60)

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=env.int("JWT_ACCESS_MINUTES", default=15)),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=env.int("JWT_REFRESH_DAYS", default=30)),
    # Every refresh returns a new refresh token and blacklists the old one.
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
    "USER_ID_FIELD": "id",
    "USER_ID_CLAIM": "user_id",
}

# Links in emails (password reset, invites) point to the web app.
FRONTEND_URL = env("FRONTEND_URL")

INVITE_MAX_AGE_DAYS = env.int("INVITE_MAX_AGE_DAYS", default=7)

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.core.request_context.RequestContextMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# --- Data stores --------------------------------------------------------------

DATABASES = {"default": ensure_postgres(env.db("DATABASE_URL"))}
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", default=60)
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True

REDIS_URL = env("REDIS_URL")

# Shared by every process, so throttles count across all workers.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
        "KEY_PREFIX": "ledha",
    }
}

# --- Email ----------------------------------------------------------------------
# EMAIL_URL examples: consolemail:// (dev), smtp+tls://user:pass@host:587

vars().update(env.email_url("EMAIL_URL", default="consolemail://"))
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="Ledha <no-reply@localhost>")

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Internationalisation and time --------------------------------------------
# Times are stored in UTC; frontends convert for display.

LANGUAGE_CODE = "en"
TIME_ZONE = "UTC"
# Decides which day "today" is (e.g. which financial year a new business starts in).
BUSINESS_TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

# --- Static files -------------------------------------------------------------

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# --- API ----------------------------------------------------------------------

REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "apps.core.schema.ErrorAutoSchema",
    # JWT only, and first: a request without a token gets 401 with WWW-Authenticate.
    # Session login exists only for Django admin.
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": "60/min",
        "user": "1200/min",
        "login": "10/min",  # per IP
        "login_account": "20/hour",  # per email/phone being tried
        "register": "10/hour",
        "password_reset": "5/hour",
        "password_reset_account": "5/hour",
        "invite": "30/hour",  # invite preview and accept, per IP
    },
    # Proxies in front of the app that append to X-Forwarded-For. 0 = use the socket
    # address and ignore the header (it can be forged). Set it to match the hosting.
    "NUM_PROXIES": env.int("NUM_PROXIES", default=0),
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_PAGINATION_CLASS": "apps.core.pagination.StandardPagination",
    "DEFAULT_FILTER_BACKENDS": ["django_filters.rest_framework.DjangoFilterBackend"],
    "EXCEPTION_HANDLER": "apps.core.exception_handler.exception_handler",
    # Money travels as strings ("1180.00"), never as JSON numbers.
    "COERCE_DECIMAL_TO_STRING": True,
}

IDEMPOTENCY_TTL_HOURS = 48

# --- Background jobs (Celery) ---------------------------------------------------

CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TIMEZONE = "UTC"
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_BEAT_SCHEDULE = {
    "purge-expired-idempotency-records": {
        "task": "apps.core.tasks.purge_expired_idempotency_records",
        "schedule": 60 * 60,  # hourly
    },
    "flush-expired-tokens": {
        "task": "apps.accounts.tasks.flush_expired_tokens",
        "schedule": 24 * 60 * 60,  # daily
    },
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Ledha API",
    "DESCRIPTION": "Accounting, billing and inventory API for Ledha.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "ENUM_NAME_OVERRIDES": {
        "HealthStatusEnum": "apps.core.serializers.STATUS_CHOICES",
        "AccountTypeEnum": "apps.ledger.models.AccountType",
        "PartyTypeEnum": "apps.parties.models.PartyType",
        "AdjustmentReasonEnum": "apps.inventory.models.AdjustmentReason",
        "MovementTypeEnum": "apps.inventory.models.MovementType",
    },
    "COMPONENT_SPLIT_REQUEST": True,
}
