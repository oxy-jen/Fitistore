"""Additive schema support for marketing digest and re-engagement controls."""
from __future__ import annotations

import hashlib
from pathlib import Path

from sqlalchemy import inspect, text

MIGRATION_ID = "20261203_marketing_digest_reengagement"
_MIGRATION_FILE = Path(__file__).resolve().parents[2] / "migrations" / f"{MIGRATION_ID}.sql"
_COLUMNS = {
    "product_digest_enabled": ("BOOLEAN", False, "TRUE"),
    "re_engagement_enabled": ("BOOLEAN", False, "TRUE"),
    "re_engagement_days": ("INTEGER", False, "90"),
}


def migration_checksum() -> str:
    return hashlib.sha256(_MIGRATION_FILE.read_bytes()).hexdigest()


def _normalise_default(value) -> str:
    result = str(value or "").lower().strip()
    if "::" in result:
        result = result.split("::", 1)[0].strip()
    result = result.strip("() '")
    if result in {"true", "1"}:
        return "true"
    if result in {"false", "0"}:
        return "false"
    return result


def validate_marketing_automation_settings_schema(connection) -> None:
    inspector = inspect(connection)
    if not inspector.has_table("marketing_automation_settings"):
        raise ValueError("Marketing automation settings table is missing.")
    columns = {
        row["name"]: row for row in inspector.get_columns("marketing_automation_settings")
    }
    for name, (expected_type, nullable, default) in _COLUMNS.items():
        column = columns.get(name)
        if not column:
            raise ValueError(f"Marketing automation settings column {name} is missing.")
        actual_type = column["type"].compile(dialect=connection.dialect).upper()
        if actual_type != expected_type or bool(column["nullable"]) != nullable:
            raise ValueError(f"Marketing automation settings column {name} is incompatible.")
        if _normalise_default(column.get("default")) != _normalise_default(default):
            raise ValueError(f"Marketing automation settings column {name} has an incompatible default.")

    checksum = connection.execute(text(
        "SELECT checksum FROM email_schema_migration WHERE migration_id=:id"
    ), {"id": MIGRATION_ID}).scalar_one_or_none()
    if checksum != migration_checksum():
        raise ValueError("Marketing automation settings migration checksum is missing or incompatible.")


def apply_marketing_automation_settings_schema(connection, dialect: str) -> bool:
    if dialect not in {"sqlite", "postgresql", "postgres"}:
        raise ValueError("Unsupported marketing automation settings migration dialect.")
    inspector = inspect(connection)
    if not inspector.has_table("marketing_automation_settings"):
        raise ValueError("Marketing automation settings table must exist before its migration.")

    checksum = migration_checksum()
    prior = connection.execute(text(
        "SELECT checksum FROM email_schema_migration WHERE migration_id=:id"
    ), {"id": MIGRATION_ID}).scalar_one_or_none()
    if prior is not None and prior != checksum:
        raise ValueError("Marketing automation settings migration checksum differs from this code revision.")

    present = {
        row["name"] for row in inspect(connection).get_columns("marketing_automation_settings")
    }
    for name, (sql_type, nullable, default) in _COLUMNS.items():
        if name in present:
            continue
        null_sql = "" if nullable else " NOT NULL"
        connection.execute(text(
            "ALTER TABLE marketing_automation_settings "
            f"ADD COLUMN {name} {sql_type}{null_sql} DEFAULT {default}"
        ))
    connection.execute(text(
        "INSERT INTO email_schema_migration (migration_id, checksum) VALUES (:id,:checksum) "
        "ON CONFLICT (migration_id) DO NOTHING"
    ), {"id": MIGRATION_ID, "checksum": checksum})
    validate_marketing_automation_settings_schema(connection)
    if inspect(connection).has_table("email_migration_history"):
        from app.services.email_migrations import record_migration
        record_migration(
            connection, MIGRATION_ID, state="applied",
            evidence="marketing automation settings schema validated",
        )
    return prior is None
