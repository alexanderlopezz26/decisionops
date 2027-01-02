"""Production-grade local/portable Waitress WSGI server and launcher CLI bridge for DecisionOps."""
from __future__ import annotations

import argparse
import hmac
import json
import logging
import os
import random
import secrets
import signal
import sys
import threading
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from operations.cluster import (  # noqa: E402
    delete_profile,
    detect_local_postgres,
    ensure_local_pg187_running,
    get_active_profile,
    list_profiles,
    load_or_create_local_secret_key,
    local_pg187_status,
    save_profile,
    set_active_profile,
    test_connection,
)
from operations.remote_access import (  # noqa: E402
    clear_tunnel_config,
    create_or_rotate_remote_credential,
    discover_cloudflared,
    load_remote_credential_record,
    load_tunnel_config,
    revoke_remote_credential,
    save_tunnel_config,
    verify_cloudflared_signature,
)
from operations.runtime_paths import (  # noqa: E402
    ensure_data_layout,
    get_data_dir,
    is_writable_directory,
)


def _apply_runtime_environment(data_dir: Path, *, remote_host: str = "") -> dict[str, Path]:
    """Populate environment variables from DPAPI-protected local profiles without overriding explicit env."""
    layout = ensure_data_layout(data_dir)
    os.environ["DECISIONOPS_DATA_DIR"] = str(layout["root"])
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

    if not os.environ.get("DJANGO_SECRET_KEY"):
        os.environ["DJANGO_SECRET_KEY"] = load_or_create_local_secret_key(layout["root"])

    if not os.environ.get("PGPASSWORD"):
        profiles_path = layout["root"] / "config" / "postgres-profiles.dpapi"
        try:
            active_profile = get_active_profile(profiles_path)
            os.environ.pop("DECISIONOPS_PROFILE_QUARANTINED", None)
        except OSError as exc:
            active_profile = None
            os.environ["DECISIONOPS_PROFILE_QUARANTINED"] = "1"
            logging.getLogger("decisionops.server").warning(
                "DPAPI PostgreSQL profile could not be decrypted and was quarantined: %s",
                type(exc).__name__,
            )
        if active_profile:
            pg_ready = ensure_local_pg187_running(active_profile["host"], active_profile["port"], layout["root"])
            logging.getLogger("decisionops.server").info(
                "Local PostgreSQL check for %s:%s ready=%s",
                active_profile["host"],
                active_profile["port"],
                pg_ready,
            )
            os.environ["PGHOST"] = active_profile["host"]
            os.environ["PGPORT"] = active_profile["port"]
            os.environ["PGDATABASE"] = active_profile["dbname"]
            os.environ["PGUSER"] = active_profile["user"]
            os.environ["PGPASSWORD"] = active_profile["password"]
            if active_profile.get("sslmode"):
                os.environ["PGSSLMODE"] = active_profile["sslmode"]
            if active_profile.get("sslrootcert"):
                os.environ["PGSSLROOTCERT"] = active_profile["sslrootcert"]

    if remote_host:
        os.environ["DECISIONOPS_REMOTE_HOST"] = remote_host

    return layout


class _ControlMiddleware:
    """Intercepts authenticated loopback-only launcher control requests (shutdown + live remote toggle)."""

    def __init__(self, app, token: str, trigger_shutdown, on_deferred_migrate=None):
        self.app = app
        self.token = token
        self.trigger_shutdown = trigger_shutdown
        self._on_deferred_migrate = on_deferred_migrate
        self._migrate_lock = threading.Lock()
        self._migrated = on_deferred_migrate is None

    def _authorized_loopback(self, environ) -> bool:
        remote_addr = (environ.get("REMOTE_ADDR") or "").strip()
        provided = (environ.get("HTTP_X_DECISIONOPS_CONTROL_TOKEN") or "").strip()
        return remote_addr in {"127.0.0.1", "::1"} and bool(self.token) and hmac.compare_digest(provided, self.token)

    def _try_deferred_migrate(self) -> None:
        if self._migrated or self._on_deferred_migrate is None:
            return
        with self._migrate_lock:
            if self._migrated:
                return
            try:
                if self._on_deferred_migrate():
                    self._migrated = True
            except Exception:
                pass

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO")
        method = environ.get("REQUEST_METHOD")

        if path == "/__decisionops_shutdown" and method == "POST":
            if self._authorized_loopback(environ):
                start_response("200 OK", [("Content-Type", "application/json")])
                threading.Timer(0.15, self.trigger_shutdown).start()
                return [b'{"status":"stopping"}']
            start_response("403 Forbidden", [("Content-Type", "application/json")])
            return [b'{"error":"forbidden"}']

        if path == "/__decisionops_remote" and method == "POST":
            if not self._authorized_loopback(environ):
                start_response("403 Forbidden", [("Content-Type", "application/json")])
                return [b'{"error":"forbidden"}']
            try:
                length = int(environ.get("CONTENT_LENGTH") or "0")
                raw = environ["wsgi.input"].read(min(length, 8192)) if length > 0 else b"{}"
                payload = json.loads(raw.decode("utf-8"))
                from operations.middleware import configure_runtime_remote

                enabled = bool(payload.get("enabled", False))
                host = str(payload.get("host") or "").strip().lower()
                cred = payload.get("credential_record")
                configure_runtime_remote(enabled=enabled, host=host, credential_record=cred)
                body = json.dumps({"status": "ok", "enabled": enabled, "host": host}).encode("utf-8")
                start_response("200 OK", [("Content-Type", "application/json")])
                return [body]
            except Exception as exc:
                body = json.dumps({"error": str(exc)}).encode("utf-8")
                start_response("400 Bad Request", [("Content-Type", "application/json")])
                return [body]

        if not self._migrated and path != "/healthz/":
            self._try_deferred_migrate()

        return self.app(environ, start_response)


def _is_transient_db_error(exc: Exception) -> bool:
    text = str(exc).lower()
    non_transient = (
        "password authentication failed",
        "authentication failed",
        "does not exist",
        "permission denied",
        "ssl is required",
        "no pg_hba.conf entry",
    )
    if any(tok in text for tok in non_transient):
        return False
    transient = (
        "starting up",
        "in recovery mode",
        "connection refused",
        "could not connect",
        "connection failed",
        "timeout",
        "timed out",
        "server closed the connection",
        "connection reset",
    )
    return any(tok in text for tok in transient) or exc.__class__.__name__ == "OperationalError"


def wait_for_database_ready(
    data_dir: Path,
    probe_fn,
    *,
    host: str = "127.0.0.1",
    port: str | int = "5433",
    max_attempts: int = 8,
    base_delay: float = 0.5,
    max_delay: float = 4.0,
    sleep_fn=time.sleep,
) -> bool:
    """Retry transient PostgreSQL startup errors with capped exponential backoff and jitter."""
    attempts = max(1, int(max_attempts))
    for attempt in range(attempts):
        try:
            probe_fn()
            return True
        except Exception as exc:
            if attempt + 1 >= attempts or not _is_transient_db_error(exc):
                raise
            if attempt in (0, 2, 5):
                try:
                    ensure_local_pg187_running(host, port, data_dir)
                except Exception:
                    pass
            delay = min(max_delay, base_delay * (2 ** attempt)) + random.uniform(0.0, 0.25)
            sleep_fn(delay)
    return False


def _run_server(args) -> int:
    data_dir = get_data_dir(args.data_dir)
    early_layout = ensure_data_layout(data_dir)
    log_file = early_layout["logs"] / "decisionops-server.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_file, encoding="utf-8")],
    )
    layout = _apply_runtime_environment(data_dir, remote_host=args.remote_host or "")

    import django
    from django.core.management import call_command
    from django.core.wsgi import get_wsgi_application

    django.setup()

    migrations_applied = False
    has_db_config = bool(
        os.environ.get("PGPASSWORD")
        or os.environ.get("DATABASE_URL")
        or os.environ.get("DECISIONOPS_DB_ENGINE") == "sqlite"
    )
    has_saved_profile = (layout["root"] / "config" / "postgres-profiles.dpapi").is_file()
    if has_db_config and has_saved_profile:
        try:
            from django.db import connections
            wait_for_database_ready(
                layout["root"],
                lambda: connections["default"].ensure_connection(),
                host=os.environ.get("PGHOST", "127.0.0.1"),
                port=os.environ.get("PGPORT", "5433"),
                max_attempts=2,
                base_delay=0.4,
            )
            call_command("migrate", "--noinput", verbosity=0)
            migrations_applied = True
        except Exception as exc:
            logging.getLogger("decisionops.server").warning("Migration check deferred: %s", type(exc).__name__)

    from waitress.server import create_server

    control_token = args.control_token or secrets.token_urlsafe(24)
    django_app = get_wsgi_application()

    server_holder: dict = {}

    def trigger_shutdown():
        srv = server_holder.get("server")
        if srv is not None:
            srv.close()
        os._exit(0)

    def deferred_migrate() -> bool:
        from django.db import connections

        connections["default"].ensure_connection()
        call_command("migrate", "--noinput", verbosity=0)
        return True

    wsgi_app = _ControlMiddleware(
        django_app,
        control_token,
        trigger_shutdown,
        on_deferred_migrate=None if (migrations_applied or not has_db_config) else deferred_migrate,
    )

    if has_db_config and has_saved_profile and not migrations_applied:
        def _background_cold_boot_migrate():
            from django.db import connections
            try:
                wait_for_database_ready(
                    layout["root"],
                    lambda: connections["default"].ensure_connection(),
                    host=os.environ.get("PGHOST", "127.0.0.1"),
                    port=os.environ.get("PGPORT", "5433"),
                    max_attempts=8,
                    base_delay=0.5,
                )
                wsgi_app._try_deferred_migrate()
            except Exception:
                pass
            finally:
                connections.close_all()

        threading.Thread(target=_background_cold_boot_migrate, daemon=True).start()
    server = create_server(
        wsgi_app,
        host="127.0.0.1",
        port=int(args.port),
        threads=6,
        channel_timeout=30,
        ident="DecisionOps",
        trusted_proxy="127.0.0.1",
        trusted_proxy_count=1,
        trusted_proxy_headers={"x-forwarded-proto", "x-forwarded-for"},
    )
    server_holder["server"] = server

    def _sig_handler(_signum, _frame):
        trigger_shutdown()

    signal.signal(signal.SIGTERM, _sig_handler)
    signal.signal(signal.SIGINT, _sig_handler)

    try:
        server.run()
    except OSError:
        pass
    return 0


def _print_json(obj: dict) -> int:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


def _handle_list_users(data_dir: Path) -> int:
    try:
        _apply_runtime_environment(data_dir)
        import django
        from django.contrib.auth import get_user_model

        django.setup()
        User = get_user_model()
        rows = [
            {
                "id": u.pk,
                "username": u.username,
                "email": u.email,
                "role": "admin" if (u.is_staff or u.is_superuser) else "operator",
                "is_active": u.is_active,
            }
            for u in User.objects.order_by("-is_staff", "-is_superuser", "username")
        ]
        return _print_json({"ok": True, "users": rows})
    except Exception as exc:
        return _print_json({"ok": False, "error": str(exc), "users": []})


def _handle_create_user(data_dir: Path, payload: dict) -> int:
    try:
        _apply_runtime_environment(data_dir)
        import django
        from django.contrib.auth import get_user_model
        from django.core.exceptions import ValidationError

        django.setup()
        from operations.accounts import create_workspace_user, reset_user_password

        username = str(payload.get("username") or "").strip()
        password = str(payload.get("password") or "")
        role = str(payload.get("role") or "admin").strip().lower()
        email = str(payload.get("email") or "").strip()
        full_name = str(payload.get("full_name") or "").strip()
        reset_existing = bool(payload.get("reset_existing", False))

        User = get_user_model()
        existing = User.objects.filter(username__iexact=username).first()
        if existing and reset_existing:
            reset_user_password(None, existing, password)
            return _print_json({"ok": True, "action": "password_reset", "username": existing.username})

        created = create_workspace_user(
            None,
            username=username,
            password=password,
            role=role if role in {"admin", "operator"} else "operator",
            email=email,
            full_name=full_name,
        )
        return _print_json({
            "ok": True,
            "action": "created",
            "username": created.username,
            "role": "admin" if created.is_staff else "operator",
        })
    except ValidationError as exc:
        return _print_json({"ok": False, "error": " ".join(exc.messages)})
    except Exception as exc:
        return _print_json({"ok": False, "error": str(exc)})


def _run_diagnostics(data_dir: Path) -> dict:
    layout = ensure_data_layout(data_dir)
    pg_info = detect_local_postgres(layout["root"])
    profiles_path = layout["root"] / "config" / "postgres-profiles.dpapi"
    active_id = ""
    profiles: list[dict] = []
    profile_error = ""
    active_test = None
    local_cluster = None
    try:
        active_id, profiles = list_profiles(profiles_path)
        active = get_active_profile(profiles_path)
        if active:
            local_cluster = local_pg187_status(active["host"], active["port"], layout["root"])
            active_test = test_connection(active)
    except OSError as exc:
        profile_error = str(exc)

    cloudflared_path = discover_cloudflared(BASE_DIR, layout["root"])
    cloudflared_signed = bool(cloudflared_path and verify_cloudflared_signature(Path(cloudflared_path)))
    cred_record = load_remote_credential_record(layout["root"])
    tunnel_cfg = load_tunnel_config(layout["root"] / "config" / "cloudflare-tunnel.dpapi")

    return {
        "data_dir": str(layout["root"]),
        "data_dir_writable": is_writable_directory(layout["root"]),
        "postgres": pg_info,
        "local_pg187": local_cluster,
        "active_profile_id": active_id,
        "profiles": profiles,
        "profile_error": profile_error,
        "active_connection": active_test,
        "cloudflared_path": cloudflared_path,
        "cloudflared_signed": cloudflared_signed,
        "remote_credential_configured": bool(cred_record),
        "remote_credential_created_at": cred_record.get("created_at", "") if cred_record else "",
        "tunnel": tunnel_cfg,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DecisionOps Portable Server & Launcher CLI Bridge")
    parser.add_argument("--data-dir", default="", help="Persistent data directory outside app folder")
    parser.add_argument("--port", type=int, default=8000, help="Loopback HTTP port")
    parser.add_argument("--control-token", default="", help="Loopback control token for launcher")
    parser.add_argument("--remote-host", default="", help="Opt-in Cloudflare remote hostname")

    parser.add_argument("--diagnostics-json", action="store_true")
    parser.add_argument("--detect-postgres", action="store_true")
    parser.add_argument("--list-profiles", action="store_true")
    parser.add_argument("--save-profile-json", action="store_true")
    parser.add_argument("--test-profile-json", action="store_true")
    parser.add_argument("--activate-profile", default="")
    parser.add_argument("--delete-profile", default="")
    parser.add_argument("--remote-rotate-credential", action="store_true")
    parser.add_argument("--remote-revoke-credential", action="store_true")
    parser.add_argument("--remote-save-config-json", action="store_true")
    parser.add_argument("--remote-clear-config", action="store_true")
    parser.add_argument("--discover-cloudflared", action="store_true")
    parser.add_argument("--list-users", action="store_true")
    parser.add_argument("--create-user-json", action="store_true")

    args = parser.parse_args(argv)
    data_dir = get_data_dir(args.data_dir)
    ensure_data_layout(data_dir)
    profiles_path = data_dir / "config" / "postgres-profiles.dpapi"

    if args.list_users:
        return _handle_list_users(data_dir)
    if args.create_user_json:
        payload = json.loads(sys.stdin.read() or "{}")
        return _handle_create_user(data_dir, payload)

    if args.diagnostics_json:
        return _print_json(_run_diagnostics(data_dir))
    if args.detect_postgres:
        return _print_json(detect_local_postgres(data_dir))
    if args.list_profiles:
        active_id, profiles = list_profiles(profiles_path)
        return _print_json({"active_id": active_id, "profiles": profiles})
    if args.test_profile_json:
        payload = json.loads(sys.stdin.read() or "{}")
        return _print_json(test_connection(payload))
    if args.save_profile_json:
        payload = json.loads(sys.stdin.read() or "{}")
        saved = save_profile(payload, set_active=True, path=profiles_path)
        return _print_json({"ok": True, "profile": saved})
    if args.activate_profile:
        ok = set_active_profile(args.activate_profile, path=profiles_path)
        return _print_json({"ok": ok})
    if args.delete_profile:
        ok = delete_profile(args.delete_profile, path=profiles_path)
        return _print_json({"ok": ok})
    if args.remote_rotate_credential:
        return _print_json(create_or_rotate_remote_credential(data_dir))
    if args.remote_revoke_credential:
        revoked = revoke_remote_credential(data_dir)
        return _print_json({"ok": True, "revoked": revoked})
    if args.remote_save_config_json:
        payload = json.loads(sys.stdin.read() or "{}")
        saved = save_tunnel_config(payload, data_dir / "config" / "cloudflare-tunnel.dpapi")
        return _print_json({"ok": True, "config": saved})
    if args.remote_clear_config:
        clear_tunnel_config(data_dir / "config" / "cloudflare-tunnel.dpapi")
        return _print_json({"ok": True})
    if args.discover_cloudflared:
        exe = discover_cloudflared(BASE_DIR, data_dir)
        signed = bool(exe and verify_cloudflared_signature(Path(exe)))
        return _print_json({"path": exe, "signed": signed})

    return _run_server(args)


if __name__ == "__main__":
    raise SystemExit(main())
