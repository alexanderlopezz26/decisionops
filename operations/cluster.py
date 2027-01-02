"""DPAPI-protected PostgreSQL 18.7+ profiles, discovery, and real health checks."""
from __future__ import annotations

import ctypes
import ipaddress
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
from ctypes import wintypes
from pathlib import Path
from uuid import uuid4

from .runtime_paths import get_data_dir

MAX_PROFILES = 8
MINIMUM_POSTGRESQL = (18, 7)
_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)(?!-)[A-Za-z0-9-]{1,63}(?<!-)(\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))*$"
)
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}


def is_loopback_host(host: str) -> bool:
    cleaned = (host or "").strip().lower()
    if cleaned in _LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(cleaned.strip("[]")).is_loopback
    except ValueError:
        return False


def is_allowed_database_host(host: str) -> bool:
    cleaned = (host or "").strip()
    if not cleaned:
        return False
    if is_loopback_host(cleaned):
        return True
    try:
        ipaddress.ip_address(cleaned.strip("[]"))
        return True
    except ValueError:
        return bool(_HOSTNAME_RE.match(cleaned))


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _windows_dpapi():
    if os.name != "nt":
        raise OSError("Windows DPAPI is only available on Windows.")
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob), wintypes.LPCWSTR,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    crypt.CryptProtectData.restype = wintypes.BOOL
    crypt.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob), ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    crypt.CryptUnprotectData.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    return crypt, kernel


def _blob(data: bytes):
    buffer = ctypes.create_string_buffer(data)
    return _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte))), buffer


def _quarantine_unreadable(path: Path) -> Path | None:
    """Preserve ciphertext that the current Windows user/machine cannot decrypt."""
    if not path.is_file():
        return None
    backup = path.with_name(f"{path.name}.unreadable-{uuid4().hex}")
    try:
        path.replace(backup)
    except OSError:
        return None
    return backup


def protect_bytes(payload: bytes, description: str = "DecisionOps Local Secret") -> bytes:
    if os.name != "nt":
        return payload
    crypt, kernel = _windows_dpapi()
    source, source_buffer = _blob(payload)
    protected = _DataBlob()
    if not crypt.CryptProtectData(
        ctypes.byref(source), description, None, None, None, 0x1, ctypes.byref(protected),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(protected.pbData, protected.cbData)
    finally:
        kernel.LocalFree(protected.pbData)
        del source_buffer


def unprotect_bytes(ciphertext: bytes) -> bytes:
    if os.name != "nt":
        return ciphertext
    crypt, kernel = _windows_dpapi()
    source, source_buffer = _blob(ciphertext)
    plain = _DataBlob()
    if not crypt.CryptUnprotectData(
        ctypes.byref(source), None, None, None, None, 0, ctypes.byref(plain),
    ):
        raise OSError(ctypes.get_last_error(), "Windows DPAPI could not decrypt the protected file.")
    try:
        return ctypes.string_at(plain.pbData, plain.cbData)
    finally:
        kernel.LocalFree(plain.pbData)
        del source_buffer


def write_protected_file(payload: bytes, path: Path, description: str) -> None:
    protected = protect_bytes(payload, description=description)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(protected)
    if os.name != "nt":
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def read_protected_file(path: Path) -> bytes | None:
    if not path.is_file():
        return None
    raw = path.read_bytes()
    try:
        return unprotect_bytes(raw)
    except OSError as exc:
        backup = _quarantine_unreadable(path)
        detail = f" Preserved original ciphertext as {backup.name}." if backup else ""
        raise OSError(
            f"Could not decrypt {path.name} with the current Windows account.{detail}"
        ) from exc


def default_profiles_path(data_dir: Path | None = None) -> Path:
    root = data_dir if data_dir is not None else get_data_dir()
    return root / "config" / "postgres-profiles.dpapi"


def load_or_create_local_secret_key(data_dir: Path | None = None) -> str:
    """Persist a unique local Django SECRET_KEY outside the repo and portable folder."""
    root = data_dir if data_dir is not None else get_data_dir()
    secret_path = root / "config" / "django-secret.dpapi"
    try:
        existing = read_protected_file(secret_path)
        if existing:
            key = existing.decode("utf-8").strip()
            if len(key) >= 50:
                return key
    except OSError:
        pass
    new_key = secrets.token_urlsafe(48)
    write_protected_file(new_key.encode("utf-8"), secret_path, "DecisionOps Django Secret Key")
    return new_key


def _normalize_profile(profile: dict) -> dict:
    host = str(profile.get("host") or "127.0.0.1").strip()
    port_raw = str(profile.get("port") or "5433").strip()
    dbname = str(profile.get("dbname") or "decisionops_local").strip()
    user = str(profile.get("user") or "decisionops_app").strip()
    password = str(profile.get("password") or "")
    sslmode = str(profile.get("sslmode") or ("prefer" if is_loopback_host(host) else "verify-full")).strip().lower()
    sslrootcert = str(profile.get("sslrootcert") or "").strip()
    name = str(profile.get("name") or f"{dbname} ({user}@{host}:{port_raw})").strip()[:80]

    try:
        port_num = int(port_raw)
    except ValueError as exc:
        raise ValueError("Port must be an integer between 1 and 65535.") from exc
    if not 1 <= port_num <= 65535:
        raise ValueError("Port must be an integer between 1 and 65535.")
    if not host or not is_allowed_database_host(host):
        raise ValueError("Host must be loopback, a valid IP address, or a valid hostname.")
    if not dbname or not user:
        raise ValueError("Database name and user are required.")
    if sslmode not in {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}:
        raise ValueError("Unsupported PostgreSQL sslmode.")
    if not is_loopback_host(host) and sslmode in {"disable", "allow"}:
        raise ValueError("External PostgreSQL connections require TLS (prefer/require/verify-ca/verify-full).")

    return {
        "id": str(profile.get("id") or uuid4().hex),
        "name": name,
        "host": host,
        "port": str(port_num),
        "dbname": dbname,
        "user": user,
        "password": password,
        "sslmode": sslmode,
        "sslrootcert": sslrootcert,
        "scope": "local" if is_loopback_host(host) else "external",
    }


def _decode_store(payload: bytes | None) -> dict:
    if not payload:
        return {"version": 1, "active_id": "", "profiles": []}
    data = json.loads(payload.decode("utf-8"))
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("profiles"), list):
        raise ValueError("Invalid PostgreSQL profiles file format.")
    return {
        "version": 1,
        "active_id": str(data.get("active_id") or ""),
        "profiles": [item for item in data["profiles"] if isinstance(item, dict) and item.get("id")],
    }


def _save_store(store: dict, path: Path) -> None:
    payload = json.dumps(store, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    write_protected_file(payload, path, "DecisionOps PostgreSQL Profiles")


def list_profiles(path: Path | None = None) -> tuple[str, list[dict]]:
    """Return (active_id, sanitized_profiles) with passwords stripped."""
    target = path if path is not None else default_profiles_path()
    store = _decode_store(read_protected_file(target))
    sanitized = [{k: v for k, v in item.items() if k != "password"} for item in store["profiles"]]
    return store["active_id"], sanitized


def save_profile(profile: dict, *, set_active: bool = True, path: Path | None = None) -> dict:
    """Create or update a PostgreSQL profile and encrypt it with Windows DPAPI."""
    target = path if path is not None else default_profiles_path()
    normalized = _normalize_profile(profile)
    store = _decode_store(read_protected_file(target))
    existing = [item for item in store["profiles"] if item.get("id") != normalized["id"]]
    previous = next((item for item in store["profiles"] if item.get("id") == normalized["id"]), None)
    if previous and not normalized["password"] and previous.get("password"):
        normalized["password"] = previous["password"]
    profiles = [normalized, *existing][:MAX_PROFILES]
    active_id = normalized["id"] if set_active or not store["active_id"] else store["active_id"]
    if active_id not in {item["id"] for item in profiles}:
        active_id = profiles[0]["id"]
    store["profiles"] = profiles
    store["active_id"] = active_id
    _save_store(store, target)
    return {k: v for k, v in normalized.items() if k != "password"}


def get_active_profile(path: Path | None = None) -> dict | None:
    target = path if path is not None else default_profiles_path()
    store = _decode_store(read_protected_file(target))
    if not store["profiles"]:
        return None
    for item in store["profiles"]:
        if item.get("id") == store["active_id"]:
            return dict(item)
    return dict(store["profiles"][0])


def set_active_profile(profile_id: str, path: Path | None = None) -> bool:
    target = path if path is not None else default_profiles_path()
    store = _decode_store(read_protected_file(target))
    if not any(item.get("id") == profile_id for item in store["profiles"]):
        return False
    store["active_id"] = profile_id
    _save_store(store, target)
    return True


def delete_profile(profile_id: str, path: Path | None = None) -> bool:
    target = path if path is not None else default_profiles_path()
    store = _decode_store(read_protected_file(target))
    remaining = [item for item in store["profiles"] if item.get("id") != profile_id]
    if len(remaining) == len(store["profiles"]):
        return False
    store["profiles"] = remaining
    if store["active_id"] == profile_id:
        store["active_id"] = remaining[0]["id"] if remaining else ""
    _save_store(store, target)
    return True


def _parse_pg_version(text: str) -> tuple[int, int] | None:
    match = re.search(r"(\d+)\.(\d+)", text or "")
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def is_supported_pg_version(version: tuple[int, int] | None) -> bool:
    if not version:
        return False
    major, patch = version
    return major == MINIMUM_POSTGRESQL[0] and patch >= MINIMUM_POSTGRESQL[1]


def detect_local_postgres(data_dir: Path | None = None) -> dict:
    """Detect local PostgreSQL installations and identify 18.7+ compatible binaries."""
    root = data_dir if data_dir is not None else get_data_dir()
    local_app = Path(os.environ.get("LOCALAPPDATA") or root.parent)
    candidate_bins: list[Path] = [
        root / "pg187" / "pgsql" / "bin",
        local_app / "DecisionOps" / "pg187" / "pgsql" / "bin",
        Path(r"C:\Program Files\PostgreSQL\18\bin"),
        Path(r"C:\Program Files\PostgreSQL\19\bin"),
    ]
    which_pg = shutil.which("postgres")
    if which_pg:
        candidate_bins.append(Path(which_pg).resolve().parent)

    seen: set[str] = set()
    installations: list[dict] = []
    compatible_bin = ""

    for bin_dir in candidate_bins:
        resolved = str(bin_dir).lower()
        if resolved in seen:
            continue
        seen.add(resolved)
        exe = bin_dir / ("postgres.exe" if os.name == "nt" else "postgres")
        if not exe.is_file():
            continue
        version_str = ""
        parsed = None
        try:
            proc = subprocess.run(
                [str(exe), "--version"],
                capture_output=True, text=True, timeout=5, check=False,
            )
            version_str = (proc.stdout or proc.stderr or "").strip()
            parsed = _parse_pg_version(version_str)
        except (OSError, subprocess.SubprocessError):
            pass
        compatible = is_supported_pg_version(parsed)
        if compatible and not compatible_bin:
            compatible_bin = str(bin_dir)
        installations.append({
            "bin_dir": str(bin_dir),
            "version_text": version_str,
            "major": parsed[0] if parsed else None,
            "patch": parsed[1] if parsed else None,
            "compatible_18_7": compatible,
        })

    return {
        "compatible_found": bool(compatible_bin),
        "compatible_bin_dir": compatible_bin,
        "minimum_required": f"{MINIMUM_POSTGRESQL[0]}.{MINIMUM_POSTGRESQL[1]}",
        "installations": installations,
    }


def _pg_isready_state(bin_dir: Path | None, host: str, port: str | int) -> str:
    """Return 'ready', 'starting_up', or 'unreachable' using pg_isready when available."""
    import socket

    if bin_dir is not None:
        pg_isready = bin_dir / ("pg_isready.exe" if os.name == "nt" else "pg_isready")
        if pg_isready.is_file():
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                proc = subprocess.run(
                    [str(pg_isready), "-h", str(host), "-p", str(port), "-t", "2"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                    creationflags=creationflags,
                )
                if proc.returncode == 0:
                    return "ready"
                if proc.returncode == 1:
                    return "starting_up"
                return "unreachable"
            except (OSError, subprocess.SubprocessError):
                pass
    try:
        with socket.create_connection((host if host != "localhost" else "127.0.0.1", int(port)), timeout=1.0):
            return "ready"
    except OSError:
        return "unreachable"


def _find_local_pg187_roots(data_dir: Path | None = None) -> list[Path]:
    root = data_dir if data_dir is not None else get_data_dir()
    local_app = Path(os.environ.get("LOCALAPPDATA") or root.parent)
    candidates = [root / "pg187", local_app / "DecisionOps" / "pg187"]
    seen: set[str] = set()
    unique: list[Path] = []
    for cand in candidates:
        key = str(cand).lower()
        if key not in seen:
            seen.add(key)
            unique.append(cand)
    return unique


def local_pg187_status(host: str, port: str | int, data_dir: Path | None = None) -> dict:
    """Inspect local isolated PG 18.7 installation state without mutating data files."""
    if not is_loopback_host(host):
        return {"installed": False, "state": "external"}
    for pg_root in _find_local_pg187_roots(data_dir):
        bin_dir = pg_root / "pgsql" / "bin"
        pg_ctl = bin_dir / ("pg_ctl.exe" if os.name == "nt" else "pg_ctl")
        pg_data = pg_root / "data"
        if pg_ctl.is_file() and (pg_data / "PG_VERSION").is_file():
            state = _pg_isready_state(bin_dir, "127.0.0.1", port)
            pid_file = pg_data / "postmaster.pid"
            stale_pid = pid_file.is_file() and state == "unreachable"
            return {
                "installed": True,
                "state": "running" if state == "ready" else ("starting_up" if state == "starting_up" else "stopped"),
                "pg_root": str(pg_root),
                "stale_pid_detected": stale_pid,
            }
    return {"installed": False, "state": "not_installed"}


def has_quarantined_profiles(data_dir: Path | None = None) -> bool:
    """Return True when the active DPAPI profile file was quarantined as unreadable."""
    if os.environ.get("DECISIONOPS_PROFILE_QUARANTINED") == "1":
        return True
    root = data_dir if data_dir is not None else get_data_dir()
    cfg_dir = root / "config"
    active = cfg_dir / "postgres-profiles.dpapi"
    if active.is_file() or not cfg_dir.is_dir():
        return False
    return any(cfg_dir.glob("postgres-profiles.dpapi.unreadable-*"))


def classify_database_error(
    exc_or_msg: Exception | str,
    host: str = "",
    port: str | int = "",
    data_dir: Path | None = None,
) -> dict:
    """Classify PostgreSQL infrastructure errors clearly without leaking secrets."""
    raw = str(exc_or_msg or "")
    lower = raw.lower()
    local_pg = (
        local_pg187_status(host, port or 5433, data_dir=data_dir)
        if host and is_loopback_host(host)
        else {"installed": False, "state": "external" if host else "unknown"}
    )

    if has_quarantined_profiles(data_dir):
        return {
            "reason_code": "dpapi_unreadable",
            "transient": False,
            "local_pg_state": local_pg.get("state", "unknown"),
            "label_en": "Encrypted credentials unreadable on this account",
            "label_es": "Credenciales cifradas ilegibles en esta cuenta",
            "summary_en": "The DPAPI-protected PostgreSQL profile could not be decrypted on this Windows user or machine and was safely quarantined.",
            "summary_es": "El perfil de PostgreSQL protegido con DPAPI no pudo descifrarse en este usuario o equipo de Windows y fue puesto en cuarentena sin borrar datos.",
            "hint_en": "Open PostgreSQL 18.7+ Profiles in the DecisionOps tray launcher and re-enter your connection credentials; your database data is untouched.",
            "hint_es": "Abre Perfiles PostgreSQL 18.7+ en el lanzador de bandeja de DecisionOps y vuelve a ingresar tus credenciales; los datos de tu base no fueron modificados.",
        }

    if any(
        tok in lower
        for tok in (
            "password authentication failed",
            "authentication failed",
            "fe_sendauth",
            "no pg_hba.conf entry",
            "invalid authorization",
        )
    ) or ("role " in lower and "does not exist" in lower):
        return {
            "reason_code": "invalid_credentials",
            "transient": False,
            "local_pg_state": local_pg.get("state", "unknown"),
            "label_en": "Invalid database credentials",
            "label_es": "Credenciales de base de datos inválidas",
            "summary_en": "PostgreSQL rejected the configured username or password.",
            "summary_es": "PostgreSQL rechazó el usuario o la contraseña configurados.",
            "hint_en": "Verify the active DPAPI PostgreSQL profile credentials in the DecisionOps launcher.",
            "hint_es": "Verifica las credenciales del perfil PostgreSQL protegido con DPAPI en el lanzador de DecisionOps.",
        }

    if any(
        tok in lower
        for tok in (
            "starting up",
            "in recovery mode",
            "consistent recovery state",
            "not yet accepting connections",
        )
    ) or local_pg.get("state") == "starting_up":
        return {
            "reason_code": "starting_up",
            "transient": True,
            "local_pg_state": local_pg.get("state", "starting_up"),
            "label_en": "Database service starting up",
            "label_es": "Servicio de base de datos iniciando",
            "summary_en": "PostgreSQL is still booting or completing crash/WAL recovery after startup.",
            "summary_es": "PostgreSQL aún está iniciando o completando la recuperación WAL tras el arranque.",
            "hint_en": "Wait a few seconds and retry; no data reset is needed.",
            "hint_es": "Espera unos segundos y reintenta; no es necesario restablecer los datos.",
        }

    if any(tok in lower for tok in ("incompatible_postgresql", "requires postgresql")):
        return {
            "reason_code": "incompatible_version",
            "transient": False,
            "local_pg_state": local_pg.get("state", "unknown"),
            "label_en": "Incompatible PostgreSQL version",
            "label_es": "Versión de PostgreSQL incompatible",
            "summary_en": f"Connected PostgreSQL server does not meet the minimum {MINIMUM_POSTGRESQL[0]}.{MINIMUM_POSTGRESQL[1]}+ requirement.",
            "summary_es": f"El servidor PostgreSQL conectado no cumple el requisito mínimo {MINIMUM_POSTGRESQL[0]}.{MINIMUM_POSTGRESQL[1]}+.",
            "hint_en": f"Switch to a PostgreSQL {MINIMUM_POSTGRESQL[0]}.{MINIMUM_POSTGRESQL[1]}+ profile in the launcher.",
            "hint_es": f"Cambia a un perfil PostgreSQL {MINIMUM_POSTGRESQL[0]}.{MINIMUM_POSTGRESQL[1]}+ en el lanzador.",
        }

    if local_pg.get("installed") and local_pg.get("state") == "stopped":
        stale_note_en = " (stale PID file detected after previous shutdown)" if local_pg.get("stale_pid_detected") else ""
        stale_note_es = " (se detectó un archivo PID obsoleto del apagado anterior)" if local_pg.get("stale_pid_detected") else ""
        return {
            "reason_code": "service_stopped",
            "transient": True,
            "local_pg_state": "stopped",
            "stale_pid_detected": bool(local_pg.get("stale_pid_detected")),
            "label_en": "PostgreSQL service stopped",
            "label_es": "Servicio PostgreSQL detenido",
            "summary_en": f"The local isolated PostgreSQL 18.7 service is currently stopped{stale_note_en}.",
            "summary_es": f"El servicio local aislado de PostgreSQL 18.7 está detenido{stale_note_es}.",
            "hint_en": "Start the service from the DecisionOps tray launcher or wait for automatic cold-start recovery.",
            "hint_es": "Inicia el servicio desde el lanzador de bandeja de DecisionOps o espera la recuperación automática en frío.",
        }

    if any(
        tok in lower
        for tok in (
            "timed out",
            "timeout",
            "connection refused",
            "could not connect",
            "connection to server",
            "network is unreachable",
            "name or service not known",
            "getaddrinfo",
        )
    ):
        return {
            "reason_code": "unreachable_timeout",
            "transient": True,
            "local_pg_state": local_pg.get("state", "unknown"),
            "label_en": "Database host not responding",
            "label_es": "El servidor de base de datos no responde",
            "summary_en": "PostgreSQL did not answer within the connection timeout or refused the socket.",
            "summary_es": "PostgreSQL no respondió dentro del tiempo límite o rechazó la conexión.",
            "hint_en": "Verify that the database host, port, firewall, and service status are reachable.",
            "hint_es": "Verifica que el host, puerto, firewall y estado del servicio de base de datos estén accesibles.",
        }

    return {
        "reason_code": "unknown",
        "transient": False,
        "local_pg_state": local_pg.get("state", "unknown"),
        "label_en": "Database connection error",
        "label_es": "Error de conexión a base de datos",
        "summary_en": "DecisionOps could not execute a query against the configured PostgreSQL server.",
        "summary_es": "DecisionOps no pudo ejecutar una consulta en el servidor PostgreSQL configurado.",
        "hint_en": "Inspect System Diagnostics or the DecisionOps launcher logs for details.",
        "hint_es": "Revisa Diagnóstico del sistema o los registros del lanzador de DecisionOps.",
    }


def ensure_local_pg187_running(
    host: str,
    port: str | int,
    data_dir: Path | None = None,
    *,
    startup_timeout: int = 45,
) -> bool:
    """If targeting local isolated PG 18.7 and it is stopped, start it cleanly via pg_ctl."""
    if not is_loopback_host(host):
        return False
    import time

    for pg_root in _find_local_pg187_roots(data_dir):
        bin_dir = pg_root / "pgsql" / "bin"
        pg_ctl = bin_dir / ("pg_ctl.exe" if os.name == "nt" else "pg_ctl")
        pg_data = pg_root / "data"
        if not (pg_ctl.is_file() and (pg_data / "PG_VERSION").is_file()):
            continue

        current_state = _pg_isready_state(bin_dir, "127.0.0.1", port)
        if current_state == "ready":
            return True

        log_path = pg_root / "pg187.log"
        # Use CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP (never combine CREATE_NO_WINDOW
        # with DETACHED_PROCESS, and isolate postgres.exe from parent Ctrl-C / 0xC000013A).
        # Prefer CREATE_BREAKAWAY_FROM_JOB when permitted by the host Windows Job Object.
        base_flags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
        breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
        flag_candidates = [base_flags | breakaway, base_flags] if breakaway else [base_flags]
        wait_seconds = max(15, int(startup_timeout))
        if current_state != "starting_up":
            for creationflags in flag_candidates:
                try:
                    # Detach stdio pipes completely so postgres.exe never blocks pg_ctl or subprocess.run.
                    proc = subprocess.run(
                        [str(pg_ctl), "-D", str(pg_data), "-l", str(log_path), "-w", "-t", str(wait_seconds), "start"],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        close_fds=True,
                        timeout=wait_seconds + 10,
                        check=False,
                        creationflags=creationflags,
                    )
                    if proc.returncode == 0 and _pg_isready_state(bin_dir, "127.0.0.1", port) == "ready":
                        return True
                    logging.getLogger("decisionops.cluster").warning(
                        "pg_ctl start exited with code %s for %s (inspect %s)",
                        proc.returncode,
                        pg_data,
                        log_path,
                    )
                    break
                except (OSError, subprocess.SubprocessError):
                    continue

        # Wait briefly for WAL crash recovery / cold boot to finish accepting connections.
        deadline = time.monotonic() + min(15.0, float(wait_seconds))
        while time.monotonic() < deadline:
            state = _pg_isready_state(bin_dir, "127.0.0.1", port)
            if state == "ready":
                return True
            if state == "unreachable":
                break
            time.sleep(0.5)
        return _pg_isready_state(bin_dir, "127.0.0.1", port) == "ready"

    return _pg_isready_state(None, "127.0.0.1", port) == "ready"


def test_connection(profile: dict) -> dict:
    """Execute a real PostgreSQL query (SELECT version(), current_database(), current_user)."""
    try:
        normalized = _normalize_profile(profile)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    import psycopg

    kwargs = {
        "host": normalized["host"],
        "port": int(normalized["port"]),
        "dbname": normalized["dbname"],
        "user": normalized["user"],
        "password": normalized["password"],
        "connect_timeout": 5,
        "sslmode": normalized["sslmode"],
    }
    if normalized.get("sslrootcert"):
        kwargs["sslrootcert"] = normalized["sslrootcert"]

    try:
        with psycopg.connect(**kwargs) as conn:
            server_version_num = conn.info.server_version
            major = server_version_num // 10000
            patch = server_version_num % 100
            with conn.cursor() as cur:
                cur.execute("SELECT version(), current_database(), current_user")
                version_full, current_db, current_usr = cur.fetchone()
    except Exception as exc:
        return {"ok": False, "error": f"Connection failed ({type(exc).__name__}): {exc}"}

    compatible = is_supported_pg_version((major, patch))
    result = {
        "ok": compatible,
        "connected": True,
        "compatible_18_7": compatible,
        "server_major": major,
        "server_patch": patch,
        "server_version": f"{major}.{patch}",
        "version_full": version_full,
        "database": current_db,
        "user": current_usr,
        "host": normalized["host"],
        "port": normalized["port"],
        "scope": normalized["scope"],
    }
    if not compatible:
        result["error"] = (
            f"Connected to PostgreSQL {major}.{patch}. "
            f"DecisionOps requires PostgreSQL {MINIMUM_POSTGRESQL[0]}.{MINIMUM_POSTGRESQL[1]} or newer 18.x."
        )
    return result
