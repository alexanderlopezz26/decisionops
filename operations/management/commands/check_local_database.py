from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, NotSupportedError, connection

MINIMUM_POSTGRESQL = (18, 7)
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


class Command(BaseCommand):
    help = "Check the configured local PostgreSQL connection and security patch level."
    requires_system_checks = []

    def handle(self, *args, **options):
        major, patch = MINIMUM_POSTGRESQL
        requirement = f"Use PostgreSQL {major}.{patch} or a newer {major}.x security release."
        if connection.vendor != "postgresql":
            raise CommandError(f"DecisionOps requires PostgreSQL. {requirement}")
        if connection.settings_dict["HOST"] not in LOCAL_HOSTS:
            raise CommandError("Set PGHOST to a loopback address before checking the local database.")

        try:
            server_major, server_patch = connection.get_database_version()
        except NotSupportedError:
            raise CommandError(requirement) from None
        except DatabaseError:
            raise CommandError(
                "Could not connect to local PostgreSQL. Check the service, database, role, password and local network access."
            ) from None

        version = f"PostgreSQL {server_major}.{server_patch}"
        if server_major != major or server_patch < patch:
            raise CommandError(f"Connected to {version}. {requirement}")
        self.stdout.write(self.style.SUCCESS(f"{version} is ready."))
