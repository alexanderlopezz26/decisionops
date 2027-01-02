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


def test_decisionops_i18n_translates_dynamic_day_planning_and_solver_strings():
    repo_root = Path(__file__).resolve().parent.parent
    samples = [
        "Maximizing impact gains 420 points over FIFO. Clearing every case needs 1800 additional minutes at this capacity. 0 cases individually exceed the budget.",
        "For more on-time completions among these plans, consider Protect deadlines (22 on time, 1030 impact points).",
        "The plan maximizes total impact, then prefers less effort. Cases run in FIFO order and may finish after their deadlines.",
        "All selected cases finish by their deadline in this simulation. The plan maximizes their count, then impact, then prefers less effort. Cases run in earliest-deadline order.",
        "Simulated from 120 open cases at 2026-01-15 09:00 UTC. Each case needs one uninterrupted slot in a single shared day.",
        "Deterministic Monte Carlo stress test (200 runs, seed 42)\n          using default ±20% effort uncertainty (no completed execution history yet).",
        "Showing the highest-impact cases not selected in Maximum impact, the exact solver constraint that excluded them, and what would change the decision.",
        "Optimal impact packing (3.83 pts/min; +7728 min before SLA)",
        "Displaced by higher-density packing (1.20 pts/min vs plan avg 2.50 pts/min).",
        "Add +30 min capacity (or free 30 min) to include without displacing current plan.",
        "101 excluded total",
        "First-day capacity — DecisionOps",
    ]
    script = (
        "const fs=require('fs'), vm=require('vm');"
        "const ctx={window:{localStorage:{getItem:()=>null,setItem:()=>{}}},"
        "document:{cookie:'',title:'First-day capacity — DecisionOps',documentElement:{dataset:{}},addEventListener:()=>{}}};"
        "vm.runInNewContext(fs.readFileSync('operations/static/operations/i18n.js','utf8'), ctx);"
        "const samples = " + json.dumps(samples) + ";"
        "const out = samples.map(s => ({src: s, es: ctx.window.DecisionOpsI18n.translateText(s, 'es')}));"
        "console.log(JSON.stringify(out));"
    )
    proc = subprocess.run(["node", "-e", script], cwd=repo_root, capture_output=True, text=True, check=True)
    results = json.loads(proc.stdout)
    for row in results:
        assert row["es"] != row["src"], f"Untranslated string: {row['src']}"
    assert "Proteger plazos (22 a tiempo, 1030 puntos de impacto)" in results[1]["es"]
    assert "0 casos superan individualmente el presupuesto" in results[0]["es"]
    assert "El plan maximiza el impacto total" in results[2]["es"]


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


def test_all_templates_have_spanish_translations_and_no_duplicate_keys():
    import html
    import re

    repo_root = Path(__file__).resolve().parent.parent
    i18n_src = (repo_root / "operations" / "static" / "operations" / "i18n.js").read_text(encoding="utf-8")
    pm_block = i18n_src.split("var PHRASE_MAP = {", 1)[1].split("};", 1)[0]
    keys = re.findall(r'^\s*"([^"]+)"\s*:', pm_block, re.M)
    assert len(keys) == len(set(keys)), "Duplicate keys found in PHRASE_MAP"

    allowlist = {
        "DecisionOps",
        "English",
        "Español",
        "FIFO",
        "Actor",
        "selector.language.aria",
        "selector.theme.aria",
    }

    pure_texts: set[str] = set()
    for tpl in sorted((repo_root / "templates").rglob("*.html")):
        raw = tpl.read_text(encoding="utf-8")
        cleaned = re.sub(r"\{#.*?#\}", " ", raw, flags=re.S)
        cleaned = re.sub(r"\{%\s*if\s+ui_lang\s*==\s*['\"]es['\"]\s*%\}.*?\{%\s*else\s*%\}", " ", cleaned, flags=re.S)
        cleaned = re.sub(r"\{%.*?%\}", "\n", cleaned, flags=re.S)
        cleaned = re.sub(r"\{\{.*?\}\}", "{VAR}", cleaned, flags=re.S)
        for m in re.finditer(r'(?:title|placeholder|aria-label)="([^"]+)"', cleaned):
            val = html.unescape(" ".join(m.group(1).split()))
            if val and "{VAR}" not in val:
                pure_texts.add(val)
        no_script = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", cleaned, flags=re.S | re.I)
        for part in re.split(r"<[^>]+>", no_script):
            for seg in part.splitlines():
                val = html.unescape(" ".join(seg.split()))
                if val and "{VAR}" not in val and re.search(r"[A-Za-z]{2,}", val):
                    pure_texts.add(val)

    candidates = sorted(t for t in pure_texts if t not in allowlist)
    script = (
        "const fs=require('fs'), vm=require('vm');"
        "const ctx={window:{localStorage:{getItem:()=>null,setItem:()=>{}}},"
        "document:{cookie:'',documentElement:{dataset:{}},addEventListener:()=>{}}};"
        "vm.runInNewContext(fs.readFileSync('operations/static/operations/i18n.js','utf8'), ctx);"
        "const arr=" + json.dumps(candidates) + ";"
        "const missing=arr.filter(s => ctx.window.DecisionOpsI18n.translateText(s, 'es') === s);"
        "console.log(JSON.stringify(missing));"
    )
    proc = subprocess.run(["node", "-e", script], cwd=repo_root, capture_output=True, text=True, check=True)
    missing = json.loads(proc.stdout)
    assert missing == [], f"Untranslated template strings in ES: {missing}"


def test_backend_messages_and_error_pages_translate_to_spanish():
    repo_root = Path(__file__).resolve().parent.parent
    samples = [
        "Case assigned to you.",
        "Case returned to the queue.",
        "Case completed.",
        "Case deferred.",
        "Account 'admin' created successfully.",
        "Account 'op1' deactivated.",
        "Account 'op1' updated to Administrator.",
        "Password updated for 'op1'.",
        "Your password has been updated.",
        "Invalid remote access credential.",
        "Administrator privileges are required to manage users.",
        "Passwords do not match.",
        "CSV exceeds the 2 MiB limit.",
        "PostgreSQL unavailable",
        "DecisionOps could not reach its configured PostgreSQL 18.7+ database.",
        "Database unavailable — DecisionOps",
        "Access denied — DecisionOps",
        "Page not found — DecisionOps",
        "Server error — DecisionOps",
        "System & Database — DecisionOps",
        "Connected (18.7)",
        "Workspace accounts (3)",
    ]
    script = (
        "const fs=require('fs'), vm=require('vm');"
        "const ctx={window:{localStorage:{getItem:()=>null,setItem:()=>{}}},"
        "document:{cookie:'',documentElement:{dataset:{}},addEventListener:()=>{}}};"
        "vm.runInNewContext(fs.readFileSync('operations/static/operations/i18n.js','utf8'), ctx);"
        "const arr=" + json.dumps(samples) + ";"
        "const missing=arr.filter(s => ctx.window.DecisionOpsI18n.translateText(s, 'es') === s);"
        "console.log(JSON.stringify(missing));"
    )
    proc = subprocess.run(["node", "-e", script], cwd=repo_root, capture_output=True, text=True, check=True)
    missing = json.loads(proc.stdout)
    assert missing == [], f"Untranslated backend/error strings: {missing}"


@pytest.mark.django_db
def test_ui_preferences_persistence_multiuser_and_db_unavailable_localization(client, tmp_path, monkeypatch):
    from django.contrib.auth import get_user_model
    from django.db.utils import OperationalError
    from django.test import RequestFactory

    from operations.middleware import RuntimeSecurityMiddleware
    from operations.ui_prefs import get_ui_preferences, save_ui_preferences

    monkeypatch.setenv("DECISIONOPS_DATA_DIR", str(tmp_path))

    # Multi-user isolation in ui-preferences.json
    save_ui_preferences(language="es", theme="dark", username="alice")
    save_ui_preferences(language="en", theme="light", username="bob")
    assert get_ui_preferences("alice")["language"] == "es"
    assert get_ui_preferences("alice")["theme"] == "dark"
    assert get_ui_preferences("bob")["language"] == "en"
    assert get_ui_preferences("bob")["theme"] == "light"

    # API endpoint persists language and theme for authenticated user
    User = get_user_model()
    user = User.objects.create_user(username="alice", password="StrongPassword123!")
    client.force_login(user)
    resp = client.post(
        "/api/v1/ui-preferences/",
        data=json.dumps({"language": "es", "theme": "dark"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["language"] == "es"
    assert body["theme"] == "dark"
    assert (tmp_path / "config" / "ui-preferences.json").is_file()

    # Simulate PostgreSQL unavailable (503) — must respect persisted Spanish preference without DB
    mw = RuntimeSecurityMiddleware(lambda req: None)
    rf = RequestFactory()
    html_req = rf.get("/")
    html_resp = mw.process_exception(html_req, OperationalError("connection refused"))
    assert html_resp.status_code == 503
    html_text = html_resp.content.decode("utf-8")
    assert 'lang="es"' in html_text
    assert 'data-default-lang="es"' in html_text

    api_req = rf.get("/api/v1/cases/")
    api_resp = mw.process_exception(api_req, OperationalError("connection refused"))
    assert api_resp.status_code == 503
    api_body = json.loads(api_resp.content.decode("utf-8"))
    assert api_body["code"] == "database_unavailable"
    assert "PostgreSQL no está disponible" in api_body["error"]


def test_launcher_source_uses_localized_strings_for_all_dialogs():
    repo_root = Path(__file__).resolve().parent.parent
    src = (repo_root / "launcher" / "Program.cs").read_text(encoding="utf-8")
    assert "LauncherUiPrefs.DetectOsDefault()" in src
    assert "SyncUiPreferences(" in src
    assert 'LauncherUiPrefs.T("PostgreSQL 18.7+ Connection Profiles"' in src
    assert 'LauncherUiPrefs.T("Remote Access (Cloudflare Tunnel)"' in src
    assert 'LauncherUiPrefs.T("DecisionOps User Accounts & Admin Recovery"' in src
    assert 'LauncherUiPrefs.T("Local connection interrupted"' in src
    assert 'LauncherUiPrefs.T("DecisionOps Status"' in src
    assert 'LauncherUiPrefs.T("DecisionOps System Diagnostics"' in src
    assert "args.HttpStatusCode > 0" in src


def test_operational_planning_messages_and_dpapi_quarantine_recovery(tmp_path, monkeypatch):
    repo_root = Path(__file__).resolve().parent.parent
    samples = [
        "Due date must be on or after the received timestamp.",
        "Shift end must be greater than shift start.",
        "A resource with this code already exists.",
        "Approved and published resource plan as Queue 7.",
        "Queue 7 approved for execution.",
        "Loaded sample backlog (25 valid cases).",
        "Sample operational teams (3) and resources (4) ready.",
        "Case 'CASE-001' created.",
        "Resource 'OP-ALICE' updated.",
        "Saved scenario 'Peak Shift' for side-by-side comparison.",
        "Connector 'SNOW' configured in Read-only mode.",
        "Connector 'SNOW' responded HTTP 200 (12 records detected, 1 attempt(s)).",
        "Connection test failed for 'SNOW': HTTP 401",
        "Remote sync #4 (Import): 3 created, 1 updated, 0 unchanged, 0 rejected.",
        "Simulation sync #5 completed: 2 would create, 1 would update, 0 unchanged.",
        "Simulation preview: 10 valid rows, 1 rejected.",
        "Imported 4 new and 2 updated cases.",
        "Case reassigned.",
        "Execution log entry recorded.",
    ]
    script = (
        "const fs=require('fs'), vm=require('vm');"
        "const ctx={window:{localStorage:{getItem:()=>null,setItem:()=>{}}},"
        "document:{cookie:'',documentElement:{dataset:{}},addEventListener:()=>{}}};"
        "vm.runInNewContext(fs.readFileSync('operations/static/operations/i18n.js','utf8'), ctx);"
        "const arr=" + json.dumps(samples) + ";"
        "const missing=arr.filter(s => ctx.window.DecisionOpsI18n.translateText(s, 'es') === s);"
        "console.log(JSON.stringify(missing));"
    )
    proc = subprocess.run(["node", "-e", script], cwd=repo_root, capture_output=True, text=True, check=True)
    assert json.loads(proc.stdout) == []

    # Verify quarantined DPAPI profile is classified clearly as dpapi_unreadable
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "postgres-profiles.dpapi.unreadable-deadbeef").write_bytes(b"corrupt-dpapi")
    monkeypatch.delenv("DECISIONOPS_PROFILE_QUARANTINED", raising=False)
    diag = cluster.classify_database_error("connection refused", host="127.0.0.1", port=5433, data_dir=tmp_path)
    assert diag["reason_code"] == "dpapi_unreadable"
    assert diag["transient"] is False
    assert "DPAPI" in diag["summary_es"] and "DPAPI" in diag["summary_en"]

