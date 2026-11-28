import csv
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError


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
    assert len(rows) == 18
    assert len({(row["scenario"], row["seed"], row["policy"]) for row in rows}) == 18
    assert all(0 <= float(row["utilization_pct"]) <= 100 for row in rows)
