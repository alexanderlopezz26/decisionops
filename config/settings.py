import importlib.util
import os
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from django.core.management.utils import get_random_secret_key

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or get_random_secret_key()
DEBUG = os.environ.get("DJANGO_DEBUG") == "1"
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]
CSRF_TRUSTED_ORIGINS: list[str] = []


def _register_host(raw_host: str) -> None:
    host = raw_host.strip().lower()
    if not host or host in {"*", "localhost", "127.0.0.1", "[::1]"}:
        return
    if host not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(host)
    origin = f"https://{host}"
    if origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(origin)


DECISIONOPS_REMOTE_HOST = (os.environ.get("DECISIONOPS_REMOTE_HOST") or "").strip().lower()
if DECISIONOPS_REMOTE_HOST:
    _register_host(DECISIONOPS_REMOTE_HOST)

for _extra_host in (os.environ.get("DECISIONOPS_ALLOWED_HOSTS") or "").split(","):
    _register_host(_extra_host)

_render_host = (os.environ.get("RENDER_EXTERNAL_HOSTNAME") or "").strip().lower()
if _render_host:
    _register_host(_render_host)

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
if importlib.util.find_spec("whitenoise") is not None:
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
    }
DATA_UPLOAD_MAX_MEMORY_SIZE = 3 * 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FILES = 1
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
DECISIONOPS_HTTPS_ONLY = os.environ.get("DECISIONOPS_HTTPS_ONLY") == "1"
DECISIONOPS_DEMO_MODE = os.environ.get("DECISIONOPS_DEMO_MODE") == "1"
if DECISIONOPS_HTTPS_ONLY:
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"


def build_database_config(env: dict[str, str] | None = None) -> dict[str, object]:
    source = os.environ if env is None else env
    db_options: dict[str, object] = {"connect_timeout": 5}
    if source.get("PGSSLMODE"):
        db_options["sslmode"] = source["PGSSLMODE"]
    if source.get("PGSSLROOTCERT"):
        db_options["sslrootcert"] = source["PGSSLROOTCERT"]

    database_url = source.get("DATABASE_URL", "").strip()
    db_engine = source.get("DECISIONOPS_DB_ENGINE", "").strip().lower()
    conn_max_age = int(source.get("DECISIONOPS_DB_CONN_MAX_AGE", "60"))

    if db_engine == "sqlite" or database_url.startswith("sqlite:///"):
        sqlite_path = (
            database_url.removeprefix("sqlite:///")
            if database_url.startswith("sqlite:///")
            else source.get("DECISIONOPS_SQLITE_PATH", str(BASE_DIR / "decisionops.sqlite3"))
        )
        return {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": sqlite_path,
            "OPTIONS": {"timeout": 20},
        }

    if database_url.startswith(("postgres://", "postgresql://")):
        parsed = urlsplit(database_url)
        query = parse_qs(parsed.query)
        url_options = dict(db_options)
        if "sslmode" in query and query["sslmode"]:
            url_options["sslmode"] = query["sslmode"][0]
        elif (parsed.hostname or "") not in {"", "127.0.0.1", "localhost", "::1"}:
            url_options.setdefault("sslmode", "require")
        return {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": unquote(parsed.path.lstrip("/")) or "decisionops",
            "USER": unquote(parsed.username or ""),
            "PASSWORD": unquote(parsed.password or ""),
            "HOST": parsed.hostname or "127.0.0.1",
            "PORT": str(parsed.port or 5432),
            "CONN_MAX_AGE": conn_max_age,
            "CONN_HEALTH_CHECKS": True,
            "OPTIONS": url_options,
        }

    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": source.get("PGDATABASE", "decisionops"),
        "USER": source.get("PGUSER", "decisionops"),
        "PASSWORD": source.get("PGPASSWORD", ""),
        "HOST": source.get("PGHOST", "127.0.0.1"),
        "PORT": source.get("PGPORT", "5432"),
        "CONN_MAX_AGE": conn_max_age,
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": db_options,
    }


DATABASES = {"default": build_database_config()}
