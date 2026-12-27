"""Configurable operational planning profiles and schema validation."""
from __future__ import annotations

from .models import PlanningProfile

DEFAULT_PROFILES: tuple[dict, ...] = (
    {
        "slug": "itsm-operations",
        "name": "ITSM / Incident Operations",
        "domain": PlanningProfile.Domain.ITSM,
        "description": "Service desk & IT incident response with ITIL SLA tiers, skill routing, and dependency checks.",
        "is_default": True,
        "schema_config": {
            "enabled_fields": [
                "work_type",
                "priority",
                "sla_target_minutes",
                "required_skills",
                "dependencies",
                "cost",
                "constraints",
            ],
            "work_types": ["incident", "service_request", "change", "problem"],
            "sla_minutes_by_priority": {"critical": 240, "high": 480, "medium": 1440, "low": 4320},
            "soft_weights": {"impact": 1.0, "sla": 1.2, "balance": 0.35, "cost": 0.15, "preference": 0.25},
            "custom_fields": [
                {"name": "service_tier", "type": "choice", "options": ["tier1", "tier2", "tier3"], "required": False},
                {"name": "ci_name", "type": "string", "required": False},
            ],
        },
    },
    {
        "slug": "field-service",
        "name": "Field Service Dispatch",
        "domain": PlanningProfile.Domain.FIELD_SERVICE,
        "description": "Technician dispatch with certifications, execution windows, shifts, and travel cost control.",
        "is_default": False,
        "schema_config": {
            "enabled_fields": [
                "work_type",
                "priority",
                "sla_target_minutes",
                "required_skills",
                "dependencies",
                "cost",
                "constraints",
            ],
            "work_types": ["installation", "repair", "inspection", "preventive_maintenance"],
            "sla_minutes_by_priority": {"critical": 180, "high": 360, "medium": 720, "low": 2880},
            "soft_weights": {"impact": 0.9, "sla": 1.4, "balance": 0.45, "cost": 0.40, "preference": 0.30},
            "custom_fields": [
                {"name": "zone", "type": "string", "required": False},
                {"name": "equipment_required", "type": "string", "required": False},
            ],
        },
    },
    {
        "slug": "backoffice-claims",
        "name": "Back-Office Claims & Verifications",
        "domain": PlanningProfile.Domain.BACKOFFICE,
        "description": "High-volume document & claim processing focusing on SLA deadlines, value, and team balance.",
        "is_default": False,
        "schema_config": {
            "enabled_fields": ["work_type", "priority", "sla_target_minutes", "required_skills", "cost"],
            "work_types": ["claim", "verification", "audit", "dispute"],
            "sla_minutes_by_priority": {"critical": 240, "high": 720, "medium": 2880, "low": 7200},
            "soft_weights": {"impact": 1.1, "sla": 1.1, "balance": 0.50, "cost": 0.20, "preference": 0.15},
            "custom_fields": [
                {"name": "regulatory_flag", "type": "boolean", "required": False},
            ],
        },
    },
)


def ensure_default_profiles() -> list[PlanningProfile]:
    """Idempotently seed standard operational profiles when requested."""
    created_or_existing = []
    for spec in DEFAULT_PROFILES:
        profile, _ = PlanningProfile.objects.get_or_create(
            slug=spec["slug"],
            defaults={
                "name": spec["name"],
                "domain": spec["domain"],
                "description": spec["description"],
                "schema_config": spec["schema_config"],
                "is_default": spec["is_default"],
            },
        )
        created_or_existing.append(profile)
    return created_or_existing


def validate_custom_fields(profile: PlanningProfile | None, custom_fields: dict) -> dict:
    """Validate and filter custom fields strictly against the active profile schema."""
    if not isinstance(custom_fields, dict):
        raise ValueError("custom_fields must be a JSON object.")
    if profile is None:
        return {}
    schema_fields = (profile.schema_config or {}).get("custom_fields") or []
    allowed = {field["name"]: field for field in schema_fields if isinstance(field, dict) and field.get("name")}
    cleaned = {}
    for name, spec in allowed.items():
        if name not in custom_fields or custom_fields[name] in (None, ""):
            if spec.get("required"):
                raise ValueError(f"Missing required profile field '{name}'.")
            continue
        raw = custom_fields[name]
        ftype = spec.get("type", "string")
        if ftype == "boolean":
            if not isinstance(raw, bool):
                raise ValueError(f"Field '{name}' must be a boolean.")
            cleaned[name] = raw
        elif ftype == "number":
            if not isinstance(raw, (int, float)) or isinstance(raw, bool):
                raise ValueError(f"Field '{name}' must be numeric.")
            cleaned[name] = raw
        elif ftype == "choice":
            options = spec.get("options") or []
            if str(raw) not in options:
                raise ValueError(f"Field '{name}' must be one of {options}.")
            cleaned[name] = str(raw)
        else:
            cleaned[name] = str(raw).strip()[:200]
    return cleaned


def profile_enabled_fields(profile: PlanningProfile | None) -> list[str]:
    if profile is None:
        return ["work_type", "priority", "sla_target_minutes", "required_skills", "dependencies", "cost", "constraints"]
    return list((profile.schema_config or {}).get("enabled_fields") or [])
