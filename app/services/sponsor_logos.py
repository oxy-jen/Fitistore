import re
from urllib.parse import urlsplit

from flask import current_app
from sqlalchemy import inspect, text
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.models import SponsorLogo
from app.services.product_images import product_image_url, valid_product_image


SPONSOR_LOGO_SCHEMA_REQUIRED_COLUMNS = {
    column.name for column in SponsorLogo.__table__.columns
}
SPONSOR_LOGO_SCHEMA_LOCK = 724930814
SPONSOR_LOGO_DEFAULT_ZOOM_PERCENT = 87
SPONSOR_LOGO_LEGACY_ZOOM_DEFAULT_PERCENT = 58
SPONSOR_LOGO_IMAGE_ZOOM_VERSION = 2
SPONSOR_COMPANY_DESCRIPTION_MAX_LENGTH = 600
SPONSOR_LOGO_DEFAULT_COLORS = {
    "card_frame_background_color": "#ffffff",
    "card_background_color": "#8f1321",
    "circle_background_color": "#f7e9e9",
    "accent_color": "#f2bf75",
    "name_color": "#252525",
}


class SponsorLogoSchemaError(RuntimeError):
    """Raised when sponsor-logo storage is unavailable or incomplete."""


def _ensure_zoom_column(connection):
    columns = {
        column["name"]
        for column in inspect(connection).get_columns(SponsorLogo.__tablename__)
    }
    if "image_zoom_percent" in columns:
        return

    connection.exec_driver_sql(
        "ALTER TABLE homepage_sponsor_logo "
        f"ADD COLUMN image_zoom_percent INTEGER NOT NULL "
        f"DEFAULT {SPONSOR_LOGO_LEGACY_ZOOM_DEFAULT_PERCENT}"
    )
    if "image_scale" in columns:
        connection.exec_driver_sql(
            "UPDATE homepage_sponsor_logo "
            "SET image_zoom_percent = CASE "
            "WHEN CAST(ROUND(image_scale * 92.0 / 152.0) AS INTEGER) < 1 THEN 1 "
            "ELSE CAST(ROUND(image_scale * 92.0 / 152.0) AS INTEGER) END"
        )


def _ensure_card_color_columns(connection):
    columns = {
        column["name"]
        for column in inspect(connection).get_columns(SponsorLogo.__tablename__)
    }
    if "card_frame_background_color" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE homepage_sponsor_logo "
            "ADD COLUMN card_frame_background_color VARCHAR(7) NOT NULL DEFAULT '#ffffff'"
        )
    if "name_color" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE homepage_sponsor_logo "
            "ADD COLUMN name_color VARCHAR(7) NOT NULL DEFAULT '#252525'"
        )
        if "text_color" in columns:
            connection.exec_driver_sql(
                "UPDATE homepage_sponsor_logo SET name_color = "
                "CASE WHEN lower(text_color) = '#ffffff' "
                "THEN '#252525' ELSE text_color END"
            )


def _ensure_image_zoom_version(connection):
    columns = {
        column["name"]
        for column in inspect(connection).get_columns(SponsorLogo.__tablename__)
    }
    if "image_zoom_version" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE homepage_sponsor_logo "
            f"ADD COLUMN image_zoom_version INTEGER NOT NULL "
            f"DEFAULT {SPONSOR_LOGO_IMAGE_ZOOM_VERSION - 1}"
        )
    connection.exec_driver_sql(
        "UPDATE homepage_sponsor_logo SET image_zoom_percent = CASE "
        "WHEN CAST(ROUND(image_zoom_percent * 1.5) AS BIGINT) > 2147483647 "
        "THEN 2147483647 "
        "ELSE CAST(ROUND(image_zoom_percent * 1.5) AS INTEGER) END, "
        f"image_zoom_version = {SPONSOR_LOGO_IMAGE_ZOOM_VERSION} "
        f"WHERE image_zoom_version < {SPONSOR_LOGO_IMAGE_ZOOM_VERSION}"
    )


def _ensure_company_description_column(connection):
    columns = {
        column["name"]
        for column in inspect(connection).get_columns(SponsorLogo.__tablename__)
    }
    if "company_description" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE homepage_sponsor_logo "
            f"ADD COLUMN company_description VARCHAR({SPONSOR_COMPANY_DESCRIPTION_MAX_LENGTH}) "
            "NOT NULL DEFAULT ''"
        )


def ensure_sponsor_logo_schema(engine=None):
    engine = engine or db.engine
    if engine.dialect.name not in {"sqlite", "postgresql"}:
        raise SponsorLogoSchemaError(
            f"Unsupported database dialect: {engine.dialect.name}"
        )
    if engine.dialect.name == "postgresql":
        with engine.begin() as connection:
            connection.execute(
                text("SELECT pg_advisory_xact_lock(:lock_id)"),
                {"lock_id": SPONSOR_LOGO_SCHEMA_LOCK},
            )
            SponsorLogo.__table__.create(bind=connection, checkfirst=True)
            _ensure_zoom_column(connection)
            _ensure_card_color_columns(connection)
            _ensure_image_zoom_version(connection)
            _ensure_company_description_column(connection)
    else:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                SponsorLogo.__table__.create(bind=connection, checkfirst=True)
                _ensure_zoom_column(connection)
                _ensure_card_color_columns(connection)
                _ensure_image_zoom_version(connection)
                _ensure_company_description_column(connection)
                transaction.commit()
            except Exception:
                transaction.rollback()
                raise
    available_columns = {
        column["name"]
        for column in inspect(engine).get_columns(SponsorLogo.__tablename__)
    }
    missing_columns = SPONSOR_LOGO_SCHEMA_REQUIRED_COLUMNS - available_columns
    if missing_columns:
        raise SponsorLogoSchemaError(
            "Incomplete sponsor-logo table; missing columns: "
            + ", ".join(sorted(missing_columns))
        )
    return True


def sponsor_logo_schema_ready():
    startup_state = current_app.extensions.get("sponsor_logo_schema_ready")
    if startup_state is not None:
        return bool(startup_state)
    try:
        inspector = inspect(db.engine)
        if not inspector.has_table(SponsorLogo.__tablename__):
            return False
        available_columns = {
            column["name"]
            for column in inspector.get_columns(SponsorLogo.__tablename__)
        }
        return not (SPONSOR_LOGO_SCHEMA_REQUIRED_COLUMNS - available_columns)
    except SQLAlchemyError as exc:
        db.session.rollback()
        current_app.logger.error(
            "Sponsor-logo schema check failed (%s).", type(exc).__name__
        )
        return False


def normalize_sponsor_website_url(value):
    value = (value or "").strip()
    if not value:
        return ""
    if len(value) > 1000 or any(character.isspace() or ord(character) < 32 for character in value):
        raise ValueError("Website links must be valid HTTP or HTTPS URLs.")
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        username = parsed.username
        password = parsed.password
        port = parsed.port
    except ValueError:
        raise ValueError("Website links must be valid HTTP or HTTPS URLs.") from None
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.netloc
        or not hostname
        or (port is not None and not 1 <= port <= 65535)
        or username is not None
        or password is not None
    ):
        raise ValueError("Website links must be valid HTTP or HTTPS URLs.")
    return value


def normalize_sponsor_color(value):
    value = (value or "").strip()
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError("Choose valid six-digit hex colors for all card colors.")
    return value.lower()


def get_active_sponsor_logos():
    if not sponsor_logo_schema_ready():
        return []
    try:
        sponsors = (
            SponsorLogo.query.filter_by(is_active=True)
            .order_by(SponsorLogo.display_order.asc(), SponsorLogo.id.asc())
            .all()
        )
    except SQLAlchemyError as exc:
        db.session.rollback()
        current_app.logger.error(
            "Active sponsor logos could not be loaded (%s).",
            type(exc).__name__,
        )
        return []

    result = []
    for sponsor in sponsors:
        if not valid_product_image(sponsor):
            current_app.logger.warning(
                "Skipping active sponsor logo %s because its image is unavailable.",
                sponsor.id,
            )
            continue
        result.append({
            "logo": sponsor,
            "image_url": product_image_url(sponsor),
            "image_alt": sponsor.alt_text.strip()
            or (f"{sponsor.name.strip()} logo" if sponsor.name.strip() else "Sponsor logo"),
        })
    return result
