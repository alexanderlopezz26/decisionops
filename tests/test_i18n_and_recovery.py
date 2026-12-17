import json
import subprocess
from pathlib import Path

import pytest

import decisionops_server
from operations import cluster


def test_decisionops_i18n_dictionary_parity_and_non_empty():
    repo_root = Path(__file__).resolve().parent.parent
    script = (
        "const fs=require('fs'), vm=require('vm');"
        "const ctx={window:{localStorage:{getItem:()=>null,setItem:()=>{}}},"
        "document:{cookie:'',documentElement:{dataset:{}},addEventListener:()=>{}}};"
        "vm.runInNewContext(fs.readFileSync('operations/static/operations/i18n.js','utf8'), ctx);"
        "const {DICT, PHRASE_MAP} = ctx.window.DecisionOpsI18n;"
        "console.log(JSON.stringify({en:Object.keys(DICT.en).sort(),es:Object.keys(DICT.es).sort(),"
        "enEmpty:Object.entries(DICT.en).filter(([,v])=>!String(v).trim()).map(([k])=>k),"
        "esEmpty:Object.entries(DICT.es).filter(([,v])=>!String(v).trim()).map(([k])=>k),"
        "phraseCount:Object.keys(PHRASE_MAP).length}));"
    )
    proc = subprocess.run(["node", "-e", script], cwd=repo_root, capture_output=True, text=True, check=True)
    data = json.loads(proc.stdout)
    assert data["en"] == data["es"]
    assert data["enEmpty"] == []
    assert data["esEmpty"] == []
    assert data["phraseCount"] >= 45


def test_base_template_has_dropdown_selectors_and_icon_assets():
    repo_root = Path(__file__).resolve().parent.parent
    base = (repo_root / "templates" / "base.html").read_text(encoding="utf-8")
    assert 'id="lang-select"' in base
    assert 'id="theme-select"' in base
    assert 'id="theme-toggle"' not in base
    assert "operations/favicon.png" in base
    assert "operations/i18n.js" in base
    assert (repo_root / "launcher" / "DecisionOps.ico").is_file()
    assert (repo_root / "operations" / "static" / "operations" / "favicon.png").is_file()


def test_wait_for_database_ready_retries_transient_errors(tmp_path, monkeypatch):
    calls = {"probe": 0, "sleeps": [], "ensure": 0}
    monkeypatch.setattr(
        decisionops_server,
        "ensure_local_pg187_running",
        lambda _h, _p, _root: calls.__setitem__("ensure", calls["ensure"] + 1) or True,
    )

    def flaky_probe():
        calls["probe"] += 1
        if calls["probe"] < 3:
            raise RuntimeError("the database system is starting up")

    ok = decisionops_server.wait_for_database_ready(
        tmp_path, flaky_probe, max_attempts=5, base_delay=0.05, sleep_fn=lambda d: calls["sleeps"].append(d)
    )
    assert ok is True
    assert calls["probe"] == 3
    assert calls["ensure"] == 1
    assert len(calls["sleeps"]) == 2


def test_wait_for_database_ready_does_not_retry_auth_error(tmp_path):
    calls = {"probe": 0}

    def bad_auth():
        calls["probe"] += 1
        raise RuntimeError("password authentication failed for user decisionops_app")

    with pytest.raises(RuntimeError, match="password authentication failed"):
        decisionops_server.wait_for_database_ready(
            tmp_path, bad_auth, max_attempts=5, base_delay=0.05, sleep_fn=lambda _d: None
        )
    assert calls["probe"] == 1


def test_ensure_local_pg187_detaches_stdio_pipes():
    source = Path(cluster.__file__).read_text(encoding="utf-8")
    assert "stdin=subprocess.DEVNULL" in source
    assert "stdout=subprocess.DEVNULL" in source
    assert "stderr=subprocess.DEVNULL" in source
    assert "capture_output=True" not in source.split("def ensure_local_pg187_running", 1)[1].split("def test_connection", 1)[0]
