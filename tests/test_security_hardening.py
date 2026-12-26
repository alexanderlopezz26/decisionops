import pytest
from django.core.exceptions import ValidationError

from operations import accounts, views

pytestmark = pytest.mark.django_db


def test_remote_auth_rate_limits_repeated_failures(client):
    views._AUTH_ATTEMPTS.clear()
    for _ in range(views._AUTH_MAX_ATTEMPTS):
        resp = client.post("/remote-auth/", {"credential": "wrong-key"})
        assert resp.status_code == 401
    blocked = client.post("/remote-auth/", {"credential": "wrong-key"})
    assert blocked.status_code == 429
    views._AUTH_ATTEMPTS.clear()


def test_create_workspace_user_rejects_duplicate_cleanly():
    accounts.create_workspace_user(None, username="dup_op", password="StrongPassword!2026", role="operator")
    with pytest.raises(ValidationError):
        accounts.create_workspace_user(None, username="dup_op", password="StrongPassword!2026", role="operator")
