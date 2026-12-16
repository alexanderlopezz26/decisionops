"""Portable runtime paths and external data-directory layout for DecisionOps."""
from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

APP_ROOT = Path(__file__).resolve().parent.parent


def get_data_dir(explicit: str | Path | None = None) -> Path:
    """Resolve persistent data directory outside the portable application folder."""
    if explicit:
        return Path(explicit).expanduser().resolve()
    env_dir = (os.environ.get("DECISIONOPS_DATA_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    local_app_data = (os.environ.get("LOCALAPPDATA") or "").strip()
    if local_app_data:
        return (Path(local_app_data) / "DecisionOps").resolve()
    return (Path.home() / ".decisionops").resolve()


def ensure_data_layout(data_dir: Path | None = None) -> dict[str, Path]:
    """Create and return the standard external data directory layout."""
    root = data_dir if data_dir is not None else get_data_dir()
    layout = {
        "root": root,
        "config": root / "config",
        "logs": root / "logs",
        "backups": root / "backups",
        "tools": root / "tools",
    }
    for path in layout.values():
        path.mkdir(parents=True, exist_ok=True)
    return layout


def is_writable_directory(directory: Path) -> bool:
    """Verify the target directory exists and is writable by the current user."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / f".write-probe-{uuid4().hex}"
        probe.write_bytes(b"ok")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False
