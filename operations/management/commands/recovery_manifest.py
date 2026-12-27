import hashlib
import json
from datetime import datetime
from decimal import Decimal

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError


def encode_value(value):
    if isinstance(value, datetime):
        return value.isoformat(timespec="microseconds")
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"Unsupported recovery manifest value type: {type(value).__name__}")


class Command(BaseCommand):
    help = "Print counts and SHA-256 digests of DecisionOps data for a local restore comparison."

    def handle(self, *args, **options):
        tables = {}
        try:
            for model in sorted(apps.get_app_config("operations").get_models(), key=lambda model: model._meta.label_lower):
                fields = [field.attname for field in model._meta.concrete_fields]
                digest = hashlib.sha256(json.dumps(fields).encode("utf-8"))
                rows = model._base_manager.order_by("pk").values_list(*fields).iterator(chunk_size=1000)
                count = 0
                for count, row in enumerate(rows, start=1):
                    encoded = json.dumps(row, default=encode_value, sort_keys=True, separators=(",", ":"))
                    digest.update(b"\n" + encoded.encode("utf-8"))
                tables[model._meta.label_lower] = {"rows": count, "sha256": digest.hexdigest()}
        except DatabaseError:
            raise CommandError("Could not read DecisionOps data. Check the database connection and migrations.") from None
        self.stdout.write(json.dumps({"version": 1, "tables": tables}, sort_keys=True, indent=2))
