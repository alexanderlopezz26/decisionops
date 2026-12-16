import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from operations.accounts import (
    bootstrap_initial_admin,
    change_user_role,
    create_workspace_user,
    reset_user_password,
    toggle_user_active,
)
from operations.models import AuditEvent


@pytest.mark.django_db
def test_first_run_setup_bootstraps_admin_and_locks_permanently(client):
    User = get_user_model()
    assert User.objects.count() == 0

    # Visiting /login/ when no users exist redirects to /setup/
    login_resp = client.get(reverse("login"))
    assert login_resp.status_code == 302
    assert login_resp.url == reverse("initial-setup")

    # Weak password is rejected by AUTH_PASSWORD_VALIDATORS
    weak = client.post(reverse("initial-setup"), {
        "username": "admin",
        "email": "admin@example.com",
        "full_name": "Ops Admin",
        "password": "password123",
        "password_confirm": "password123",
    })
    assert weak.status_code == 200
    assert User.objects.count() == 0

    # Strong password creates initial administrator and signs them in
    ok = client.post(reverse("initial-setup"), {
        "username": "admin",
        "email": "admin@example.com",
        "full_name": "Ops Admin",
        "password": "Strong-Ops-Password-2026!",
        "password_confirm": "Strong-Ops-Password-2026!",
    })
    assert ok.status_code == 302
    assert ok.url == reverse("backlog")

    admin = User.objects.get(username="admin")
    assert admin.is_staff and admin.is_superuser and admin.is_active
    assert AuditEvent.objects.filter(action="bootstrap_admin", actor=admin, entity_id=admin.pk).exists()

    # /setup/ is now permanently locked (redirects authenticated user to backlog, anonymous to login)
    assert client.get(reverse("initial-setup")).status_code == 302
    client.logout()
    locked = client.get(reverse("initial-setup"))
    assert locked.status_code == 302
    assert locked.url == reverse("login")

    with pytest.raises(ValueError, match="already been completed"):
        bootstrap_initial_admin(username="second", password="Another-Strong-Password-2026!")


@pytest.mark.django_db
def test_rbac_user_management_and_last_admin_invariants(client):
    User = get_user_model()
    admin = bootstrap_initial_admin(username="rootadmin", password="Strong-Root-Password-2026!")
    operator = create_workspace_user(
        admin,
        username="op1",
        password="Strong-Op-Password-2026!",
        role="operator",
        email="op1@example.com",
    )

    # Standard operator receives 403 Forbidden on /users/ and /users/<pk>/actions/
    client.force_login(operator)
    assert client.get(reverse("user-management")).status_code == 403
    assert client.post(reverse("user-action", args=[admin.pk]), {"action": "toggle_active"}).status_code == 403

    # Administrator can access /users/, create users, change roles, toggle active, and reset passwords
    client.force_login(admin)
    page = client.get(reverse("user-management"))
    assert page.status_code == 200
    assert b"rootadmin" in page.content and b"op1" in page.content

    create_resp = client.post(reverse("user-management"), {
        "username": "op2",
        "full_name": "Second Operator",
        "email": "op2@example.com",
        "role": "operator",
        "password": "Strong-Op2-Password-2026!",
        "password_confirm": "Strong-Op2-Password-2026!",
    })
    assert create_resp.status_code == 302
    op2 = User.objects.get(username="op2")
    assert not op2.is_staff and op2.is_active

    # Promote op2 -> admin, deactivate op1, reset op1 password
    assert client.post(reverse("user-action", args=[op2.pk]), {"action": "make_admin"}).status_code == 302
    op2.refresh_from_db()
    assert op2.is_staff and op2.is_superuser

    assert client.post(reverse("user-action", args=[operator.pk]), {"action": "toggle_active"}).status_code == 302
    operator.refresh_from_db()
    assert not operator.is_active

    assert client.post(reverse("user-action", args=[operator.pk]), {
        "action": "reset_password",
        "new_password": "Reset-Strong-Password-2026!",
        "confirm_password": "Reset-Strong-Password-2026!",
    }).status_code == 302
    operator.refresh_from_db()
    assert operator.check_password("Reset-Strong-Password-2026!")

    # Demote op2 back to operator, leaving rootadmin as the last active admin
    change_user_role(admin, op2, "operator")
    with pytest.raises(ValueError, match="cannot deactivate your own"):
        toggle_user_active(admin, admin)
    with pytest.raises(ValueError, match="last active administrator"):
        toggle_user_active(None, admin)
    with pytest.raises(ValueError, match="last active administrator"):
        change_user_role(None, admin, "operator")

    # Audit events recorded
    actions = set(AuditEvent.objects.values_list("action", flat=True))
    assert {"bootstrap_admin", "create_user", "change_user_role", "toggle_user_active", "reset_user_password"} <= actions


@pytest.mark.django_db
def test_account_self_service_password_change(client):
    admin = bootstrap_initial_admin(username="selfuser", password="Initial-Strong-Password-2026!")
    client.force_login(admin)

    resp = client.get(reverse("account-security"))
    assert resp.status_code == 200
    assert b"Change password" in resp.content

    change = client.post(reverse("account-security"), {
        "old_password": "Initial-Strong-Password-2026!",
        "new_password1": "Updated-Strong-Password-2026!",
        "new_password2": "Updated-Strong-Password-2026!",
    })
    assert change.status_code == 302
    admin.refresh_from_db()
    assert admin.check_password("Updated-Strong-Password-2026!")
    assert AuditEvent.objects.filter(action="change_own_password", actor=admin).exists()
    # Session remains authenticated after password update
    assert client.get(reverse("backlog")).status_code == 200
