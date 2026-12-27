import io
import json
from unittest.mock import patch

import pytest
from django.db.utils import OperationalError
from django.urls import reverse

from decisionops_server import _ControlMiddleware
from operations.cluster import (
    delete_profile,
    detect_local_postgres,
    get_active_profile,
    is_allowed_database_host,
    is_loopback_host,
    is_supported_pg_version,
    list_profiles,
    load_or_create_local_secret_key,
    protect_bytes,
    read_protected_file,
    save_profile,
    set_active_profile,
    test_connection as check_pg_connection,
    unprotect_bytes,
    write_protected_file,
)
from operations.middleware import (
    REMOTE_COOKIE_NAME,
    configure_runtime_remote,
    get_runtime_remote_state,
)
from operations.remote_access import (
    build_tunnel_launch,
    clear_tunnel_config,
    create_or_rotate_remote_credential,
    discover_cloudflared,
    load_remote_credential_record,
    load_tunnel_config,
    revoke_remote_credential,
    save_tunnel_config,
    validate_remote_hostname,
    verify_remote_credential,
)
from operations.runtime_paths import ensure_data_layout, get_data_dir, is_writable_directory


def test_runtime_paths_layout(tmp_path):
    root = get_data_dir(tmp_path / "custom-data")
    layout = ensure_data_layout(root)
    assert layout["root"] == root
    assert all(path.is_dir() for path in layout.values())
    assert is_writable_directory(root)


def test_dpapi_and_quarantine(tmp_path):
    secret = b"decisionops-dpapi-roundtrip-secret"
    protected = protect_bytes(secret)
    assert unprotect_bytes(protected) == secret

    target = tmp_path / "config" / "test.dpapi"
    write_protected_file(secret, target, "Test")
    assert read_protected_file(target) == secret

    if __import__("os").name == "nt":
        target.write_bytes(b"corrupted-not-dpapi-blob")
        with pytest.raises(OSError, match="Could not decrypt"):
            read_protected_file(target)
        assert not target.exists()
        quarantined = list(target.parent.glob("test.dpapi.unreadable-*"))
        assert len(quarantined) == 1


def test_local_secret_key_persistence(tmp_path):
    first = load_or_create_local_secret_key(tmp_path)
    second = load_or_create_local_secret_key(tmp_path)
    assert len(first) >= 50
    assert first == second


def test_postgres_profiles_crud_and_tls_validation(tmp_path):
    store = tmp_path / "config" / "postgres-profiles.dpapi"
    saved = save_profile(
        {"name": "Local PG18.7", "host": "127.0.0.1", "port": "5433", "dbname": "decisionops_local",
         "user": "decisionops_app", "password": "secret-value"},
        path=store,
    )
    assert "password" not in saved
    assert saved["scope"] == "local"

    active_id, profiles = list_profiles(store)
    assert active_id == saved["id"]
    assert len(profiles) == 1 and "password" not in profiles[0]

    active = get_active_profile(store)
    assert active["password"] == "secret-value"

    ext = save_profile(
        {"name": "External", "host": "db.example.com", "port": "5432", "dbname": "decisionops",
         "user": "app", "password": "ext", "sslmode": "verify-full"},
        set_active=False,
        path=store,
    )
    assert ext["scope"] == "external"
    assert set_active_profile(ext["id"], path=store) is True
    assert get_active_profile(store)["id"] == ext["id"]
    assert delete_profile(ext["id"], path=store) is True
    assert get_active_profile(store)["id"] == saved["id"]

    with pytest.raises(ValueError, match="TLS"):
        save_profile(
            {"host": "db.example.com", "port": "5432", "dbname": "db", "user": "u", "sslmode": "disable"},
            path=store,
        )


@pytest.mark.parametrize(("version", "expected"), [
    ((18, 6), False), ((18, 7), True), ((18, 8), True), ((19, 0), False), (None, False),
])
def test_supported_pg_version(version, expected):
    assert is_supported_pg_version(version) is expected


def test_remote_credentials_and_tunnel_config(tmp_path):
    created = create_or_rotate_remote_credential(tmp_path)
    assert created["entropy_bits"] == 256
    record = load_remote_credential_record(tmp_path)
    assert verify_remote_credential(created["credential"], record) is True
    assert verify_remote_credential("wrong-credential", record) is False
    assert revoke_remote_credential(tmp_path) is True
    assert load_remote_credential_record(tmp_path) is None

    cfg_path = tmp_path / "config" / "cloudflare-tunnel.dpapi"
    saved = save_tunnel_config(
        {"enabled": True, "mode": "named", "hostname": "ops.example.com", "token": "cf-token-xyz"},
        path=cfg_path,
    )
    assert saved["has_token"] is True
    assert "token" not in saved
    loaded = load_tunnel_config(cfg_path, include_token=True)
    assert loaded["token"] == "cf-token-xyz"

    args, env = build_tunnel_launch("cloudflared.exe", 8000, loaded)
    assert "cf-token-xyz" not in " ".join(args)
    assert env["TUNNEL_TOKEN"] == "cf-token-xyz"

    q_args, q_env = build_tunnel_launch("cloudflared.exe", 8000, {"mode": "quick"})
    assert "--url" in q_args and "http://127.0.0.1:8000" in q_args
    assert q_env == {}

    clear_tunnel_config(cfg_path)
    assert load_tunnel_config(cfg_path)["enabled"] is False


@pytest.mark.django_db
def test_healthz_system_status_and_503_guard(client, django_user_model, tmp_path, monkeypatch):
    monkeypatch.setenv("DECISIONOPS_DATA_DIR", str(tmp_path))
    resp = client.get(reverse("healthz"))
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    assert "Content-Security-Policy" in resp

    assert client.get(reverse("system-status")).status_code == 302
    operator = django_user_model.objects.create_user(username="sysop", password="local-test-passphrase")
    client.force_login(operator)
    sys_resp = client.get(reverse("system-status"))
    assert sys_resp.status_code == 200
    assert b"System diagnostics" in sys_resp.content

    with patch("operations.views.Case.objects.order_by", side_effect=OperationalError("db down")):
        err_resp = client.get(reverse("backlog"))
        assert err_resp.status_code == 503
        assert b"PostgreSQL unavailable" in err_resp.content


@pytest.mark.django_db
def test_remote_auth_gate_and_https_enforcement(client, tmp_path):
    created = create_or_rotate_remote_credential(tmp_path)
    record = {"hash_hex": created["hash_hex"], "salt_hex": created["salt_hex"]}
    configure_runtime_remote(enabled=True, host="demo.trycloudflare.com", credential_record=record)
    try:
        assert get_runtime_remote_state()["enabled"] is True

        # Non-HTTPS remote request is rejected with 426
        insecure = client.get("/", HTTP_HOST="demo.trycloudflare.com")
        assert insecure.status_code == 426

        # HTTPS remote healthz returns minimal payload
        hz = client.get("/healthz/", HTTP_HOST="demo.trycloudflare.com", HTTP_X_FORWARDED_PROTO="https")
        assert hz.status_code == 200
        assert hz.json() == {"status": "ok"}

        # HTTPS remote API without remote session returns 401
        api = client.get("/api/v1/cases/", HTTP_HOST="demo.trycloudflare.com", HTTP_X_FORWARDED_PROTO="https")
        assert api.status_code == 401

        # HTTPS remote HTML redirects to /remote-auth/
        redir = client.get("/", HTTP_HOST="demo.trycloudflare.com", HTTP_X_FORWARDED_PROTO="https")
        assert redir.status_code == 302
        assert redir.url.startswith("/remote-auth/")

        # Invalid credential rejected
        bad = client.post(
            "/remote-auth/",
            {"credential": "wrong", "next": "/"},
            HTTP_HOST="demo.trycloudflare.com",
            HTTP_X_FORWARDED_PROTO="https",
        )
        assert bad.status_code == 200
        assert b"Invalid remote access credential." in bad.content

        # Valid 256-bit credential sets HttpOnly/Secure cookie and unlocks route (to normal login)
        ok = client.post(
            "/remote-auth/",
            {"credential": created["credential"], "next": "/"},
            HTTP_HOST="demo.trycloudflare.com",
            HTTP_X_FORWARDED_PROTO="https",
        )
        assert ok.status_code == 302
        assert REMOTE_COOKIE_NAME in ok.cookies
        assert ok.cookies[REMOTE_COOKIE_NAME]["httponly"] is True
        assert ok.cookies[REMOTE_COOKIE_NAME]["samesite"] == "Strict"
    finally:
        configure_runtime_remote(enabled=False)


def test_control_middleware_loopback_token():
    called = []

    def dummy_app(environ, start_response):
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [b"app"]

    mw = _ControlMiddleware(dummy_app, "secret-token", lambda: called.append("stop"))
    statuses = []

    def start(status, _headers):
        statuses.append(status)

    # Unauthorized remote toggle rejected
    mw({"PATH_INFO": "/__decisionops_remote", "REQUEST_METHOD": "POST", "REMOTE_ADDR": "127.0.0.1"}, start)
    assert statuses[-1] == "403 Forbidden"

    # Authorized loopback remote toggle succeeds
    payload = json.dumps({"enabled": False, "host": ""}).encode("utf-8")
    mw(
        {
            "PATH_INFO": "/__decisionops_remote",
            "REQUEST_METHOD": "POST",
            "REMOTE_ADDR": "127.0.0.1",
            "HTTP_X_DECISIONOPS_CONTROL_TOKEN": "secret-token",
            "CONTENT_LENGTH": str(len(payload)),
            "wsgi.input": io.BytesIO(payload),
        },
        start,
    )
    assert statuses[-1] == "200 OK"


def test_host_and_remote_validation_helpers(tmp_path):
    assert is_loopback_host("127.0.0.1") is True
    assert is_loopback_host("::1") is True
    assert is_loopback_host("db.example.com") is False
    assert is_allowed_database_host("127.0.0.1") is True
    assert is_allowed_database_host("db.example.com") is True
    assert is_allowed_database_host("") is False
    assert is_allowed_database_host("bad host!") is False

    assert validate_remote_hostname("Ops.Example.COM") == "ops.example.com"
    with pytest.raises(ValueError):
        validate_remote_hostname("localhost")

    bad_conn = check_pg_connection({"host": "127.0.0.1", "port": "99999", "dbname": "db", "user": "u"})
    assert bad_conn["ok"] is False and "Port" in bad_conn["error"]

    detected = detect_local_postgres(tmp_path)
    assert detected["minimum_required"] == "18.7"
    assert isinstance(detected["installations"], list)

    fake_cf = tmp_path / "tools" / "cloudflared.exe"
    fake_cf.parent.mkdir(parents=True, exist_ok=True)
    fake_cf.write_bytes(b"placeholder")
    assert discover_cloudflared(tmp_path / "app", tmp_path) == str(fake_cf)


@pytest.mark.django_db
def test_remote_auth_logout_clears_cookie(client):
    resp = client.post(reverse("remote-auth-logout"))
    assert resp.status_code == 302
    assert resp.url == reverse("remote-auth")
    assert REMOTE_COOKIE_NAME in resp.cookies
    assert resp.cookies[REMOTE_COOKIE_NAME].value == ""
