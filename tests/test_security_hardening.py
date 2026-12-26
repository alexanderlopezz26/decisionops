import os
import subprocess
import sys

import pytest
from django.core.exceptions import ValidationError

from config.settings import build_database_config
from operations import accounts, views

pytestmark = pytest.mark.django_db


def test_remote_auth_rate_limits_repeated_failures(client):
    views._AUTH_ATTEMPTS.clear()
    for _ in range(views._AUTH_MAX_ATTEMPTS):
        resp = client.post("/remote-auth/", {"credential": "wrong-key"})
        assert resp.status_code == 200
    blocked = client.post("/remote-auth/", {"credential": "wrong-key"})
    assert blocked.status_code == 429
    views._AUTH_ATTEMPTS.clear()


def test_create_workspace_user_rejects_duplicate_cleanly():
    accounts.create_workspace_user(None, username="dup_op", password="StrongPassword!2026", role="operator")
    with pytest.raises(ValidationError):
        accounts.create_workspace_user(None, username="dup_op", password="StrongPassword!2026", role="operator")


def test_https_only_enables_strict_transport_and_hosts():
    env = os.environ.copy()
    env.update(
        {
            "DECISIONOPS_HTTPS_ONLY": "1",
            "DECISIONOPS_ALLOWED_HOSTS": "app.example.com, ops.example.com",
            "DECISIONOPS_DB_ENGINE": "sqlite",
            "DJANGO_SETTINGS_MODULE": "config.settings",
        }
    )
    code = (
        "from django.conf import settings; "
        "assert settings.SECURE_SSL_REDIRECT is True; "
        "assert settings.SESSION_COOKIE_SECURE is True; "
        "assert settings.CSRF_COOKIE_SECURE is True; "
        "assert settings.SECURE_HSTS_SECONDS == 31536000; "
        "assert settings.SECURE_HSTS_PRELOAD is True; "
        "assert 'app.example.com' in settings.ALLOWED_HOSTS; "
        "assert 'https://ops.example.com' in settings.CSRF_TRUSTED_ORIGINS"
    )
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_database_url_parses_postgresql_with_tls():
    cfg = build_database_config({"DATABASE_URL": "postgresql://alice:s3cr3t@db.neon.tech:5432/decisionops"})
    assert cfg["ENGINE"] == "django.db.backends.postgresql"
    assert cfg["HOST"] == "db.neon.tech"
    assert cfg["NAME"] == "decisionops"
    assert cfg["USER"] == "alice"
    assert cfg["OPTIONS"]["sslmode"] == "require"


def test_security_headers_include_permissions_policy_and_coop(client):
    resp = client.get("/healthz/")
    assert resp["Permissions-Policy"] == "camera=(), microphone=(), geolocation=()"
    assert resp["Cross-Origin-Opener-Policy"] == "same-origin"


def test_bootstrap_web_is_idempotent_and_import_template_downloads(client, monkeypatch):
    from django.core.management import call_command

    monkeypatch.setenv("DECISIONOPS_ADMIN_USER", "boot_admin")
    monkeypatch.setenv("DECISIONOPS_ADMIN_PASSWORD", "StrongBootstrap!2026")
    call_command("bootstrap_web", "--seed-sample")
    call_command("bootstrap_web", "--seed-sample")

    assert client.login(username="boot_admin", password="StrongBootstrap!2026")
    tpl = client.get("/imports/template/")
    assert tpl.status_code == 200
    assert b"external_id,category" in tpl.content

    loaded = client.post("/imports/load-sample/")
    assert loaded.status_code == 302
    assert loaded["Location"].startswith("/imports/")


def test_login_rate_limit_and_demo_mode_access(client, settings):
    views._LOGIN_ATTEMPTS.clear()
    accounts.create_workspace_user(None, username="rl_dec_op", password="StrongPassword!2026", role="operator")
    for _ in range(views._LOGIN_MAX_ATTEMPTS):
        resp = client.post("/login/", {"username": "rl_dec_op", "password": "wrong-password"})
        assert resp.status_code == 200
    blocked = client.post("/login/", {"username": "rl_dec_op", "password": "wrong-password"})
    assert blocked.status_code == 429
    views._LOGIN_ATTEMPTS.clear()

    settings.DECISIONOPS_DEMO_MODE = False
    assert client.post("/demo-login/").status_code == 403

    settings.DECISIONOPS_DEMO_MODE = True
    ok = client.post("/demo-login/")
    assert ok.status_code == 302
    assert ok["Location"] == "/"
