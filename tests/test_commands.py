import csv
from io import StringIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import NotSupportedError, OperationalError


def test_generate_cases_does_not_overwrite_output(tmp_path):
    output = tmp_path / "cases.csv"
    call_command("generate_cases", str(output), count=3, stdout=StringIO())
    content = output.read_bytes()
    assert len(content.splitlines()) == 4
    with pytest.raises(CommandError):
        call_command("generate_cases", str(output), count=4, stdout=StringIO())
    assert output.read_bytes() == content


def test_evaluation_covers_all_pairs():
    output = StringIO()
    call_command("evaluate_policies", stdout=output)
    output.seek(0)
    rows = list(csv.DictReader(output))
    assert len(rows) == 27
    assert len({(row["scenario"], row["seed"], row["policy"]) for row in rows}) == 27
    assert all(0 <= float(row["utilization_pct"]) <= 100 for row in rows)


def test_local_database_check_requires_postgresql(monkeypatch):
    monkeypatch.setattr("operations.management.commands.check_local_database.connection", SimpleNamespace(vendor="sqlite"))
    with pytest.raises(CommandError, match="requires PostgreSQL"):
        call_command("check_local_database")


@pytest.mark.parametrize(("version", "supported"), [((18, 6), False), ((18, 7), True), ((18, 8), True), ((19, 0), False)])
def test_local_database_check_reports_postgresql_version(monkeypatch, version, supported):
    database = SimpleNamespace(vendor="postgresql", settings_dict={"HOST": "127.0.0.1"},
                               get_database_version=Mock(return_value=version))
    monkeypatch.setattr("operations.management.commands.check_local_database.connection", database)
    if supported:
        output = StringIO()
        call_command("check_local_database", stdout=output)
        assert f"PostgreSQL {version[0]}.{version[1]} is ready." in output.getvalue()
    else:
        with pytest.raises(CommandError, match=rf"Connected to PostgreSQL {version[0]}\.{version[1]}.*18\.7"):
            call_command("check_local_database")
    database.get_database_version.assert_called_once_with()


@pytest.mark.parametrize(("error", "message"), [
    (OperationalError, "Could not connect to local PostgreSQL"),
    (NotSupportedError, "Use PostgreSQL 18.7"),
])
def test_local_database_check_redacts_driver_error(monkeypatch, error, message):
    database = SimpleNamespace(vendor="postgresql", settings_dict={"HOST": "localhost"},
                               get_database_version=Mock(side_effect=error("synthetic private detail")))
    monkeypatch.setattr("operations.management.commands.check_local_database.connection", database)
    with pytest.raises(CommandError, match=message) as result:
        call_command("check_local_database")
    assert "synthetic private detail" not in str(result.value)
    assert result.value.__suppress_context__


def test_local_database_check_does_not_attempt_a_remote_connection(monkeypatch):
    database = SimpleNamespace(vendor="postgresql", settings_dict={"HOST": "192.0.2.1"},
                               get_database_version=Mock())
    monkeypatch.setattr("operations.management.commands.check_local_database.connection", database)
    with pytest.raises(CommandError, match="loopback address"):
        call_command("check_local_database")
    database.get_database_version.assert_not_called()
