"""Production user onboarding, role-based access control (RBAC), and audited account management."""
from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import Q

from .models import AuditEvent

ADMIN_BOOTSTRAP_LOCK_KEY = 420_918_701
USER_ROLES = (("operator", "Operator"), ("admin", "Administrator"))


def is_workspace_admin(user) -> bool:
    """Return True if the user is an authenticated workspace administrator."""
    return bool(user and user.is_authenticated and (user.is_staff or user.is_superuser))


def has_any_users() -> bool:
    """Return True if at least one user account exists in the database."""
    User = get_user_model()
    return User.objects.exists()


def _active_admin_count() -> int:
    User = get_user_model()
    return User.objects.filter(is_active=True).filter(Q(is_staff=True) | Q(is_superuser=True)).count()


def _acquire_bootstrap_lock() -> None:
    if connection.vendor == "postgresql":
        with connection.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(%s)", [ADMIN_BOOTSTRAP_LOCK_KEY])


def _split_full_name(full_name: str) -> tuple[str, str]:
    cleaned = (full_name or "").strip()
    if not cleaned:
        return "", ""
    parts = cleaned.split(None, 1)
    return parts[0][:150], (parts[1][:150] if len(parts) > 1 else "")


def bootstrap_initial_admin(*, username: str, password: str, email: str = "", full_name: str = ""):
    """Create the first workspace administrator atomically when no users exist yet."""
    User = get_user_model()
    clean_user = (username or "").strip()
    clean_email = (email or "").strip()
    if not clean_user:
        raise ValidationError("Username is required.")

    first_name, last_name = _split_full_name(full_name)
    candidate = User(username=clean_user, email=clean_email, first_name=first_name, last_name=last_name)
    validate_password(password, user=candidate)

    with transaction.atomic():
        _acquire_bootstrap_lock()
        if User.objects.exists():
            raise ValueError("Initial setup has already been completed.")
        user = User.objects.create_user(
            username=clean_user,
            email=clean_email,
            password=password,
            first_name=first_name,
            last_name=last_name,
            is_staff=True,
            is_superuser=True,
            is_active=True,
        )
        AuditEvent.objects.create(actor=user, action="bootstrap_admin", entity_id=user.pk)
        return user


def create_workspace_user(
    actor,
    *,
    username: str,
    password: str,
    role: str = "operator",
    email: str = "",
    full_name: str = "",
):
    """Create a new Operator or Administrator with full password policy validation and audit trail."""
    User = get_user_model()
    clean_user = (username or "").strip()
    clean_email = (email or "").strip()
    if not clean_user:
        raise ValidationError("Username is required.")
    if role not in {"operator", "admin"}:
        raise ValidationError("Invalid user role.")
    if User.objects.filter(username__iexact=clean_user).exists():
        raise ValidationError("A user with this username already exists.")

    first_name, last_name = _split_full_name(full_name)
    candidate = User(username=clean_user, email=clean_email, first_name=first_name, last_name=last_name)
    validate_password(password, user=candidate)

    is_admin = role == "admin"
    try:
        with transaction.atomic():
            user = User.objects.create_user(
                username=clean_user,
                email=clean_email,
                password=password,
                first_name=first_name,
                last_name=last_name,
                is_staff=is_admin,
                is_superuser=is_admin,
                is_active=True,
            )
            AuditEvent.objects.create(actor=actor, action="create_user", entity_id=user.pk)
            return user
    except IntegrityError as exc:
        raise ValidationError("A user with this username already exists.") from exc


def toggle_user_active(actor, target_user):
    """Activate or deactivate an account while protecting self-lockout and last-admin invariants."""
    if actor is not None and target_user.pk == actor.pk:
        raise ValueError("You cannot deactivate your own active session.")
    with transaction.atomic():
        User = get_user_model()
        active_admin_ids = list(
            User.objects.select_for_update()
            .filter(is_active=True)
            .filter(Q(is_staff=True) | Q(is_superuser=True))
            .values_list("pk", flat=True)
        )
        locked = User.objects.select_for_update().get(pk=target_user.pk)
        if locked.is_active and (locked.is_staff or locked.is_superuser) and len(active_admin_ids) <= 1:
            raise ValueError("Cannot deactivate the last active administrator.")
        locked.is_active = not locked.is_active
        locked.save(update_fields=["is_active"])
        AuditEvent.objects.create(actor=actor, action="toggle_user_active", entity_id=locked.pk)
        return locked


def change_user_role(actor, target_user, new_role: str):
    """Promote or demote a user between Operator and Administrator safely."""
    if new_role not in {"operator", "admin"}:
        raise ValueError("Invalid role.")
    if actor is not None and target_user.pk == actor.pk and new_role != "admin":
        raise ValueError("You cannot remove your own administrator role.")
    with transaction.atomic():
        User = get_user_model()
        active_admin_ids = list(
            User.objects.select_for_update()
            .filter(is_active=True)
            .filter(Q(is_staff=True) | Q(is_superuser=True))
            .values_list("pk", flat=True)
        )
        locked = User.objects.select_for_update().get(pk=target_user.pk)
        demoting_admin = (locked.is_staff or locked.is_superuser) and new_role == "operator"
        if demoting_admin and locked.is_active and len(active_admin_ids) <= 1:
            raise ValueError("Cannot demote the last active administrator.")
        is_admin = new_role == "admin"
        locked.is_staff = is_admin
        locked.is_superuser = is_admin
        locked.save(update_fields=["is_staff", "is_superuser"])
        AuditEvent.objects.create(actor=actor, action="change_user_role", entity_id=locked.pk)
        return locked


def reset_user_password(actor, target_user, new_password: str):
    """Reset a user's password after enforcing Django password validators."""
    validate_password(new_password, user=target_user)
    with transaction.atomic():
        User = get_user_model()
        locked = User.objects.select_for_update().get(pk=target_user.pk)
        locked.set_password(new_password)
        locked.save(update_fields=["password"])
        AuditEvent.objects.create(actor=actor, action="reset_user_password", entity_id=locked.pk)
        return locked
