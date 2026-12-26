import os
from pathlib import Path

from django.core.management.utils import get_random_secret_key

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or get_random_secret_key()
DEBUG = os.environ.get("DJANGO_DEBUG") == "1"
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]
CSRF_TRUSTED_ORIGINS: list[str] = []
DECISIONOPS_REMOTE_HOST = (os.environ.get("DECISIONOPS_REMOTE_HOST") or "").strip().lower()
if DECISIONOPS_REMOTE_HOST:
    ALLOWED_HOSTS.append(DECISIONOPS_REMOTE_HOST)
    CSRF_TRUSTED_ORIGINS.append(f"https://{DECISIONOPS_REMOTE_HOST}")
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
ROOT_URLCONF = "config.urls"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{validator}"}
    for validator in ("UserAttributeSimilarityValidator", "MinimumLengthValidator", "CommonPasswordValidator",
                      "NumericPasswordValidator")
]
INSTALLED_APPS = [
    "django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions",
    "django.contrib.staticfiles", "django.contrib.messages", "operations",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "operations.middleware.RuntimeSecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "operations.middleware.ImportSizeMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": ["django.contrib.auth.context_processors.auth", "django.template.context_processors.request",
                                       "django.contrib.messages.context_processors.messages",
                                       "operations.ui_prefs.ui_preferences_context"]},
}]
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DATA_UPLOAD_MAX_MEMORY_SIZE = 3 * 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FILES = 1
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
if os.environ.get("DECISIONOPS_HTTPS_ONLY") == "1":
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True

_DB_OPTIONS: dict[str, object] = {"connect_timeout": 5}
if os.environ.get("PGSSLMODE"):
    _DB_OPTIONS["sslmode"] = os.environ["PGSSLMODE"]
if os.environ.get("PGSSLROOTCERT"):
    _DB_OPTIONS["sslrootcert"] = os.environ["PGSSLROOTCERT"]

_DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
_DB_ENGINE = os.environ.get("DECISIONOPS_DB_ENGINE", "").strip().lower()
_CONN_MAX_AGE = int(os.environ.get("DECISIONOPS_DB_CONN_MAX_AGE", "60"))

if _DB_ENGINE == "sqlite" or _DATABASE_URL.startswith("sqlite:///"):
    _sqlite_path = (
        _DATABASE_URL.removeprefix("sqlite:///")
        if _DATABASE_URL.startswith("sqlite:///")
        else os.environ.get("DECISIONOPS_SQLITE_PATH", str(BASE_DIR / "decisionops.sqlite3"))
    )
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": _sqlite_path,
        "OPTIONS": {"timeout": 20},
    }}
else:
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("PGDATABASE", "decisionops"),
        "USER": os.environ.get("PGUSER", "decisionops"),
        "PASSWORD": os.environ.get("PGPASSWORD", ""),
        "HOST": os.environ.get("PGHOST", "127.0.0.1"),
        "PORT": os.environ.get("PGPORT", "5432"),
        "CONN_MAX_AGE": _CONN_MAX_AGE,
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": _DB_OPTIONS,
    }}
