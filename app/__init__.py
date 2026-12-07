from __future__ import annotations

import click
import csv
import json
import os
import signal
from pathlib import Path
from flask import Flask
from werkzeug.security import generate_password_hash

from config import Config
from .extensions import db, login_manager, csrf, socketio
from .models import AdminUser, CartAddCount, Category, CategoryThumbnail, CustomerProfile, MediaShowcase, MambaCollection, MambaCollectionItem, Order, OrderItem, Product, ProductDisplayNote, ProductImage, ReferralClick, ShopSettings, SponsorLogo, StorefrontBanner, StorefrontBannerSettings, UpcomingProduct
from .services.product_images import ImageStorageError, legacy_local_image_path, upload_image_bytes

DEFAULT_CATEGORIES = [
    "Ankle socks", "Hair bonnets", "Shower caps", "Panties", "Vests", "Boxers", "Hair bands", "Shoes"
]

STARTER_PRODUCTS = [
    {
        "name": "Satin hair bonnet",
        "category": "Hair bonnets",
        "price_cents": 12000,
        "stock_quantity": 12,
        "description": "Starter listing for satin hair bonnets. Replace the sample image with your real stock photo before selling.",
        "sku": "BF-BONNET-120",
        "featured": True,
        "image": "sample-bonnet.svg",
        "alt": "Sample satin hair bonnet product artwork",
    },
    {
        "name": "Ankle socks pair",
        "category": "Ankle socks",
        "price_cents": 4000,
        "stock_quantity": 30,
        "description": "Confirmed price: KSh 40 per pair. Add colours and real stock images from the admin dashboard.",
        "sku": "BF-SOCKS-40",
        "featured": True,
        "image": "sample-ankle-socks.svg",
        "alt": "Sample ankle socks product artwork",
    },
    {
        "name": "Hair band - basic",
        "category": "Hair bands",
        "price_cents": 1000,
        "stock_quantity": 40,
        "description": "Basic hair band at the confirmed KSh 10 selling price.",
        "sku": "BF-HAIRBAND-10",
        "image": "sample-hair-band-basic.svg",
        "alt": "Sample basic hair band product artwork",
    },
    {
        "name": "Hair band - standard",
        "category": "Hair bands",
        "price_cents": 5000,
        "stock_quantity": 20,
        "description": "Standard hair band at the confirmed KSh 50 selling price.",
        "sku": "BF-HAIRBAND-50",
        "image": "sample-hair-band-standard.svg",
        "alt": "Sample standard hair band product artwork",
    },
    {
        "name": "Hair band - premium",
        "category": "Hair bands",
        "price_cents": 6000,
        "stock_quantity": 15,
        "description": "Premium hair band at the confirmed KSh 60 selling price.",
        "sku": "BF-HAIRBAND-60",
        "featured": True,
        "image": "sample-hair-band-premium.svg",
        "alt": "Sample premium hair band product artwork",
    },
    {
        "name": "Shower cap",
        "category": "Shower caps",
        "price_cents": None,
        "stock_quantity": 0,
        "description": "Price to be entered by the owner. This listing stays inactive until real price and stock are confirmed.",
        "sku": "BF-SHOWER-CAP",
        "active": False,
        "image": "sample-shower-cap.svg",
        "alt": "Sample shower cap product artwork",
    },
    {
        "name": "Underwear",
        "category": "Panties",
        "price_cents": None,
        "stock_quantity": 0,
        "description": "Owner-managed listing. Add confirmed price, sizes, stock, and real product photos in admin.",
        "sku": "BF-UNDERWEAR",
        "active": False,
        "image": "sample-underwear.svg",
        "alt": "Sample underwear product artwork",
    },
    {
        "name": "Vest",
        "category": "Vests",
        "price_cents": None,
        "stock_quantity": 0,
        "description": "Owner-managed listing. Add confirmed price, sizes, stock, and real product photos in admin.",
        "sku": "BF-VEST",
        "active": False,
        "image": "sample-vest.svg",
        "alt": "Sample vest product artwork",
    },
    {
        "name": "Boxer",
        "category": "Boxers",
        "price_cents": None,
        "stock_quantity": 0,
        "description": "Owner-managed listing. Add confirmed price, sizes, stock, and real product photos in admin.",
        "sku": "BF-BOXER",
        "active": False,
        "image": "sample-boxer.svg",
        "alt": "Sample boxer product artwork",
    },
    {
        "name": "Shoes",
        "category": "Shoes",
        "price_cents": None,
        "stock_quantity": 0,
        "description": "Owner-managed listing. Add confirmed price, sizes, stock, and real product photos in admin.",
        "sku": "BF-SHOES",
        "active": False,
        "image": "sample-shoes.svg",
        "alt": "Sample shoes product artwork",
    },
]

SAMPLE_IMAGES = {
    "sample-bonnet.svg": ("Satin bonnet", "#E52335", "M 120 245 C 140 120 300 75 405 170 C 470 230 420 365 270 365 C 170 365 95 315 120 245 Z"),
    "sample-ankle-socks.svg": ("Ankle socks", "#252525", "M 150 120 H 230 V 265 H 360 C 410 265 430 330 385 350 H 185 C 155 350 135 330 135 300 V 120 Z M 285 120 H 365 V 250"),
    "sample-hair-band-basic.svg": ("Hair band", "#08A64A", "M 170 255 C 170 145 370 145 370 255 C 370 365 170 365 170 255 Z M 220 255 C 220 205 320 205 320 255 C 320 305 220 305 220 255 Z"),
    "sample-hair-band-standard.svg": ("Hair band", "#E52335", "M 165 260 C 165 130 375 130 375 260 C 375 390 165 390 165 260 Z M 220 260 C 220 195 320 195 320 260 C 320 325 220 325 220 260 Z"),
    "sample-hair-band-premium.svg": ("Hair band", "#252525", "M 160 260 C 160 125 380 125 380 260 C 380 395 160 395 160 260 Z M 225 260 C 225 200 315 200 315 260 C 315 320 225 320 225 260 Z"),
    "sample-shower-cap.svg": ("Shower cap", "#08A64A", "M 105 275 C 120 140 420 140 435 275 C 430 345 365 382 270 382 C 175 382 110 345 105 275 Z"),
    "sample-underwear.svg": ("Underwear", "#E52335", "M 135 170 H 405 L 360 360 H 300 L 270 275 L 240 360 H 180 Z"),
    "sample-vest.svg": ("Vest", "#252525", "M 180 105 H 235 C 240 160 300 160 305 105 H 360 L 405 380 H 135 Z"),
    "sample-boxer.svg": ("Boxer", "#08A64A", "M 135 150 H 405 V 370 H 300 L 270 245 L 240 370 H 135 Z"),
    "sample-shoes.svg": ("Shoes", "#E52335", "M 115 315 C 170 300 205 260 225 210 L 295 210 C 315 275 375 300 430 315 C 455 322 465 360 435 370 H 130 C 100 365 90 325 115 315 Z"),
}

def create_app(config_object=Config, *, initialize_media_showcases=False):
    app = Flask(__name__)
    app.config.from_object(config_object)
    validator = getattr(config_object, "validate_runtime", None)
    if validator:
        validator(app.config)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)
    socketio.init_app(app, async_mode="threading")

    from .public.routes import public_bp
    from .admin.routes import admin_bp
    from .admin.design_studio import design_public_bp, design_studio_bp
    from .customer.routes import TERMS_ACCEPTANCE_VERSION, customer_bp
    from .support.routes import support_admin_bp, support_bp
    from .support.agent_management import support_agents_public_bp, support_team_bp
    from .support import socket_events as _support_socket_events
    app.register_blueprint(customer_bp)
    app.register_blueprint(public_bp)
    app.register_blueprint(admin_bp, url_prefix="/admin")
    app.register_blueprint(design_studio_bp, url_prefix="/admin/design-studio")
    app.register_blueprint(design_public_bp)
    app.register_blueprint(support_bp)
    app.register_blueprint(support_admin_bp)
    app.register_blueprint(support_agents_public_bp)
    app.register_blueprint(support_team_bp)

    register_cli(app)
    register_errors(app)
    app.extensions["media_showcase_schema_ready"] = None
    app.extensions["upcoming_product_schema_ready"] = None
    app.extensions["product_like_schema_ready"] = None
    app.extensions["product_display_note_schema_ready"] = None
    app.extensions["product_image_crop_schema_ready"] = None
    app.extensions["product_variant_discount_schema_ready"] = None
    app.extensions["design_studio_schema_ready"] = None
    app.extensions["home_category_card_schema_ready"] = None
    app.extensions["sponsor_logo_schema_ready"] = None
    app.extensions["storefront_banner_schema_ready"] = None
    app.extensions["customer_notification_schema_ready"] = None
    if initialize_media_showcases and not app.testing:
        from .services.customer_notifications import (
            ensure_customer_notification_schema,
            sync_terms_update_notifications,
        )
        with app.app_context():
            try:
                ensure_customer_notification_schema(TERMS_ACCEPTANCE_VERSION)
                app.extensions["customer_notification_schema_ready"] = True
                recipients = sync_terms_update_notifications(TERMS_ACCEPTANCE_VERSION)
                if recipients:
                    app.logger.info(
                        "terms_update_notifications_created recipient_count=%s",
                        recipients,
                    )
            except Exception as exc:
                db.session.rollback()
                app.extensions["customer_notification_schema_ready"] = False
                app.logger.error(
                    "Automatic customer notification setup failed (%s). "
                    "Run the migrate-customer-notifications command; the next app startup will retry.",
                    type(exc).__name__,
                )
    if initialize_media_showcases and not app.testing:
        with app.app_context():
            ensure_product_variant_discount_schema()
            app.extensions["product_variant_discount_schema_ready"] = True
            from .services.product_image_crops import ensure_product_image_crop_schema
            try:
                ensure_product_image_crop_schema()
                app.extensions["product_image_crop_schema_ready"] = True
                app.logger.info("Product image crop settings storage is ready.")
            except Exception as exc:
                app.extensions["product_image_crop_schema_ready"] = False
                app.logger.error(
                    "Automatic product image crop setup failed (%s). Crop controls will be unavailable; the next app startup will retry.",
                    type(exc).__name__,
                )
            from .services.home_category_cards import ensure_home_category_card_schema
            try:
                ensure_home_category_card_schema()
                app.extensions["home_category_card_schema_ready"] = True
                app.logger.info("Homepage category-card storage is ready.")
            except Exception as exc:
                app.extensions["home_category_card_schema_ready"] = False
                app.logger.error(
                    "Automatic homepage category-card setup failed (%s). The homepage will use product-image defaults; the next app startup will retry.",
                    type(exc).__name__,
                )
            from .services.sponsor_logos import ensure_sponsor_logo_schema
            try:
                ensure_sponsor_logo_schema()
                app.extensions["sponsor_logo_schema_ready"] = True
                app.logger.info("Homepage sponsor-logo storage is ready.")
            except Exception as exc:
                app.extensions["sponsor_logo_schema_ready"] = False
                app.logger.error(
                    "Automatic homepage sponsor-logo setup failed (%s). The homepage will continue without sponsor logos; the next app startup will retry.",
                    type(exc).__name__,
                )
    if initialize_media_showcases and not app.testing and app.config.get("AUTO_INITIALIZE_MEDIA_SHOWCASES", True):
        from .services.media_showcases import ensure_media_showcase_schema
        with app.app_context():
            try:
                ensure_media_showcase_schema()
                app.extensions["media_showcase_schema_ready"] = True
                app.logger.info("Media Showcase database setup is ready.")
            except Exception as exc:
                app.extensions["media_showcase_schema_ready"] = False
                from .services.media_showcases import MediaShowcaseSchemaError
                diagnostic = str(exc) if isinstance(exc, MediaShowcaseSchemaError) else type(exc).__name__
                app.logger.error(
                    "Automatic Media Showcase database setup failed (%s). Public pages will continue without showcases; the next app startup will retry.",
                    diagnostic,
                )
            from .services.upcoming_products import ensure_upcoming_product_schema
            try:
                ensure_upcoming_product_schema()
                app.extensions["upcoming_product_schema_ready"] = True
                app.logger.info("Upcoming Products database setup is ready.")
            except Exception as exc:
                app.extensions["upcoming_product_schema_ready"] = False
                from .services.upcoming_products import UpcomingProductSchemaError
                diagnostic = str(exc) if isinstance(exc, UpcomingProductSchemaError) else type(exc).__name__
                app.logger.error(
                    "Automatic Upcoming Products database setup failed (%s). The upcoming page will omit product previews; the next app startup will retry.",
                    diagnostic,
                )
            from .services.product_likes import ensure_product_like_schema
            try:
                ensure_product_like_schema()
                app.extensions["product_like_schema_ready"] = True
                app.logger.info("Product like database setup is ready.")
            except Exception as exc:
                app.extensions["product_like_schema_ready"] = False
                app.logger.error(
                    "Automatic product like database setup failed (%s). The homepage will remain available without voting; the next app startup will retry.",
                    type(exc).__name__,
                )
            from .services.product_display_notes import ensure_product_display_note_schema
            try:
                ensure_product_display_note_schema()
                app.extensions["product_display_note_schema_ready"] = True
                app.logger.info("Product display note storage is ready.")
            except Exception as exc:
                app.extensions["product_display_note_schema_ready"] = False
                app.logger.error(
                    "Automatic product display note setup failed (%s). Product pages will use their default option guidance; the next app startup will retry.",
                    type(exc).__name__,
                )
            from .services.storefront_banners import ensure_storefront_banner_schema
            try:
                ensure_storefront_banner_schema()
                app.extensions["storefront_banner_schema_ready"] = True
                app.logger.info("Storefront banner storage is ready.")
            except Exception as exc:
                app.extensions["storefront_banner_schema_ready"] = False
                app.logger.error(
                    "Automatic storefront banner setup failed (%s). Existing page banners will remain available; the next app startup will retry.",
                    type(exc).__name__,
                )
    return app


def create_web_app(config_object=Config):
    """Build the WSGI app and initialize web-only feature schemas at startup."""
    return create_app(config_object, initialize_media_showcases=True)


def create_cli_app(config_object=Config):
    """Build the Flask CLI app without running web-startup database setup."""
    return create_app(config_object, initialize_media_showcases=False)

def database_dialect_name() -> str:
    return db.engine.dialect.name


def is_sqlite_database() -> bool:
    return database_dialect_name() == "sqlite"


def is_postgresql_database() -> bool:
    return database_dialect_name() in {"postgresql", "postgres"}



def customer_email_schema_tables():
    from .models import (
        AuthRateLimit, CustomerAccount, CustomerCart, CustomerConsentEvent,
        CustomerOrderLink, CustomerToken, EmailCampaign, EmailCampaignRecipient,
        EmailDeliveryAttempt, EmailDeliveryInvestigation, EmailDeliveryInvestigationEvent,
        EmailWorkerRun, EmailDraft, EmailMessage, EmailTemplate, MarketingAutomationSettings, MarketingCampaignRun,
        MarketingProductExposure, EmailLegacyPayloadReviewEvent,
    )
    return [
        CustomerAccount.__table__, CustomerToken.__table__,
        CustomerConsentEvent.__table__, CustomerOrderLink.__table__,
        AuthRateLimit.__table__, EmailCampaign.__table__, EmailMessage.__table__,
        EmailCampaignRecipient.__table__, CustomerCart.__table__,
        EmailTemplate.__table__, EmailDraft.__table__,
        EmailDeliveryAttempt.__table__, EmailDeliveryInvestigation.__table__,
        EmailDeliveryInvestigationEvent.__table__, EmailWorkerRun.__table__,
        MarketingAutomationSettings.__table__, MarketingCampaignRun.__table__,
        MarketingProductExposure.__table__, EmailLegacyPayloadReviewEvent.__table__,
    ]


def inspect_customer_email_schema(connection):
    from sqlalchemy import inspect
    inspector = inspect(connection)
    existing_tables = set(inspector.get_table_names())
    table_reports = []
    for table in customer_email_schema_tables():
        name = table.name
        if name not in existing_tables:
            table_reports.append({
                "name": name, "exists": False, "missing_columns": [],
                "missing_indexes": [], "missing_unique": [],
                "missing_foreign_keys": [], "missing_primary_key": [],
            })
            continue
        columns = {column["name"] for column in inspector.get_columns(name)}
        indexes = {index["name"] for index in inspector.get_indexes(name)}
        missing_columns = sorted({column.name for column in table.columns} - columns)
        missing_indexes = sorted(index.name for index in table.indexes if index.name not in indexes)
        expected_unique = {
            tuple(column.name for column in constraint.columns)
            for constraint in table.constraints
            if constraint.__class__.__name__ == "UniqueConstraint"
        }
        actual_unique = {
            tuple(constraint.get("column_names") or ())
            for constraint in inspector.get_unique_constraints(name)
        }
        actual_unique.update(
            tuple(index.get("column_names") or ())
            for index in inspector.get_indexes(name) if index.get("unique")
        )
        missing_unique = sorted(",".join(cols) for cols in expected_unique - actual_unique)
        expected_fk = {
            (foreign_key.parent.name, foreign_key.column.table.name, foreign_key.column.name)
            for foreign_key in table.foreign_keys
        }
        actual_fk = {
            (column, foreign_key.get("referred_table"), referred_column)
            for foreign_key in inspector.get_foreign_keys(name)
            for column, referred_column in zip(
                foreign_key.get("constrained_columns") or (),
                foreign_key.get("referred_columns") or (),
            )
        }
        missing_fk = sorted(
            f"{column}->{target_table}.{target_column}"
            for column, target_table, target_column in expected_fk - actual_fk
        )
        expected_pk = tuple(column.name for column in table.primary_key.columns)
        actual_pk = tuple(inspector.get_pk_constraint(name).get("constrained_columns") or ())
        missing_pk = [] if not expected_pk or expected_pk == actual_pk else [",".join(expected_pk)]
        table_reports.append({
            "name": name, "exists": True, "missing_columns": missing_columns,
            "missing_indexes": missing_indexes, "missing_unique": missing_unique,
            "missing_foreign_keys": missing_fk, "missing_primary_key": missing_pk,
        })
    present = any(row["exists"] for row in table_reports)
    complete = all(
        row["exists"] and not any(row[key] for key in (
            "missing_columns", "missing_indexes", "missing_unique",
            "missing_foreign_keys", "missing_primary_key",
        ))
        for row in table_reports
    )
    base_missing = sorted({"admin_user", "order", "product"} - existing_tables)
    overall = "complete" if complete and not base_missing else (
        "not yet migrated" if not present else "incomplete"
    )
    return {"status": overall, "tables": table_reports, "base_missing": base_missing}


def customer_email_schema_report_lines(report):
    lines = []
    for row in report["tables"]:
        if not row["exists"]:
            lines.append(f"{row['name']}: missing table")
            continue
        problems = []
        for key, label in (
            ("missing_columns", "columns"), ("missing_indexes", "indexes"),
            ("missing_unique", "unique constraints"),
            ("missing_foreign_keys", "foreign keys"),
            ("missing_primary_key", "primary key"),
        ):
            if row[key]:
                problems.append(f"missing {label}: {', '.join(row[key])}")
        lines.append(f"{row['name']}: " + ("complete" if not problems else "; ".join(problems)))
    return lines


def ensure_database_schema(app: Flask):
    """Deprecated no-op; schema changes must use an explicit, scoped CLI command."""
    return None


def ensure_referral_account_schema():
    """Add account ownership for rewards profiles on PostgreSQL installs."""
    from sqlalchemy import text
    if db.engine.dialect.name != "postgresql":
        return
    with db.engine.begin() as connection:
        connection.execute(text("ALTER TABLE customer_profile ADD COLUMN IF NOT EXISTS account_id INTEGER REFERENCES customer_account(id)"))
        connection.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_customer_profile_account_id ON customer_profile (account_id)"))

def ensure_review_schema():
    """Add review title and customer ownership fields on PostgreSQL installs."""
    from sqlalchemy import text
    if db.engine.dialect.name != "postgresql":
        return
    migration_path = Path(__file__).resolve().parent.parent / "migrations" / "20261022_review_titles_and_accounts.sql"
    statements = migration_path.read_text(encoding="utf-8").split(";")
    with db.engine.begin() as connection:
        for statement in statements:
            statement = statement.strip()
            if statement:
                connection.execute(text(statement))


def ensure_referral_schema():
    """Bring existing PostgreSQL installs up to the referral model schema."""
    from sqlalchemy import text

    if db.engine.dialect.name != "postgresql":
        return

    migration_path = Path(__file__).resolve().parent.parent / "migrations" / "20261015_referrals_postgresql.sql"
    statements = migration_path.read_text(encoding="utf-8").split(";")
    with db.engine.begin() as connection:
        # Serialize app instances so concurrent Render workers don't race through DDL.
        connection.execute(text("SELECT pg_advisory_xact_lock(724930117)"))
        for statement in statements:
            statement = statement.strip()
            if statement:
                connection.execute(text(statement))


def ensure_cloudinary_image_columns():
    """Apply the focused, idempotent product image schema change for Cloudinary storage."""
    from sqlalchemy import text
    if is_postgresql_database():
        db.session.execute(text("ALTER TABLE product_image ADD COLUMN IF NOT EXISTS storage_backend VARCHAR(20) NOT NULL DEFAULT 'local'"))
        db.session.execute(text("ALTER TABLE product_image ADD COLUMN IF NOT EXISTS cloudinary_public_id VARCHAR(255)"))
        db.session.commit()
    elif is_sqlite_database():
        from sqlalchemy import inspect, text
        if "product_image" not in inspect(db.engine).get_table_names():
            raise click.ClickException("product_image table is missing; initialize the local store schema first.")
        with db.engine.begin() as connection:
            columns = {column["name"] for column in inspect(connection).get_columns("product_image")}
            if "storage_backend" not in columns:
                connection.execute(text("ALTER TABLE product_image ADD COLUMN storage_backend VARCHAR(20) NOT NULL DEFAULT 'local'"))
            if "cloudinary_public_id" not in columns:
                connection.execute(text("ALTER TABLE product_image ADD COLUMN cloudinary_public_id VARCHAR(255)"))
    else:
        raise click.ClickException(f"Unsupported database dialect for Cloudinary schema migration: {database_dialect_name()}")
def register_cli(app: Flask):
    @app.cli.command("init-db")
    def init_db():
        """Create tables, default categories, settings, starter catalogue, and optional first admin from env."""
        if not is_sqlite_database():
            raise click.ClickException("init-db is reserved for local SQLite setup. Use migrate-cloudinary-schema for the production Cloudinary columns.")
        db.create_all()
        ensure_columns()
        if not MediaShowcase.query.filter_by(slug="fitystores-tv").first():
            db.session.add(MediaShowcase(name="FityStores TV", title="FityStores TV", subtitle="See it. Love it. Shop it.", slug="fitystores-tv", page_identifier="home", placement_identifier="home_after_hero", layout="carousel", display_order=0, is_published=False, is_enabled=True))
        ensure_sample_images(app)
        categories = ensure_categories()
        ensure_starter_products(categories)
        env = __import__("os").environ
        whatsapp_number = env.get("SHOP_WHATSAPP_NUMBER", "254791305329")
        payment_number = env.get("SHOP_PAYMENT_NUMBER", "0141809661")
        settings = ShopSettings.query.first()
        if not settings:
            settings = ShopSettings(shop_name="FityStores", tagline="FityStores")
            db.session.add(settings)
        if not settings.whatsapp_number:
            settings.whatsapp_number = whatsapp_number
        if not settings.payment_number:
            settings.payment_number = payment_number
        username = app.config.get("ADMIN_USERNAME") or env.get("ADMIN_USERNAME")
        password = app.config.get("ADMIN_PASSWORD") or env.get("ADMIN_PASSWORD")
        if username and password and not AdminUser.query.filter_by(username=username).first():
            db.session.add(AdminUser(username=username, password_hash=generate_password_hash(password)))
            click.echo(f"Created admin user: {username}")
        db.session.commit()
        click.echo("FityStores database is ready.")

    @app.cli.command("migrate-design-studio-schema")
    def migrate_design_studio_schema():
        """Create the additive Design Studio tables and bootstrap safe admin roles."""
        from .services.design_studio import DesignStudioSchemaError, ensure_design_studio_schema
        from sqlalchemy.exc import SQLAlchemyError
        try:
            ensure_design_studio_schema()
        except (DesignStudioSchemaError, SQLAlchemyError) as exc:
            db.session.rollback()
            app.logger.exception("Design Studio schema migration failed.")
            raise click.ClickException(
                f"Design Studio schema migration failed: {exc}. No existing showcase tables were changed."
            ) from None
        click.echo("Design Studio schema is ready. Existing designs and roles were preserved.")

    @app.cli.command("migrate-support-chat-schema")
    @click.option("--confirmation", default="", help="Type APPLY SUPPORT CHAT MIGRATION.")
    @click.option("--backup-confirmation", default="", help="Type I HAVE A VERIFIED RESTORABLE BACKUP.")
    def migrate_support_chat_schema(confirmation, backup_confirmation):
        """Create support chat and FAQ knowledge tables after explicit confirmation."""
        from sqlalchemy import inspect, text
        from sqlalchemy.exc import SQLAlchemyError
        from .models import (
            SupportAgentPresence,
            SupportAttachment,
            SupportBotFAQ,
            SupportBotUnknownQuestion,
            SupportConversation,
            SupportMessage,
        )

        if (confirmation != "APPLY SUPPORT CHAT MIGRATION"
                or backup_confirmation != "I HAVE A VERIFIED RESTORABLE BACKUP"):
            raise click.ClickException(
                "Exact migration and verified-backup confirmations are required; no schema changes were made."
            )
        dialect = database_dialect_name()
        if dialect not in {"sqlite", "postgresql", "postgres"}:
            raise click.ClickException(
                f"Unsupported database dialect for support chat migration: {dialect}."
            )
        if os.environ.get("RENDER", "").lower() == "true" and dialect not in {"postgresql", "postgres"}:
            raise click.ClickException(
                "Render support chat migration requires the configured PostgreSQL DATABASE_URL; "
                "no schema changes were made."
            )

        required_base_tables = {"admin_user", "customer_account"}
        required_columns = {
            "support_conversation": {
                "id", "public_id", "account_id", "guest_token_hash", "topic", "status",
                "assigned_admin_id", "notification_status", "created_at", "updated_at",
                "last_message_at", "customer_first_name", "customer_last_name",
                "escalation_requested_at",
            },
            "support_message": {
                "id", "conversation_id", "sender_type", "sender_account_id",
                "sender_admin_id", "sender_name", "client_message_id", "body", "created_at",
            },
            "support_agent_presence": {"admin_id", "status", "heartbeat_at"},
            "support_attachment": {
                "id", "message_id", "filename", "content_type", "size_bytes",
                "data", "created_at",
            },
            "support_bot_faq": {
                "id", "topic", "question", "variations", "keywords", "answer",
                "active", "updated_by_admin_id", "created_at", "updated_at",
            },
            "support_bot_unknown_question": {
                "id", "question_hash", "question", "occurrences", "status",
                "first_seen_at", "last_seen_at", "last_conversation_id",
                "reviewed_at", "reviewed_by_admin_id", "created_at", "updated_at",
            },
        }
        try:
            with db.engine.begin() as connection:
                existing = set(inspect(connection).get_table_names())
                missing = required_base_tables - existing
                if missing:
                    raise click.ClickException(
                        "Base account/admin table(s) are missing: " + ", ".join(sorted(missing))
                    )
                if dialect in {"postgresql", "postgres"}:
                    locked = connection.execute(
                        text("SELECT pg_try_advisory_xact_lock(724930120)")
                    ).scalar_one()
                    if not locked:
                        raise click.ClickException(
                            "Another support chat migration is running; no schema changes were made."
                        )
                    migration_path = (
                        Path(__file__).resolve().parent.parent
                        / "migrations"
                        / "20261127_support_chat_postgresql.sql"
                    )
                    statements = [
                        statement.strip()
                        for statement in migration_path.read_text(encoding="utf-8").split(";")
                        if statement.strip()
                    ]
                    for statement in statements:
                        connection.execute(text(statement))
                else:
                    for model in (
                        SupportConversation,
                        SupportMessage,
                        SupportAttachment,
                        SupportAgentPresence,
                        SupportBotFAQ,
                        SupportBotUnknownQuestion,
                    ):
                        model.__table__.create(bind=connection, checkfirst=True)

                inspector = inspect(connection)
                table_names = set(inspector.get_table_names())
                for model in (SupportBotFAQ, SupportBotUnknownQuestion):
                    model.__table__.create(bind=connection, checkfirst=True)
                inspector = inspect(connection)
                table_names = set(inspector.get_table_names())
                incomplete = []
                for table_name, expected in required_columns.items():
                    if table_name == "support_conversation" and table_name in table_names:
                        name_migration = (
                            Path(__file__).resolve().parent.parent
                            / "migrations"
                            / "20261128_support_chat_customer_names.sql"
                        )
                        if dialect in {"postgresql", "postgres"}:
                            statements = [
                                statement.strip()
                                for statement in name_migration.read_text(encoding="utf-8").split(";")
                                if statement.strip()
                            ]
                            for statement in statements:
                                connection.execute(text(statement))
                        else:
                            actual_columns = {
                                column["name"] for column in inspector.get_columns(table_name)
                            }
                            for column_name in (
                                "customer_first_name",
                                "customer_last_name",
                                "escalation_requested_at",
                            ):
                                if column_name not in actual_columns:
                                    if column_name == "escalation_requested_at":
                                        connection.execute(text(
                                            "ALTER TABLE support_conversation "
                                            "ADD COLUMN escalation_requested_at DATETIME"
                                        ))
                                    else:
                                        connection.execute(text(
                                            "ALTER TABLE support_conversation ADD COLUMN "
                                            f"{column_name} VARCHAR(80) NOT NULL DEFAULT ''"
                                        ))
                        inspector = inspect(connection)
                    if table_name not in table_names:
                        incomplete.append(table_name + " (table missing)")
                        continue
                    actual = {column["name"] for column in inspector.get_columns(table_name)}
                    absent = expected - actual
                    if absent:
                        incomplete.append(table_name + " (missing " + ", ".join(sorted(absent)) + ")")
                if incomplete:
                    raise click.ClickException(
                        "Support chat schema is incomplete: " + "; ".join(incomplete)
                    )
        except click.ClickException:
            raise
        except (SQLAlchemyError, OSError) as exc:
            app.logger.exception("Support chat schema migration failed.")
            raise click.ClickException(
                f"Support chat migration failed ({type(exc).__name__}); "
                "the schema transaction was rolled back where supported."
            ) from None
        click.echo(
            "Support chat and bot knowledge schema is ready. "
            "Existing customer and order records were not changed."
        )

    @app.cli.command("migrate-support-bot-intelligence-schema")
    @click.option(
        "--confirmation",
        default="",
        help="Type APPLY SUPPORT BOT INTELLIGENCE MIGRATION.",
    )
    @click.option(
        "--backup-confirmation",
        default="",
        help="Type I HAVE A VERIFIED RESTORABLE BACKUP.",
    )
    def migrate_support_bot_intelligence_schema(confirmation, backup_confirmation):
        """Additive Bot Intelligence schema upgrade; never creates legacy bot tables."""
        from sqlalchemy import inspect, text
        from sqlalchemy.exc import SQLAlchemyError
        from .models import (
            SupportBotConfiguration,
            SupportBotFAQ,
            SupportBotFAQEmbedding,
            SupportBotInteraction,
            SupportBotFAQVariation,
            SupportBotKnowledgeAudit,
            SupportBotKnowledgeRelationship,
            SupportBotMessageFeedback,
            SupportBotUnknownQuestion,
        )

        if (
            confirmation != "APPLY SUPPORT BOT INTELLIGENCE MIGRATION"
            or backup_confirmation != "I HAVE A VERIFIED RESTORABLE BACKUP"
        ):
            raise click.ClickException(
                "Exact migration and verified-backup confirmations are required; "
                "no schema changes were made."
            )

        dialect = database_dialect_name()
        if dialect not in {"sqlite", "postgresql", "postgres"}:
            raise click.ClickException(
                f"Unsupported database dialect for Bot Intelligence migration: {dialect}."
            )
        if (
            os.environ.get("RENDER", "").lower() == "true"
            and dialect not in {"postgresql", "postgres"}
        ):
            raise click.ClickException(
                "Render Bot Intelligence migration requires configured PostgreSQL; "
                "no schema changes were made."
            )

        required_tables = {
            "admin_user",
            "support_conversation",
            "support_message",
            "support_bot_faq",
            "support_bot_unknown_question",
        }
        added_columns = {
            "support_bot_faq": {
                "title": "VARCHAR(240) NOT NULL DEFAULT ''",
                "description": "TEXT NOT NULL DEFAULT ''",
                "variations": "TEXT NOT NULL DEFAULT ''",
                "keywords": "TEXT NOT NULL DEFAULT ''",
                "answer": "TEXT NOT NULL DEFAULT ''",
                "action_type": (
                    "VARCHAR(32) NOT NULL DEFAULT 'answer_only' CHECK "
                    "(action_type IN ('answer_only', 'show_products', "
                    "'verify_order', 'connect_to_agent', 'call_support'))"
                ),
                "language": "VARCHAR(24) NOT NULL DEFAULT 'multi'",
                "priority": "INTEGER NOT NULL DEFAULT 0",
                "status": "VARCHAR(16) NOT NULL DEFAULT 'draft'",
                "review_date": "DATE",
                "created_by_admin_id": (
                    "INTEGER REFERENCES admin_user(id) ON DELETE SET NULL"
                ),
                "updated_by_admin_id": (
                    "INTEGER REFERENCES admin_user(id) ON DELETE SET NULL"
                ),
                "approved_by_admin_id": (
                    "INTEGER REFERENCES admin_user(id) ON DELETE SET NULL"
                ),
                "approved_at": "DATETIME",
            },
            "support_bot_unknown_question": {
                "admin_notes": "TEXT NOT NULL DEFAULT ''",
                "merged_into_id": (
                    "INTEGER REFERENCES support_bot_unknown_question(id) "
                    "ON DELETE SET NULL"
                ),
                "linked_faq_id": (
                    "INTEGER REFERENCES support_bot_faq(id) ON DELETE SET NULL"
                ),
            },
            "support_bot_interaction": {
                "resolution_details": "JSON",
            },
        }
        new_models = (
            SupportBotKnowledgeRelationship,
            SupportBotFAQEmbedding,
            SupportBotConfiguration,
            SupportBotInteraction,
            SupportBotMessageFeedback,
            SupportBotFAQVariation,
            SupportBotKnowledgeAudit,
        )

        try:
            with db.engine.begin() as connection:
                inspector = inspect(connection)
                existing_tables = set(inspector.get_table_names())
                missing_tables = required_tables - existing_tables
                if missing_tables:
                    raise click.ClickException(
                        "Existing support tables are missing: "
                        + ", ".join(sorted(missing_tables))
                        + ". Run the established support-chat migration first; "
                        "this command will not recreate them."
                    )

                if dialect in {"postgresql", "postgres"}:
                    locked = connection.execute(
                        text("SELECT pg_try_advisory_xact_lock(724930121)")
                    ).scalar_one()
                    if not locked:
                        raise click.ClickException(
                            "Another Bot Intelligence migration is running; "
                            "no schema changes were made."
                        )
                    migration_path = (
                        Path(__file__).resolve().parent.parent
                        / "migrations"
                        / "20261203_support_bot_intelligence.sql"
                    )
                    canonical_migration_path = (
                        Path(__file__).resolve().parent.parent
                        / "migrations"
                        / "20261204_support_bot_canonical_knowledge.sql"
                    )
                    multi_intent_migration_path = (
                        Path(__file__).resolve().parent.parent
                        / "migrations"
                        / "20261205_support_bot_multi_intent.sql"
                    )
                    for path in (
                        migration_path,
                        canonical_migration_path,
                        multi_intent_migration_path,
                    ):
                        statements = [
                            statement.strip()
                            for statement in path.read_text(encoding="utf-8").split(";")
                            if statement.strip()
                        ]
                        for statement in statements:
                            connection.execute(text(statement))
                else:
                    for table_name, columns in added_columns.items():
                        if not inspect(connection).has_table(table_name):
                            continue
                        existing_columns = {
                            column["name"]
                            for column in inspect(connection).get_columns(table_name)
                        }
                        for column_name, declaration in columns.items():
                            if column_name not in existing_columns:
                                connection.execute(
                                    text(
                                        f"ALTER TABLE {table_name} ADD COLUMN "
                                        f"{column_name} {declaration}"
                                    )
                                )
                    connection.execute(
                        text(
                            "UPDATE support_bot_faq SET title = question "
                            "WHERE title = ''"
                        )
                    )
                    connection.execute(
                        text(
                            "UPDATE support_bot_faq SET status = CASE "
                            "WHEN active THEN 'active' ELSE 'draft' END "
                            "WHERE status = 'draft'"
                        )
                    )
                    for model in new_models:
                        model.__table__.create(bind=connection, checkfirst=True)
                    interaction_columns = {
                        column["name"]
                        for column in inspect(connection).get_columns(
                            "support_bot_interaction"
                        )
                    }
                    if "resolved_faq_id" not in interaction_columns:
                        connection.execute(
                            text(
                                "ALTER TABLE support_bot_interaction ADD COLUMN "
                                "resolved_faq_id INTEGER REFERENCES support_bot_faq(id) "
                                "ON DELETE SET NULL"
                            )
                        )
                    if "resolution_details" not in interaction_columns:
                        connection.execute(
                            text(
                                "ALTER TABLE support_bot_interaction ADD COLUMN "
                                "resolution_details JSON"
                            )
                        )
                    connection.execute(
                        text(
                            "CREATE INDEX IF NOT EXISTS "
                            "ix_support_bot_interaction_resolved_faq_id "
                            "ON support_bot_interaction(resolved_faq_id)"
                        )
                    )
                    if dialect == "sqlite":
                        import re
                        from .services.support_bot_engine import normalized_text

                        legacy_faqs = connection.execute(
                            text(
                                "SELECT id, question, variations, status, "
                                "created_by_admin_id, updated_by_admin_id "
                                "FROM support_bot_faq"
                            )
                        ).mappings()
                        for faq in legacy_faqs:
                            candidates = [(faq["question"], True)]
                            candidates.extend(
                                (value.strip(), False)
                                for value in re.split(
                                    r"[\r\n;]+", faq["variations"] or ""
                                )
                                if value.strip()
                            )
                            seen = set()
                            actor_id = (
                                faq["created_by_admin_id"]
                                or faq["updated_by_admin_id"]
                            )
                            status = faq["status"] or "draft"
                            if status not in {"draft", "active", "archived"}:
                                status = "draft"
                            for question, is_primary in candidates:
                                normalized = normalized_text(question)[:1000]
                                if not normalized or normalized in seen:
                                    continue
                                seen.add(normalized)
                                connection.execute(
                                    text(
                                        "INSERT OR IGNORE INTO "
                                        "support_bot_faq_variation "
                                        "(faq_id, question, normalized_question, "
                                        "status, is_primary, created_by_admin_id, "
                                        "updated_by_admin_id, created_at, updated_at) "
                                        "VALUES (:faq_id, :question, :normalized, "
                                        ":status, :is_primary, :actor_id, :actor_id, "
                                        "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                                    ),
                                    {
                                        "faq_id": faq["id"],
                                        "question": question.strip(),
                                        "normalized": normalized,
                                        "status": status,
                                        "is_primary": is_primary,
                                        "actor_id": actor_id,
                                    },
                                )
                    for statement in (
                        "CREATE INDEX IF NOT EXISTS ix_support_bot_faq_status "
                        "ON support_bot_faq(status)",
                        "CREATE INDEX IF NOT EXISTS ix_support_bot_unknown_merged_into_id "
                        "ON support_bot_unknown_question(merged_into_id)",
                        "CREATE INDEX IF NOT EXISTS ix_support_bot_unknown_linked_faq_id "
                        "ON support_bot_unknown_question(linked_faq_id)",
                    ):
                        connection.execute(text(statement))

                if dialect in {"postgresql", "postgres"}:
                    connection.execute(
                        text(
                            "INSERT INTO support_bot_configuration "
                            "(id, confidence_threshold, max_results, generation_enabled, "
                            "created_at, updated_at) "
                            "VALUES (1, 0.58, 5, FALSE, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP) "
                            "ON CONFLICT (id) DO NOTHING"
                        )
                    )
                else:
                    connection.execute(
                        text(
                            "INSERT OR IGNORE INTO support_bot_configuration "
                            "(id, confidence_threshold, max_results, generation_enabled, "
                            "created_at, updated_at) "
                            "VALUES (1, 0.58, 5, 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                        )
                    )

                final_inspector = inspect(connection)
                absent_tables = {
                    model.__tablename__ for model in new_models
                } - set(final_inspector.get_table_names())
                if absent_tables:
                    raise click.ClickException(
                        "Bot Intelligence schema is incomplete; missing table(s): "
                        + ", ".join(sorted(absent_tables))
                    )
                for table_name, columns in added_columns.items():
                    actual_columns = {
                        column["name"]
                        for column in final_inspector.get_columns(table_name)
                    }
                    missing_columns = set(columns) - actual_columns
                    if missing_columns:
                        raise click.ClickException(
                            f"Bot Intelligence schema is incomplete for {table_name}: "
                            + ", ".join(sorted(missing_columns))
                        )
                canonical_columns = {
                    "support_bot_faq": {
                        "description",
                        "created_by_admin_id",
                        "approved_by_admin_id",
                        "approved_at",
                    },
                    "support_bot_interaction": {"resolved_faq_id"},
                }
                for table_name, columns in canonical_columns.items():
                    actual_columns = {
                        column["name"]
                        for column in final_inspector.get_columns(table_name)
                    }
                    missing_columns = columns - actual_columns
                    if missing_columns:
                        raise click.ClickException(
                            f"Canonical knowledge schema is incomplete for {table_name}: "
                            + ", ".join(sorted(missing_columns))
                        )
        except click.ClickException:
            raise
        except (SQLAlchemyError, OSError) as exc:
            app.logger.exception("Bot Intelligence schema migration failed.")
            raise click.ClickException(
                f"Bot Intelligence migration failed ({type(exc).__name__}); "
                "the schema transaction was rolled back where supported."
            ) from None

        click.echo(
            "Bot Intelligence schema is ready. Existing FAQ and unanswered-question "
            "records were preserved."
        )

    @app.cli.command("migrate-support-platform-schema")
    @click.option("--confirmation", default="", help="Type APPLY SUPPORT PLATFORM MIGRATION.")
    @click.option("--backup-confirmation", default="", help="Type I HAVE A VERIFIED RESTORABLE BACKUP.")
    def migrate_support_platform_schema(confirmation, backup_confirmation):
        """Add support roles, trainer access, agent lifecycle, and audit tables."""
        from sqlalchemy import inspect, text
        from sqlalchemy.exc import SQLAlchemyError
        from .models import (
            AdminUser,
            SupportAgentInvitation,
            SupportAgentNameChangeRequest,
            SupportAuditEvent,
            SupportConversation,
            SupportInternalNote,
        )

        if (confirmation != "APPLY SUPPORT PLATFORM MIGRATION"
                or backup_confirmation != "I HAVE A VERIFIED RESTORABLE BACKUP"):
            raise click.ClickException(
                "Exact migration and verified-backup confirmations are required; no schema changes were made."
            )
        dialect = database_dialect_name()
        if dialect not in {"sqlite", "postgresql", "postgres"}:
            raise click.ClickException(
                f"Unsupported database dialect for support platform migration: {dialect}."
            )
        if os.environ.get("RENDER", "").lower() == "true" and dialect not in {"postgresql", "postgres"}:
            raise click.ClickException(
                "Render support platform migration requires the configured PostgreSQL DATABASE_URL; "
                "no schema changes were made."
            )

        required_tables = {"admin_user", "support_conversation"}
        new_models = (
            SupportAgentInvitation,
            SupportAgentNameChangeRequest,
            SupportInternalNote,
            SupportAuditEvent,
        )
        try:
            with db.engine.begin() as connection:
                inspector = inspect(connection)
                existing_tables = set(inspector.get_table_names())
                missing = required_tables - existing_tables
                if missing:
                    raise click.ClickException(
                        "Required table(s) are missing: " + ", ".join(sorted(missing))
                    )
                owner_exists = connection.execute(
                    text("SELECT 1 FROM admin_user WHERE username = 'owner' LIMIT 1")
                ).first()
                if not owner_exists:
                    raise click.ClickException(
                        "The confirmed Super Admin account 'owner' was not found; no schema changes were made."
                    )

                if dialect in {"postgresql", "postgres"}:
                    locked = connection.execute(
                        text("SELECT pg_try_advisory_xact_lock(724930121)")
                    ).scalar_one()
                    if not locked:
                        raise click.ClickException(
                            "Another support platform migration is running; no schema changes were made."
                        )
                    migration_path = (
                        Path(__file__).resolve().parent.parent
                        / "migrations"
                        / "20261130_support_platform_postgresql.sql"
                    )
                    for statement in (
                        item.strip()
                        for item in migration_path.read_text(encoding="utf-8").split(";")
                        if item.strip()
                    ):
                        connection.execute(text(statement))
                    connection.execute(
                        text("UPDATE admin_user SET role = 'owner' WHERE username = 'owner'")
                    )
                    check_names = {
                        item["name"]
                        for item in inspect(connection).get_check_constraints("admin_user")
                    }
                    if "ck_admin_user_support_role" not in check_names:
                        connection.execute(text(
                            "ALTER TABLE admin_user ADD CONSTRAINT ck_admin_user_support_role "
                            "CHECK (role IN ('owner', 'admin', 'support_agent'))"
                        ))
                else:
                    column_migrations = {
                        "admin_user": {
                            "email": "VARCHAR(254)",
                            "role": "VARCHAR(20) NOT NULL DEFAULT 'admin' "
                                    "CHECK (role IN ('owner', 'admin', 'support_agent'))",
                            "active": "BOOLEAN NOT NULL DEFAULT 1",
                            "can_manage_support_agents": "BOOLEAN NOT NULL DEFAULT 0",
                            "support_knowledge_only": "BOOLEAN NOT NULL DEFAULT 0",
                            "display_name": "VARCHAR(100) NOT NULL DEFAULT ''",
                            "biography": "VARCHAR(500) NOT NULL DEFAULT ''",
                            "profile_image_url": "VARCHAR(500) NOT NULL DEFAULT ''",
                            "email_verified_at": "DATETIME",
                            "deleted_at": "DATETIME",
                        },
                        "support_conversation": {
                            "customer_rating": "INTEGER",
                            "customer_rating_comment": "VARCHAR(1000) NOT NULL DEFAULT ''",
                            "customer_rated_at": "DATETIME",
                        },
                    }
                    for table_name, columns in column_migrations.items():
                        existing_columns = {
                            column["name"]
                            for column in inspect(connection).get_columns(table_name)
                        }
                        for column_name, declaration in columns.items():
                            if column_name not in existing_columns:
                                connection.execute(text(
                                    f"ALTER TABLE {table_name} ADD COLUMN "
                                    f"{column_name} {declaration}"
                                ))
                    connection.execute(text(
                        "CREATE UNIQUE INDEX IF NOT EXISTS uq_admin_user_email "
                        "ON admin_user (email)"
                    ))
                    connection.execute(
                        text("UPDATE admin_user SET role = 'owner' WHERE username = 'owner'")
                    )
                    for model in new_models:
                        model.__table__.create(bind=connection, checkfirst=True)

                inspector = inspect(connection)
                actual_tables = set(inspector.get_table_names())
                incomplete = [model.__tablename__ for model in new_models
                              if model.__tablename__ not in actual_tables]
                user_columns = {
                    column["name"] for column in inspector.get_columns("admin_user")
                }
                conversation_columns = {
                    column["name"]
                    for column in inspector.get_columns("support_conversation")
                }
                if not {
                    "role",
                    "email",
                    "deleted_at",
                    "support_knowledge_only",
                } <= user_columns:
                    incomplete.append(
                        "admin_user (missing role/email/deleted_at/"
                        "support_knowledge_only)"
                    )
                if "customer_rating" not in conversation_columns:
                    incomplete.append("support_conversation (missing customer_rating)")
                if incomplete:
                    raise click.ClickException(
                        "Support platform schema is incomplete: " + "; ".join(incomplete)
                    )
        except click.ClickException:
            raise
        except (SQLAlchemyError, OSError) as exc:
            app.logger.exception("Support platform schema migration failed.")
            raise click.ClickException(
                f"Support platform migration failed ({type(exc).__name__}); "
                "the schema transaction was rolled back where supported."
            ) from None
        click.echo(
            "Support platform schema is ready. Existing customer, order, and conversation data were preserved."
        )


    @app.cli.command("run-marketing-automation")
    def run_marketing_automation_command():
        """Compatibility no-op: scheduled marketing email automation is paused."""
        click.echo(json.dumps({"status": "paused", "emails_sent": 0}, sort_keys=True))

    @app.cli.command("prepare-marketing-campaign-drafts")
    def prepare_marketing_campaign_drafts_command():
        """Prepare generated campaigns and optionally auto-schedule them behind explicit gates."""
        if not app.config.get("EMAIL_MARKETING_PREPARATION_ENABLED", False):
            click.echo(json.dumps({"status": "disabled", "created": 0}, sort_keys=True))
            return
        try:
            from .services.marketing_campaign_preparation import prepare_marketing_campaign_drafts
            result = prepare_marketing_campaign_drafts()
            click.echo(json.dumps(result, sort_keys=True))
        except Exception as exc:
            db.session.rollback()
            click.echo(json.dumps({"status": "failed", "error_type": type(exc).__name__, "created": 0}, sort_keys=True))
            raise click.ClickException("Campaign draft preparation failed; no campaign was dispatched.") from None

    @app.cli.command("check-customer-email-schema")
    def check_customer_email_schema():
        """Read the active database schema without creating or changing anything."""
        with db.engine.connect() as connection:
            report = inspect_customer_email_schema(connection)
        click.echo("Database dialect: " + database_dialect_name())
        for line in customer_email_schema_report_lines(report):
            click.echo(line)
        if report["base_missing"]:
            click.echo("Base store tables missing: " + ", ".join(report["base_missing"]))
        click.echo("Schema status: " + report["status"])
        if report["status"] == "complete":
            click.echo("Next step: no customer/email schema migration is needed.")
        else:
            click.echo("After confirming the target database and making a backup, the migration command is:")
            click.echo(
                'python -m flask --app manage:app migrate-customer-email-schema '
                '--confirmation "MIGRATE CUSTOMER EMAIL SCHEMA" '
                '--backup-confirmation "I HAVE A VERIFIED RESTORABLE BACKUP"'
            )


    @app.cli.command("migrate-customer-email-schema")
    @click.option("--confirmation", default="", help="Type MIGRATE CUSTOMER EMAIL SCHEMA.")
    @click.option("--backup-confirmation", default="", help="Type I HAVE A VERIFIED RESTORABLE BACKUP.")
    def migrate_customer_email_schema(confirmation, backup_confirmation):
        """Create only the additive account/email tables for the active database."""
        from sqlalchemy import inspect, text

        if (confirmation != "MIGRATE CUSTOMER EMAIL SCHEMA"
                or backup_confirmation != "I HAVE A VERIFIED RESTORABLE BACKUP"):
            raise click.ClickException(
                "Exact migration and verified-backup confirmations are required; no schema changes were made."
            )
        dialect = database_dialect_name()
        if dialect not in {"sqlite", "postgresql", "postgres"}:
            raise click.ClickException(
                f"Unsupported database dialect for customer/email schema migration: {dialect}."
            )
        if os.environ.get("RENDER", "").lower() == "true" and dialect != "postgresql":
            raise click.ClickException(
                "Render customer/email migration requires the configured PostgreSQL DATABASE_URL; "
                "no schema changes were made."
            )

        tables = customer_email_schema_tables()
        table_names = {table.name for table in tables}

        def validate_columns(connection):
            report = inspect_customer_email_schema(connection)
            incomplete = []
            for row in report["tables"]:
                if not row["exists"]:
                    incomplete.append(row["name"] + " (table missing)")
                    continue
                for key, label in (
                    ("missing_columns", "columns"),
                    ("missing_indexes", "indexes"),
                    ("missing_unique", "unique constraints"),
                    ("missing_foreign_keys", "foreign keys"),
                    ("missing_primary_key", "primary key"),
                ):
                    if row[key]:
                        incomplete.append(row["name"] + " (missing " + label + ": " + ", ".join(row[key]) + ")")
            if incomplete:
                raise click.ClickException("Existing customer/email table is incomplete: " + "; ".join(incomplete) + ". No changes from this migration were committed.")

        try:
            before = set(inspect(db.engine).get_table_names())
            missing_parents = {"admin_user", "order", "product"} - before
            if missing_parents:
                names = ", ".join(sorted(missing_parents))
                raise click.ClickException(
                    f"Base store schema is missing required table(s): {names}. "
                    "Initialize a new local store with init-db first; this command does not seed store data."
                )

            if dialect == "sqlite":
                # SQLAlchemy compiles the model constraints and indexes into SQLite DDL.
                # An explicit SQLite transaction makes the additive DDL rollback together.
                with db.engine.connect() as connection:
                    transaction = connection.begin()
                    try:
                        connection.exec_driver_sql("BEGIN IMMEDIATE")
                        db.metadata.create_all(
                            bind=connection, tables=tables, checkfirst=True
                        )
                        template_columns = {column["name"] for column in inspect(connection).get_columns("email_template")}
                        draft_columns = {column["name"] for column in inspect(connection).get_columns("email_draft")}
                        template_has_category_unique = any(
                            tuple(index.get("column_names") or ()) == ("category",)
                            for index in inspect(connection).get_unique_constraints("email_template")
                        )
                        if "name" not in template_columns or "blocks_json" not in template_columns or template_has_category_unique:
                            # SQLite cannot drop the old UNIQUE(category) constraint in place.
                            required_legacy_columns = {"id", "category", "subject", "headline", "message", "created_at", "updated_at"}
                            if not required_legacy_columns <= template_columns:
                                # Leave an unexpected partial table untouched; validation below fails closed.
                                template_has_category_unique = False
                            else:
                                supported_template_columns = required_legacy_columns | {"name", "blocks_json"}
                                unexpected_template_columns = template_columns - supported_template_columns
                                if unexpected_template_columns:
                                    raise click.ClickException(
                                        "Cannot rebuild email_template because unsupported column(s) would be lost: "
                                        + ", ".join(sorted(unexpected_template_columns))
                                        + ". Preserve or migrate these columns explicitly, then retry; "
                                        "the transaction was rolled back."
                                    )
                                connection.exec_driver_sql("DROP INDEX IF EXISTS ix_email_template_category")
                                connection.exec_driver_sql("ALTER TABLE email_template RENAME TO email_template_legacy")
                                db.metadata.tables["email_template"].create(bind=connection)
                                old_columns = {column["name"] for column in inspect(connection).get_columns("email_template_legacy")}
                                name_expr = "name" if "name" in old_columns else "'Saved template'"
                                blocks_expr = "blocks_json" if "blocks_json" in old_columns else "'[]'"
                                connection.exec_driver_sql(
                                    "INSERT INTO email_template (id, category, name, subject, headline, message, blocks_json, created_at, updated_at) "
                                    f"SELECT id, category, {name_expr}, subject, headline, message, {blocks_expr}, created_at, updated_at FROM email_template_legacy"
                                )
                                connection.exec_driver_sql("DROP TABLE email_template_legacy")
                        if "blocks_json" not in draft_columns:
                            connection.exec_driver_sql("ALTER TABLE email_draft ADD COLUMN blocks_json TEXT NOT NULL DEFAULT '[]'")
                        email_message_columns = {column["name"] for column in inspect(connection).get_columns("email_message")}
                        if "template_id" not in email_message_columns:
                            connection.exec_driver_sql("ALTER TABLE email_message ADD COLUMN template_id INTEGER")
                        connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_email_message_template_id ON email_message (template_id)")
                        account_columns = {column["name"] for column in inspect(connection).get_columns("customer_account")}
                        if "two_factor_enabled" not in account_columns:
                            connection.exec_driver_sql("ALTER TABLE customer_account ADD COLUMN two_factor_enabled BOOLEAN NOT NULL DEFAULT 0")
                        email_columns = {column["name"] for column in inspect(connection).get_columns("email_message")}
                        if "retry_count" not in email_columns:
                            connection.exec_driver_sql("ALTER TABLE email_message ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0")
                        if "provider_message_id" not in email_columns:
                            connection.exec_driver_sql("ALTER TABLE email_message ADD COLUMN provider_message_id VARCHAR(255)")
                        connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_email_message_provider_message_id ON email_message (provider_message_id)")
                        from .services.email_outbox_schema import apply_email_outbox_migration
                        apply_email_outbox_migration(connection, dialect)
                        from .services.email_test_purpose_migration import apply_email_test_purpose_migration
                        apply_email_test_purpose_migration(connection, dialect)
                        from .services.email_delivery_ops import apply_email_delivery_ops_migration
                        apply_email_delivery_ops_migration(connection, dialect)
                        from .services.email_legacy_reviews import apply_email_legacy_review_migration
                        apply_email_legacy_review_migration(connection, dialect)
                        from .services.consent_audit import apply_consent_audit_migration
                        apply_consent_audit_migration(connection, dialect)
                        from .services.marketing_campaign_schema import apply_marketing_campaign_schema
                        apply_marketing_campaign_schema(connection, dialect)
                        from .services.marketing_campaign_preparation_schema import apply_marketing_campaign_preparation_schema
                        apply_marketing_campaign_preparation_schema(connection, dialect)
                        from .services.marketing_automation_settings_schema import apply_marketing_automation_settings_schema
                        apply_marketing_automation_settings_schema(connection, dialect)
                        validate_columns(connection)
                        from .services.consent_audit import apply_customer_data_erasure_migration
                        apply_customer_data_erasure_migration(connection, dialect)
                        transaction.commit()
                    except Exception:
                        transaction.rollback()
                        raise
            else:
                # All related migrations share one non-blocking transaction lock.
                from .services.email_migrations import (
                    HISTORICAL_MIGRATIONS, MIGRATION_HISTORY_ID, acquire_migration_lock,
                    ensure_history_table, record_migration,
                    validate_customer_email_history, validate_history_checksums,
                    has_legacy_email_schema,
                )
                with db.engine.begin() as connection:
                    acquire_migration_lock(connection)
                    history_existed = inspect(connection).has_table("email_migration_history")
                    if not history_existed and has_legacy_email_schema(connection):
                        raise click.ClickException(
                            "Existing customer/email schema has no verified migration history. "
                            "Run the explicit reconcile-customer-email-migration-history command after review; "
                            "no migration was applied."
                        )
                    ensure_history_table(connection)
                    if history_existed:
                        validate_history_checksums(connection)
                    else:
                        record_migration(connection, MIGRATION_HISTORY_ID, state="applied",
                                         evidence="central checksum ledger installed before first customer/email migration")
                        for migration_id in HISTORICAL_MIGRATIONS:
                            migration = Path(__file__).resolve().parent.parent / "migrations" / f"{migration_id}.sql"
                            for statement in migration.read_text(encoding="utf-8").split(";"):
                                statement = statement.strip()
                                if statement:
                                    connection.execute(text(statement))
                            record_migration(connection, migration_id, state="applied",
                                             evidence="executed by migrate-customer-email-schema in the ledger transaction")

                    validate_customer_email_history(connection)
                    email_columns = {column["name"] for column in inspect(connection).get_columns("email_message")}
                    if "retry_count" not in email_columns:
                        connection.execute(text("ALTER TABLE email_message ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0"))
                    from .services.email_outbox_schema import apply_email_outbox_migration
                    apply_email_outbox_migration(connection, dialect)
                    from .services.email_test_purpose_migration import apply_email_test_purpose_migration
                    apply_email_test_purpose_migration(connection, dialect)
                    from .services.email_delivery_ops import apply_email_delivery_ops_migration
                    apply_email_delivery_ops_migration(connection, dialect)
                    from .services.email_legacy_reviews import apply_email_legacy_review_migration
                    apply_email_legacy_review_migration(connection, dialect)
                    from .services.consent_audit import apply_consent_audit_migration
                    apply_consent_audit_migration(connection, dialect)
                    from .services.marketing_campaign_schema import apply_marketing_campaign_schema
                    apply_marketing_campaign_schema(connection, dialect)
                    from .services.marketing_campaign_preparation_schema import apply_marketing_campaign_preparation_schema
                    apply_marketing_campaign_preparation_schema(connection, dialect)
                    from .services.marketing_automation_settings_schema import apply_marketing_automation_settings_schema
                    apply_marketing_automation_settings_schema(connection, dialect)
                    validate_columns(connection)
                    from .services.consent_audit import apply_customer_data_erasure_migration
                    apply_customer_data_erasure_migration(connection, dialect)

            after = set(inspect(db.engine).get_table_names())
        except click.ClickException:
            raise
        except Exception as exc:
            db.session.rollback()
            detail = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            raise click.ClickException(
                f"Customer/email schema migration failed for {dialect} "
                f"({detail}); the transaction was rolled back where supported."
            ) from None

        created = sorted((after - before) & table_names)
        existed = sorted(before & table_names)
        click.echo(f"Customer account/email schema ready for {dialect}.")
        click.echo("Created tables: " + (", ".join(created) if created else "none"))
        click.echo("Already existing tables: " + (", ".join(existed) if existed else "none"))
        click.echo(
            "Existing customer, order, and product records were not modified. "
            "Legacy email-purpose metadata may have been normalized."
        )


    @app.cli.command("reconcile-customer-email-migration-history")
    @click.option("--confirmation", default="", help="Type RECONCILE VERIFIED CUSTOMER EMAIL SCHEMA.")
    @click.option("--backup-confirmation", default="", help="Type I HAVE A VERIFIED RESTORABLE BACKUP.")
    def reconcile_customer_email_migration_history(confirmation, backup_confirmation):
        """Record an explicit schema-based reconciliation for historic migrations."""
        if (confirmation != "RECONCILE VERIFIED CUSTOMER EMAIL SCHEMA"
                or backup_confirmation != "I HAVE A VERIFIED RESTORABLE BACKUP"):
            raise click.ClickException(
                "Exact reconciliation and verified-backup confirmations are required; no history was recorded."
            )
        from .services.email_migrations import (
            HISTORICAL_MIGRATIONS, MIGRATION_HISTORY_ID, acquire_migration_lock,
            ensure_history_table, history_rows, record_migration,
            validate_history_checksums, verify_legacy_schema, has_legacy_email_schema,
        )
        try:
            from sqlalchemy import inspect

            with db.engine.begin() as connection:
                acquire_migration_lock(connection)
                if connection.dialect.name == "sqlite":
                    connection.exec_driver_sql("BEGIN IMMEDIATE")
                if not has_legacy_email_schema(connection):
                    raise click.ClickException("No existing customer/email schema was found to reconcile.")

                history_exists = inspect(connection).has_table("email_migration_history")
                if history_exists:
                    ensure_history_table(connection)
                missing_ids = set(validate_history_checksums(connection))
                evidence = verify_legacy_schema(connection, "public")
                existing = history_rows(connection)
                if not history_exists:
                    ensure_history_table(connection)

                # The checksum registry also contains later migrations that are
                # intentionally pending at reconciliation time. Account for
                # every reported omission explicitly; only the history ledger
                # and the four validated historical entries are written here.
                reconciliation_ids = {MIGRATION_HISTORY_ID, *HISTORICAL_MIGRATIONS}
                pending_ids = missing_ids - reconciliation_ids
                pending_evidence = (
                    " Later registered migrations remain pending: " + ", ".join(sorted(pending_ids)) + "."
                    if pending_ids else ""
                )

                record_migration(connection, MIGRATION_HISTORY_ID, state="applied",
                                 evidence="central checksum ledger installed after strict historical schema validation."
                                 + pending_evidence)
                for migration_id in HISTORICAL_MIGRATIONS:
                    if migration_id in missing_ids and migration_id not in existing:
                        record_migration(
                            connection, migration_id, state="reconciled_schema",
                            evidence="complete historical schema strictly validated; historical SQL was not executed; "
                                     + "; ".join(evidence)[:700] + pending_evidence,
                        )
                from .services.email_migrations import validate_customer_email_history
                validate_customer_email_history(connection)
            click.echo("Historical migration state recorded as reconciled_schema where absent. Original file execution is not asserted.")
        except Exception as exc:
            db.session.rollback()
            from scripts.customer_email_schema_guard import GuardError
            from .services.email_migrations import MigrationLockBusy
            detail = (
                str(exc)
                if isinstance(exc, (GuardError, MigrationLockBusy, ValueError))
                else type(exc).__name__
            )
            raise click.ClickException(
                f"Customer/email schema reconciliation failed ({detail}); transaction rolled back."
            ) from None


    @app.cli.command("inspect-legacy-email-payloads")
    def inspect_legacy_email_payloads_command():
        """Read-only metadata report for legacy outbox payloads."""
        from .services.email_legacy_reviews import inspect_legacy_email_payloads
        try:
            findings = inspect_legacy_email_payloads()
        except Exception as exc:
            db.session.rollback()
            raise click.ClickException(f"Legacy email payload inspection failed ({type(exc).__name__}).") from None
        click.echo(json.dumps({"event": "legacy_email_payload_preflight", "dry_run": True,
                               "findings": findings}, sort_keys=True, default=str))


    @app.cli.command("process-email-queue")
    @click.option("--limit", type=click.IntRange(1, 500), default=50, show_default=True)
    @click.option("--max-seconds", type=click.IntRange(1, 3600), default=300, show_default=True)
    @click.option("--confirmation", default="", help="Type RUN EMAIL QUEUE to authorize this one-shot batch.")
    def process_email_queue_command(limit, max_seconds, confirmation):
        """Run one bounded outbox batch; provider calls are never activated at app startup."""
        if confirmation != "RUN EMAIL QUEUE":
            raise click.ClickException("Email queue execution requires --confirmation 'RUN EMAIL QUEUE'; no messages were dispatched.")
        from .services.customer_mail import process_email_queue
        stopping = {"requested": False}
        previous_handler = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, lambda _signum, _frame: stopping.__setitem__("requested", True))
        try:
            result = process_email_queue(
                limit=limit, max_seconds=max_seconds,
                should_stop=lambda: stopping["requested"],
            )
        except Exception as exc:
            db.session.rollback()
            raise click.ClickException(f"Email queue processing stopped ({type(exc).__name__}).") from None
        finally:
            signal.signal(signal.SIGTERM, previous_handler)
        click.echo(json.dumps({"event": "email_queue_run_complete", **result}, sort_keys=True))
        if result.get("not_configured"):
            raise click.ClickException("Email provider is not configured; no message was dispatched.")
        if result.get("failed"):
            raise click.ClickException(
                f"Queue batch recorded {result['failed']} failed message(s); inspect queue health and logs."
            )

    @app.cli.command("process-marketing-email-queue")
    @click.option("--limit", type=click.IntRange(1, 100), default=25, show_default=True)
    @click.option("--max-seconds", type=click.IntRange(1, 3600), default=240, show_default=True)
    @click.option("--confirmation", default="", help="Type RUN MARKETING EMAIL QUEUE.")
    def process_marketing_email_queue_command(limit, max_seconds, confirmation):
        """Run one bounded batch restricted to due, approved campaign messages."""
        if confirmation != "RUN MARKETING EMAIL QUEUE":
            raise click.ClickException(
                "Marketing queue execution requires --confirmation "
                "'RUN MARKETING EMAIL QUEUE'; no messages were dispatched."
            )
        from .services.customer_mail import process_marketing_email_queue
        stopping = {"requested": False}
        previous_handler = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, lambda _signum, _frame: stopping.__setitem__("requested", True))
        try:
            result = process_marketing_email_queue(
                limit=limit, max_seconds=max_seconds,
                should_stop=lambda: stopping["requested"],
                confirmation=confirmation,
            )
        except Exception as exc:
            db.session.rollback()
            raise click.ClickException(
                f"Marketing email queue processing stopped ({type(exc).__name__})."
            ) from None
        finally:
            signal.signal(signal.SIGTERM, previous_handler)
        click.echo(json.dumps({"event": "marketing_email_queue_run_complete", **result}, sort_keys=True))
        if result.get("not_configured"):
            raise click.ClickException("Email provider is not configured; no message was dispatched.")
        if result.get("failed"):
            raise click.ClickException(
                f"Marketing queue batch recorded {result['failed']} failed message(s); inspect queue health and logs."
            )

    @app.cli.command("process-transactional-email-queue")
    @click.option("--limit", type=click.IntRange(1, 500), default=25, show_default=True)
    @click.option("--max-seconds", type=click.IntRange(1, 3600), default=240, show_default=True)
    @click.option("--confirmation", default="", help="Type RUN TRANSACTIONAL EMAIL QUEUE.")
    def process_transactional_email_queue_command(limit, max_seconds, confirmation):
        """Run one bounded batch restricted to approved transactional kinds."""
        if confirmation != "RUN TRANSACTIONAL EMAIL QUEUE":
            raise click.ClickException(
                "Transactional queue execution requires --confirmation "
                "'RUN TRANSACTIONAL EMAIL QUEUE'; no messages were dispatched."
            )
        from .services.customer_mail import process_transactional_email_queue
        stopping = {"requested": False}
        previous_handler = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, lambda _signum, _frame: stopping.__setitem__("requested", True))
        try:
            result = process_transactional_email_queue(
                limit=limit, max_seconds=max_seconds,
                should_stop=lambda: stopping["requested"],
            )
        except Exception as exc:
            db.session.rollback()
            raise click.ClickException(
                f"Transactional email queue processing stopped ({type(exc).__name__})."
            ) from None
        finally:
            signal.signal(signal.SIGTERM, previous_handler)
        click.echo(json.dumps({"event": "transactional_email_queue_run_complete", **result}, sort_keys=True))
        if result.get("not_configured"):
            raise click.ClickException("Email provider is not configured; no message was dispatched.")
        if result.get("legacy_review_schema_unavailable"):
            raise click.ClickException(
                "Legacy email payload review schema is unavailable; no transactional message was dispatched."
            )
        if result.get("failed"):
            raise click.ClickException(
                f"Transactional queue batch recorded {result['failed']} failed message(s); inspect queue health and logs."
            )

    @app.cli.command("dispatch-admin-test-email")
    @click.option("--message-id", type=click.IntRange(1), required=True)
    @click.option("--confirmation", default="", help="Type RUN SINGLE ADMIN TEST EMAIL.")
    def dispatch_admin_test_email_command(message_id, confirmation):
        """Dispatch one queued, unlinked admin test only to MAIL_TEST_ADDRESS."""
        if confirmation != "RUN SINGLE ADMIN TEST EMAIL":
            raise click.ClickException(
                "Admin test dispatch requires --confirmation "
                "'RUN SINGLE ADMIN TEST EMAIL'; no message was dispatched."
            )
        from .services.customer_mail import process_admin_test_email
        try:
            result = process_admin_test_email(message_id)
        except Exception as exc:
            db.session.rollback()
            raise click.ClickException(
                f"Admin test dispatch stopped ({type(exc).__name__}); no other message was selected."
            ) from None
        click.echo(json.dumps({"event": "admin_test_email_dispatch_complete", **result}, sort_keys=True))
        if result.get("not_configured"):
            raise click.ClickException("Email provider is not configured; no message was dispatched.")
        if result.get("failed"):
            raise click.ClickException("Admin test message failed; it was not automatically retried.")
        if result.get("sent") != 1:
            raise click.ClickException(
                "This invocation did not dispatch the selected admin test; inspect its current status."
            )


    @app.cli.command("email-queue-health")
    def email_queue_health_command():
        """Report queue counts and oldest queued time; never dispatch messages."""
        from .services.customer_mail import email_queue_health
        try:
            result = email_queue_health()
        except Exception as exc:
            db.session.rollback()
            raise click.ClickException(f"Email queue health check failed ({type(exc).__name__}).") from None
        click.echo(json.dumps({"event": "email_queue_health", **result}, sort_keys=True))


    @app.cli.command("cleanup-email-payloads")
    @click.option("--retention-days", type=click.IntRange(1, 3650), default=30, show_default=True)
    @click.option("--limit", type=click.IntRange(1, 500), default=200, show_default=True)
    @click.option("--execute", is_flag=True, help="Clear eligible payloads. Omit for dry-run reporting.")
    def cleanup_email_payloads_command(retention_days, limit, execute):
        """Dry-run-first, bounded deletion of rendered email bodies only."""
        from .services.email_retention import cleanup_email_payloads
        try:
            result = cleanup_email_payloads(
                retention_days=retention_days, limit=limit, dry_run=not execute,
            )
        except Exception as exc:
            db.session.rollback()
            raise click.ClickException(f"Email payload cleanup failed ({type(exc).__name__}).") from None
        click.echo(json.dumps({"event": "email_payload_cleanup", **result}, sort_keys=True))


    @app.cli.command("recover-stale-email-claims")
    @click.option("--age-minutes", type=click.IntRange(1, 1440), default=30, show_default=True)
    def recover_stale_email_claims_command(age_minutes):
        """Mark interrupted provider dispatches as ambiguous for manual review."""
        from .services.customer_mail import recover_stale_email_claims
        try:
            count = recover_stale_email_claims(age_minutes=age_minutes)
        except Exception as exc:
            db.session.rollback()
            raise click.ClickException(f"Stale email claim recovery failed ({type(exc).__name__}).") from None
        click.echo(f"Marked {count} stale dispatch claim(s) as ambiguous; none were resent.")


    @app.cli.command("migrate-marketing-suppression-schema")
    @click.option("--confirmation", default="", help="Type APPLY MARKETING SUPPRESSION MIGRATION.")
    @click.option("--backup-confirmation", default="", help="Type I HAVE A VERIFIED RESTORABLE BACKUP.")
    def migrate_marketing_suppression_schema(confirmation, backup_confirmation):
        """Explicitly install the versioned, additive PostgreSQL suppression schema."""
        if (confirmation != "APPLY MARKETING SUPPRESSION MIGRATION"
                or backup_confirmation != "I HAVE A VERIFIED RESTORABLE BACKUP"):
            raise click.ClickException(
                "Exact migration and verified-backup confirmations are required; no schema changes were made."
            )
        if database_dialect_name() != "postgresql":
            raise click.ClickException("Marketing suppression schema migration is PostgreSQL-only.")
        from .services.marketing_suppressions import (
            MIGRATION_ID, apply_marketing_suppression_migration,
        )
        try:
            from .services.email_migrations import (
                acquire_migration_lock, validate_customer_email_history,
            )
            with db.engine.begin() as connection:
                acquire_migration_lock(connection)
                validate_customer_email_history(connection, require_complete=True)
                from scripts.customer_email_schema_guard import validate_schema
                validate_schema(connection, "public", allow_approved_missing=False)
                applied = apply_marketing_suppression_migration(connection)
                from .services.consent_audit import apply_customer_data_erasure_migration
                apply_customer_data_erasure_migration(connection, "postgresql")
            click.echo(
                "Marketing suppression schema migration "
                + ("applied" if applied else "already applied and validated")
                + f": {MIGRATION_ID}."
            )
            click.echo(
                "Suppression schema, conservative legacy suppression history, "
                "and customer-erasure trigger policy were applied."
            )
        except Exception as exc:
            db.session.rollback()
            detail = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            raise click.ClickException(
                f"Marketing suppression migration failed ({detail}); "
                "the PostgreSQL transaction was rolled back."
            ) from None


    @app.cli.command("check-marketing-suppression-schema")
    def check_marketing_suppression_schema():
        """Read-only validation for the marketing suppression schema."""
        from .services.marketing_suppressions import validate_marketing_suppression_schema
        if database_dialect_name() != "postgresql":
            raise click.ClickException("Marketing suppression schema check requires PostgreSQL.")
        try:
            with db.engine.connect() as connection:
                validate_marketing_suppression_schema(connection)
        except Exception as exc:
            raise click.ClickException(
                f"Marketing suppression schema validation failed ({type(exc).__name__})."
            ) from None
        click.echo("Marketing suppression schema validation passed.")


    @app.cli.command("migrate-postgresql-feature-schema")
    def migrate_postgresql_feature_schema():
        """Apply the existing referral/review/cart-counter DDL explicitly on PostgreSQL."""
        if not is_postgresql_database():
            raise click.ClickException("This migration is for PostgreSQL only.")
        from sqlalchemy import inspect, text
        required = {"order", "shop_settings", "product", "review", "customer_account"}
        try:
            with db.engine.begin() as connection:
                connection.execute(text("SELECT pg_advisory_xact_lock(724930118)"))
                missing = required - set(inspect(connection).get_table_names())
                if missing:
                    raise click.ClickException(
                        "Base tables required by the referral/review migration are missing: "
                        + ", ".join(sorted(missing))
                        + ". Run the base and customer/email migrations first."
                    )
                migration_paths = (
                    Path(__file__).resolve().parent.parent / "migrations" / "20261015_referrals_postgresql.sql",
                    Path(__file__).resolve().parent.parent / "migrations" / "20261022_review_titles_and_accounts.sql",
                    Path(__file__).resolve().parent.parent / "migrations" / "20261022_referral_account_ownership.sql",
                )
                for migration_path in migration_paths:
                    for statement in migration_path.read_text(encoding="utf-8").split(";"):
                        statement = statement.strip()
                        if statement:
                            connection.execute(text(statement))
                CartAddCount.__table__.create(bind=connection, checkfirst=True)
        except click.ClickException:
            raise
        except Exception as exc:
            raise click.ClickException(
                f"PostgreSQL feature schema migration failed ({type(exc).__name__}); "
                "the transaction was rolled back."
            ) from None
        click.echo("PostgreSQL referral, review, and cart-counter schema is ready.")

    @app.cli.command("migrate-media-showcases")
    def migrate_media_showcases():
        """Safely ensure only the Media Showcase feature tables exist."""
        try:
            from .services.media_showcases import ensure_media_showcase_schema
            ensure_media_showcase_schema()
            click.echo("Media Showcase tables and indexes are ready; existing records were not modified.")
        except Exception as exc:
            db.session.rollback()
            raise click.ClickException(
                f"Media Showcase schema setup failed ({type(exc).__name__}); transactional changes were rolled back where supported."
            ) from None

    @app.cli.command("migrate-upcoming-products")
    def migrate_upcoming_products():
        """Create the additive Upcoming Products table without sample merchandise."""
        from sqlalchemy import inspect
        if db.engine.dialect.name not in {"sqlite", "postgresql"}:
            raise click.ClickException("Upcoming Products migration supports SQLite and PostgreSQL only.")
        if not inspect(db.engine).has_table("product"):
            raise click.ClickException("The product table is missing. Initialize the store schema first.")
        try:
            from .services.upcoming_products import ensure_upcoming_product_schema
            ensure_upcoming_product_schema()
            click.echo("Upcoming Products and voting tables are ready. Existing store records were not modified.")
        except Exception as exc:
            db.session.rollback()
            raise click.ClickException(f"Upcoming Products migration failed ({type(exc).__name__}); no catalogue records were changed.") from None

    @app.cli.command("migrate-customer-notifications")
    def migrate_customer_notifications():
        """Create customer notification tables and publish any pending terms update."""
        from .customer.routes import TERMS_ACCEPTANCE_VERSION
        from .services.customer_notifications import (
            ensure_customer_notification_schema,
            sync_terms_update_notifications,
        )
        try:
            ensure_customer_notification_schema(TERMS_ACCEPTANCE_VERSION)
            recipients = sync_terms_update_notifications(TERMS_ACCEPTANCE_VERSION)
        except Exception as exc:
            db.session.rollback()
            raise click.ClickException(
                f"Customer notification migration failed ({type(exc).__name__})."
            ) from None
        click.echo(
            "Customer notification schema is ready. "
            f"Terms-update notifications sent to {recipients} active customer(s)."
        )

    @app.cli.command("migrate-cloudinary-schema")
    def migrate_cloudinary_schema():
        """Add the Cloudinary product image columns with safe, idempotent database-specific DDL."""
        ensure_cloudinary_image_columns()
        click.echo("Cloudinary product image schema is ready.")

    @app.cli.command("migrate-mamba-collection-schema")
    def migrate_mamba_collection_schema():
        """Create the persistent Mamba collection tables without changing catalogue records."""
        from sqlalchemy import inspect
        if db.engine.dialect.name not in {"sqlite", "postgresql"}:
            raise click.ClickException("Mamba collection migration supports SQLite and PostgreSQL only.")
        if not inspect(db.engine).has_table("product"):
            raise click.ClickException("The product table is missing. Initialize the store database first.")
        try:
            with db.engine.begin() as connection:
                MambaCollection.__table__.create(bind=connection, checkfirst=True)
                MambaCollectionItem.__table__.create(bind=connection, checkfirst=True)
        except Exception as exc:
            raise click.ClickException(
                f"Mamba collection migration failed ({type(exc).__name__}); no catalogue records were changed."
            ) from None
        click.echo("Mamba collection schema is ready. No catalogue records were changed.")

    @app.cli.command("migrate-product-details-schema")
    def migrate_product_details_schema():
        """Create additive rich product-content tables without changing existing product data."""
        from sqlalchemy import inspect, text
        from .models import ProductContentSection, ProductDetails, ProductVariantDetails

        if db.engine.dialect.name not in {"sqlite", "postgresql"}:
            raise click.ClickException("Product details migration supports SQLite and PostgreSQL only.")
        try:
            with db.engine.begin() as connection:
                inspector = inspect(connection)
                required = {"product", "product_variant", "product_image"}
                missing = required - set(inspector.get_table_names())
                if missing:
                    raise click.ClickException(
                        "Base product schema is missing required table(s): "
                        + ", ".join(sorted(missing))
                        + ". Install the store and variant schemas first."
                    )
                if connection.dialect.name == "postgresql":
                    connection.execute(text("SELECT pg_advisory_xact_lock(724930119)"))
                for model in (ProductDetails, ProductVariantDetails, ProductContentSection):
                    model.__table__.create(bind=connection, checkfirst=True)
                    actual = {column["name"] for column in inspect(connection).get_columns(model.__tablename__)}
                    expected = {column.name for column in model.__table__.columns}
                    missing_columns = expected - actual
                    if missing_columns:
                        raise click.ClickException(
                            f"Existing {model.__tablename__} table is incomplete: "
                            + ", ".join(sorted(missing_columns))
                            + ". No existing records were changed."
                        )
        except click.ClickException:
            raise
        except Exception as exc:
            raise click.ClickException(
                f"Product details migration failed ({type(exc).__name__}); "
                "the schema transaction was rolled back where supported."
            ) from None
        click.echo("Product details schema is ready. Existing product and order records were not changed.")

    @app.cli.command("migrate-order-tracking-schema")
    def migrate_order_tracking_schema():
        """Add structured delivery destinations and staff-recorded map updates."""
        from sqlalchemy import inspect, text
        from .models import OrderLocationUpdate

        dialect = db.engine.dialect.name
        if dialect not in {"sqlite", "postgresql"}:
            raise click.ClickException("Order tracking migration supports SQLite and PostgreSQL only.")
        order_migrations = {
            "delivery_country": "VARCHAR(80) NOT NULL DEFAULT 'Kenya'",
            "delivery_county": "VARCHAR(80) NOT NULL DEFAULT ''",
            "delivery_town": "VARCHAR(100) NOT NULL DEFAULT ''",
            "delivery_estate": "VARCHAR(120) NOT NULL DEFAULT ''",
            "delivery_street": "VARCHAR(120) NOT NULL DEFAULT ''",
            "delivery_landmark": "VARCHAR(180) NOT NULL DEFAULT ''",
            "delivery_latitude": "FLOAT",
            "delivery_longitude": "FLOAT",
        }
        try:
            with db.engine.begin() as connection:
                inspector = inspect(connection)
                required = {"order", "admin_user"}
                missing = required - set(inspector.get_table_names())
                if missing:
                    raise click.ClickException(
                        "Order tracking migration requires existing table(s): "
                        + ", ".join(sorted(missing))
                        + ". Initialize the store database first."
                    )
                if dialect == "postgresql":
                    connection.execute(text("SELECT pg_advisory_xact_lock(724930135)"))
                    migration_path = Path(__file__).resolve().parent.parent / "migrations" / "20261204_order_delivery_tracking.sql"
                    for statement in migration_path.read_text(encoding="utf-8").split(";"):
                        if statement.strip():
                            connection.execute(text(statement.strip()))
                else:
                    order_columns = {
                        column["name"] for column in inspect(connection).get_columns("order")
                    }
                    for column_name, declaration in order_migrations.items():
                        if column_name not in order_columns:
                            connection.execute(text(
                                f'ALTER TABLE "order" ADD COLUMN {column_name} {declaration}'
                            ))
                    OrderLocationUpdate.__table__.create(bind=connection, checkfirst=True)

                inspector = inspect(connection)
                order_columns = {
                    column["name"] for column in inspector.get_columns("order")
                }
                missing_order_columns = set(order_migrations) - order_columns
                location_columns = {
                    column["name"]
                    for column in inspector.get_columns(OrderLocationUpdate.__tablename__)
                }
                expected_location_columns = {
                    column.name for column in OrderLocationUpdate.__table__.columns
                }
                missing_location_columns = expected_location_columns - location_columns
                if missing_order_columns or missing_location_columns:
                    missing_details = []
                    if missing_order_columns:
                        missing_details.append(
                            "order." + ", order.".join(sorted(missing_order_columns))
                        )
                    if missing_location_columns:
                        missing_details.append(
                            OrderLocationUpdate.__tablename__ + "."
                            + ", ".join(sorted(missing_location_columns))
                        )
                    raise click.ClickException(
                        "Order tracking schema is incomplete: "
                        + "; ".join(missing_details)
                    )
        except click.ClickException:
            raise
        except Exception as exc:
            app.logger.exception("Order tracking schema migration failed.")
            raise click.ClickException(
                f"Order tracking migration failed ({type(exc).__name__}); "
                "existing order records were preserved."
            ) from None
        click.echo("Order tracking schema is ready. Existing orders were preserved.")

    @app.cli.command("migrate-payment-security-schema")
    def migrate_payment_security_schema():
        """Add durable STK request idempotency without changing existing payments."""
        from sqlalchemy import inspect, text

        dialect = db.engine.dialect.name
        if dialect not in {"sqlite", "postgresql"}:
            raise click.ClickException("Payment security migration supports SQLite and PostgreSQL only.")
        try:
            with db.engine.begin() as connection:
                inspector = inspect(connection)
                if "payment_attempt" not in inspector.get_table_names():
                    raise click.ClickException(
                        "Payment security migration requires the payment_attempt table. "
                        "Initialize the store database first."
                    )
                if dialect == "postgresql":
                    connection.execute(text("SELECT pg_advisory_xact_lock(724930137)"))
                    migration_path = Path(__file__).resolve().parent.parent / "migrations" / "20261206_daraja_payment_idempotency.sql"
                    for statement in migration_path.read_text(encoding="utf-8").split(";"):
                        if statement.strip():
                            connection.execute(text(statement.strip()))
                else:
                    columns = {
                        column["name"]
                        for column in inspect(connection).get_columns("payment_attempt")
                    }
                    if "idempotency_key" not in columns:
                        connection.execute(text(
                            "ALTER TABLE payment_attempt ADD COLUMN idempotency_key VARCHAR(96)"
                        ))
                    connection.execute(text(
                        "CREATE UNIQUE INDEX IF NOT EXISTS ix_payment_attempt_idempotency_key "
                        "ON payment_attempt (idempotency_key)"
                    ))

                inspector = inspect(connection)
                attempt_columns = {
                    column["name"]
                    for column in inspector.get_columns("payment_attempt")
                }
                if "idempotency_key" not in attempt_columns:
                    raise click.ClickException(
                        "Payment security schema is incomplete: "
                        "payment_attempt.idempotency_key is missing."
                    )
                if not any(
                    index.get("name") == "ix_payment_attempt_idempotency_key"
                    and index.get("unique")
                    for index in inspector.get_indexes("payment_attempt")
                ):
                    raise click.ClickException(
                        "Payment security schema is incomplete: "
                        "idempotency key uniqueness is missing."
                    )
        except click.ClickException:
            raise
        except Exception as exc:
            app.logger.exception("Payment security schema migration failed.")
            raise click.ClickException(
                f"Payment security migration failed ({type(exc).__name__}); "
                "existing payment records were preserved."
            ) from None
        click.echo("Payment security schema is ready. Existing payments were preserved.")

    @app.cli.command("migrate-customer-address-book-schema")
    def migrate_customer_address_book_schema():
        """Create customer-owned delivery and pickup addresses."""
        from sqlalchemy import inspect, text
        from .models import CustomerAddress, CustomerWishlistItem

        dialect = db.engine.dialect.name
        if dialect not in {"sqlite", "postgresql"}:
            raise click.ClickException("Customer address migration supports SQLite and PostgreSQL only.")
        try:
            with db.engine.begin() as connection:
                inspector = inspect(connection)
                required = {"customer_account", "order", "product"}
                missing = required - set(inspector.get_table_names())
                if missing:
                    raise click.ClickException(
                        "Customer address migration requires existing table(s): "
                        + ", ".join(sorted(missing))
                        + ". Initialize the store database first."
                    )
                if dialect == "postgresql":
                    connection.execute(text("SELECT pg_advisory_xact_lock(724930136)"))
                    migration_path = Path(__file__).resolve().parent.parent / "migrations" / "20261205_customer_address_book.sql"
                    for statement in migration_path.read_text(encoding="utf-8").split(";"):
                        if statement.strip():
                            connection.execute(text(statement.strip()))
                else:
                    order_columns = {
                        column["name"] for column in inspect(connection).get_columns("order")
                    }
                    if "delivery_country" not in order_columns:
                        connection.execute(text(
                            'ALTER TABLE "order" ADD COLUMN delivery_country '
                            "VARCHAR(80) NOT NULL DEFAULT 'Kenya'"
                        ))
                    CustomerAddress.__table__.create(bind=connection, checkfirst=True)
                    CustomerWishlistItem.__table__.create(bind=connection, checkfirst=True)

                inspector = inspect(connection)
                order_columns = {
                    column["name"] for column in inspector.get_columns("order")
                }
                address_columns = {
                    column["name"]
                    for column in inspector.get_columns(CustomerAddress.__tablename__)
                }
                missing_address_columns = {
                    column.name for column in CustomerAddress.__table__.columns
                } - address_columns
                if "delivery_country" not in order_columns or missing_address_columns:
                    missing_details = []
                    if "delivery_country" not in order_columns:
                        missing_details.append("order.delivery_country")
                    if missing_address_columns:
                        missing_details.append(
                            CustomerAddress.__tablename__ + "."
                            + ", ".join(sorted(missing_address_columns))
                        )
                    raise click.ClickException(
                        "Customer address schema is incomplete: "
                        + "; ".join(missing_details)
                    )
                wishlist_columns = {
                    column["name"]
                    for column in inspector.get_columns(CustomerWishlistItem.__tablename__)
                }
                missing_wishlist_columns = {
                    column.name for column in CustomerWishlistItem.__table__.columns
                } - wishlist_columns
                if missing_wishlist_columns:
                    raise click.ClickException(
                        "Customer wishlist schema is incomplete: "
                        + CustomerWishlistItem.__tablename__ + "."
                        + ", ".join(sorted(missing_wishlist_columns))
                    )
        except click.ClickException:
            raise
        except Exception as exc:
            app.logger.exception("Customer address schema migration failed.")
            raise click.ClickException(
                f"Customer address migration failed ({type(exc).__name__}); "
                "existing customer and order records were preserved."
            ) from None
        click.echo("Customer address and wishlist schemas are ready. Existing customer and order records were preserved.")

    @app.cli.command("migrate-product-image-crops")
    def migrate_product_image_crops():
        """Create additive per-image crop settings without changing product images."""
        from .services.product_image_crops import ensure_product_image_crop_schema
        try:
            ensure_product_image_crop_schema()
        except Exception as exc:
            raise click.ClickException(
                f"Product image crop migration failed ({type(exc).__name__}); existing product images were not changed."
            ) from None
        app.extensions["product_image_crop_schema_ready"] = True
        click.echo("Product image crop settings schema is ready. Existing product images were not changed.")

    @app.cli.command("migrate-category-thumbnails-schema")
    def migrate_category_thumbnails_schema():
        """Create the category thumbnail table without changing category or product records."""
        from sqlalchemy import inspect
        if db.engine.dialect.name not in {"sqlite", "postgresql"}:
            raise click.ClickException("Category thumbnail migration supports SQLite and PostgreSQL only.")
        if not inspect(db.engine).has_table("category"):
            raise click.ClickException("The category table is missing. Initialize the store database first.")
        try:
            CategoryThumbnail.__table__.create(bind=db.engine, checkfirst=True)
        except Exception as exc:
            raise click.ClickException(
                f"Category thumbnail migration failed ({type(exc).__name__}); no catalogue records were changed."
            ) from None
        click.echo("Category thumbnail schema is ready. No catalogue records were changed.")

    @app.cli.command("migrate-home-category-cards")
    def migrate_home_category_cards():
        """Create homepage category-card storage without changing catalogue rows."""
        from .services.home_category_cards import ensure_home_category_card_schema
        try:
            ensure_home_category_card_schema()
        except Exception as exc:
            raise click.ClickException(
                f"Homepage category-card migration failed ({type(exc).__name__}); no catalogue records were changed."
            ) from None
        app.extensions["home_category_card_schema_ready"] = True
        click.echo("Homepage category-card schema is ready. No catalogue records were changed.")

    @app.cli.command("migrate-home-sponsor-logos")
    def migrate_home_sponsor_logos():
        """Create homepage sponsor-logo storage without changing catalogue rows."""
        from .services.sponsor_logos import ensure_sponsor_logo_schema
        try:
            ensure_sponsor_logo_schema()
        except Exception as exc:
            raise click.ClickException(
                f"Homepage sponsor-logo migration failed ({type(exc).__name__}); no existing records were changed."
            ) from None
        app.extensions["sponsor_logo_schema_ready"] = True
        click.echo("Homepage sponsor-logo schema is ready. No existing records were changed.")

    @app.cli.command("migrate-storefront-banners")
    def migrate_storefront_banners():
        """Create banner storage and migrate existing storefront hero content."""
        from .services.storefront_banners import ensure_storefront_banner_schema
        try:
            ensure_storefront_banner_schema()
        except Exception as exc:
            raise click.ClickException(
                f"Storefront banner migration failed ({type(exc).__name__}); existing page content was not changed."
            ) from None
        app.extensions["storefront_banner_schema_ready"] = True
        click.echo(
            "Storefront banner schema is ready. Existing storefront heroes are available to edit."
        )

    @app.cli.command("export-product-image-map")
    @click.option("--output", "output_path", type=click.Path(dir_okay=False, path_type=Path), help="Write CSV mapping to this file instead of stdout.")
    def export_product_image_map(output_path=None):
        """Export product image rows, including Cloudinary IDs, for inspection or production backfill."""
        rows = product_image_inventory_rows()
        fieldnames = ["product_id", "product_slug", "product_sku", "product_name", "image_id", "filename", "sort_order", "is_primary", "storage_backend", "cloudinary_public_id"]
        if output_path:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            with output_path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
            click.echo(f"Exported {len(rows)} product image rows to {output_path}")
            return
        writer = csv.DictWriter(click.get_text_stream("stdout"), fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    @app.cli.command("backfill-cloudinary-image-ids")
    @click.option("--mapping", "mapping_path", required=True, type=click.Path(exists=True, dir_okay=False), help="CSV or JSON mapping exported from the migrated database.")
    @click.option("--apply", is_flag=True, help="Persist changes. Without this flag the command is a dry run.")
    @click.option("--ignore-filename", is_flag=True, help="Match by product identifier even when production still has sample filenames.")
    def backfill_cloudinary_image_ids_command(mapping_path, apply, ignore_filename):
        """Update existing product image rows with known Cloudinary public IDs without uploading assets."""
        ensure_cloudinary_image_columns()
        rows = load_cloudinary_image_mapping(mapping_path)
        migrated, skipped, missing, failed = backfill_cloudinary_image_ids(rows, apply=apply, ignore_filename=ignore_filename)
        mode = "applied" if apply else "dry-run"
        click.echo(f"Done ({mode}). migrated={migrated} skipped={skipped} missing={missing} failed={failed}")
    @app.cli.command("migrate-product-images")
    def migrate_product_images():
        """Upload accessible legacy local product images to Cloudinary."""
        ensure_cloudinary_image_columns()
        migrated = skipped = failed = missing = 0
        for image in ProductImage.query.order_by(ProductImage.id).all():
            if image.cloudinary_public_id:
                skipped += 1
                click.echo(f"skip image {image.id}: already has Cloudinary public id")
                continue
            if image.filename.startswith("sample-"):
                skipped += 1
                click.echo(f"skip image {image.id}: sample image")
                continue
            image_path = legacy_local_image_path(image)
            if not image_path or not image_path.is_file():
                missing += 1
                click.echo(f"missing image {image.id}: {image.filename}")
                continue
            public_id = f"fity/legacy/product-image-{image.id}"
            try:
                upload_image_bytes(image_path.read_bytes(), public_id)
            except ImageStorageError as exc:
                failed += 1
                db.session.rollback()
                click.echo(f"fail image {image.id}: {exc}")
                continue
            image.cloudinary_public_id = public_id
            image.storage_backend = "cloudinary"
            db.session.commit()
            migrated += 1
            click.echo(f"migrated image {image.id}: {image.filename}")
        click.echo(f"Done. migrated={migrated} skipped={skipped} missing={missing} failed={failed}")

    @app.cli.command("create-admin")
    @click.argument("username")
    @click.password_option()
    def create_admin(username, password):
        if is_sqlite_database():
            db.create_all()
            ensure_columns()
        if AdminUser.query.filter_by(username=username).first():
            raise click.ClickException("That username already exists.")
        db.session.add(AdminUser(username=username, password_hash=generate_password_hash(password)))
        db.session.commit()
        click.echo(f"Created admin user: {username}")

def register_errors(app: Flask):
    @app.errorhandler(404)
    def not_found(error):
        return __import__("flask").render_template("errors/404.html"), 404

    @app.errorhandler(500)
    def server_error(error):
        # Failed PostgreSQL statements leave the current transaction aborted.
        db.session.rollback()
        return __import__("flask").render_template("errors/500.html"), 500

def slugify(value: str) -> str:
    import re
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value.lower()).strip("-")
    return value or "item"


def product_image_inventory_rows():
    rows = []
    images = ProductImage.query.join(Product).order_by(Product.id, ProductImage.sort_order, ProductImage.id).all()
    for image in images:
        rows.append({
            "product_id": image.product_id,
            "product_slug": image.product.slug if image.product else "",
            "product_sku": image.product.sku if image.product else "",
            "product_name": image.product.name if image.product else "",
            "image_id": image.id,
            "filename": image.filename,
            "sort_order": image.sort_order,
            "is_primary": image.is_primary,
            "storage_backend": image.storage_backend,
            "cloudinary_public_id": image.cloudinary_public_id or "",
        })
    return rows


def load_cloudinary_image_mapping(path):
    mapping_path = Path(path)
    if not mapping_path.is_file():
        raise click.ClickException(f"Mapping file not found: {mapping_path}")
    if mapping_path.suffix.lower() == ".json":
        rows = json.loads(mapping_path.read_text(encoding="utf-8"))
        if isinstance(rows, dict):
            rows = rows.get("images", [])
    else:
        with mapping_path.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
    if not isinstance(rows, list):
        raise click.ClickException("Mapping file must contain a list of image rows.")
    return rows


def mapping_value(row, *names):
    for name in names:
        value = row.get(name)
        if value not in (None, ""):
            return str(value).strip()
    return ""


def image_matches_mapping(image, row, ignore_filename=False):
    product = image.product
    product_slug = mapping_value(row, "product_slug", "slug")
    product_sku = mapping_value(row, "product_sku", "sku")
    product_id = mapping_value(row, "product_id")
    filename = mapping_value(row, "filename")
    image_id = mapping_value(row, "image_id", "id", "product_image_id")
    product_matches = False
    if product_slug and product and product.slug == product_slug:
        product_matches = True
    if product_sku and product and product.sku == product_sku:
        product_matches = True
    if product_id and str(image.product_id) == product_id:
        product_matches = True
    if product_matches:
        return ignore_filename or not filename or image.filename == filename
    if image_id and not any([product_slug, product_sku, product_id, filename]):
        return str(image.id) == image_id
    return False


def backfill_cloudinary_image_ids(mapping_rows, apply=False, ignore_filename=False):
    migrated = skipped = missing = failed = 0
    for row in mapping_rows:
        public_id = mapping_value(row, "cloudinary_public_id", "public_id")
        if not public_id:
            failed += 1
            click.echo("fail mapping row: missing cloudinary_public_id")
            continue
        matches = [image for image in ProductImage.query.join(Product).all() if image_matches_mapping(image, row, ignore_filename=ignore_filename)]
        if not matches:
            missing += 1
            label = mapping_value(row, "product_slug", "product_sku", "product_id", "image_id", "filename") or "unmatched row"
            click.echo(f"missing image record for mapping: {label}")
            continue
        if len(matches) > 1:
            failed += 1
            label = mapping_value(row, "product_slug", "product_sku", "product_id", "image_id", "filename") or public_id
            click.echo(f"fail mapping row: matched multiple image records for {label}")
            continue
        image = matches[0]
        if image.cloudinary_public_id == public_id and image.storage_backend == "cloudinary":
            skipped += 1
            click.echo(f"skip image {image.id}: already mapped to {public_id}")
            continue
        if image.cloudinary_public_id and image.cloudinary_public_id != public_id:
            skipped += 1
            click.echo(f"skip image {image.id}: already has a different Cloudinary public id")
            continue
        migrated += 1
        action = "map" if apply else "would map"
        click.echo(f"{action} image {image.id} ({image.product.slug if image.product else image.product_id}, {image.filename}) -> {public_id}")
        if apply:
            image.cloudinary_public_id = public_id
            image.storage_backend = "cloudinary"
            db.session.add(image)
    if apply:
        db.session.commit()
    else:
        db.session.rollback()
    return migrated, skipped, missing, failed

def ensure_categories():
    categories = {}
    for name in DEFAULT_CATEGORIES:
        category = Category.query.filter_by(name=name).first()
        if not category:
            category = Category(name=name, slug=slugify(name))
            db.session.add(category)
        categories[name] = category
    db.session.flush()
    return categories

def ensure_starter_products(categories):
    for item in STARTER_PRODUCTS:
        product = Product.query.filter_by(sku=item["sku"]).first() or Product.query.filter_by(slug=slugify(item["name"])).first()
        if product:
            continue
        product = Product(
            name=item["name"],
            slug=unique_product_slug(item["name"]),
            sku=item["sku"],
            category=categories[item["category"]],
            description=item["description"],
            price_cents=item["price_cents"],
            stock_quantity=item["stock_quantity"],
            low_stock_threshold=3,
            active=item.get("active", True),
            featured=item.get("featured", False),
        )
        product.images.append(ProductImage(filename=item["image"], alt_text=item["alt"], is_primary=True))
        db.session.add(product)

def unique_product_slug(name, product_id=None):
    base = slugify(name)
    slug = base
    i = 2
    while True:
        query = Product.query.filter_by(slug=slug)
        if product_id:
            query = query.filter(Product.id != product_id)
        if not query.first():
            return slug
        slug = f"{base}-{i}"
        i += 1

def ensure_sample_images(app):
    upload_dir = Path(app.config["UPLOAD_FOLDER"])
    upload_dir.mkdir(parents=True, exist_ok=True)
    for filename, (label, color, path_data) in SAMPLE_IMAGES.items():
        path = upload_dir / filename
        if path.exists():
            continue
        svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 540 540" role="img" aria-label="{label} sample product image"><rect width="540" height="540" rx="34" fill="#fff"/><circle cx="420" cy="120" r="54" fill="#F2F2F2"/><path d="{path_data}" fill="{color}" opacity="0.94"/><path d="M90 420 H450" stroke="#D1D5DB" stroke-width="18" stroke-linecap="round"/><text x="270" y="475" text-anchor="middle" font-family="Arial, sans-serif" font-size="28" font-weight="700" fill="#252525">{label}</text><text x="270" y="505" text-anchor="middle" font-family="Arial, sans-serif" font-size="16" fill="#606060">sample image - replace with owner photo</text></svg>'''
        path.write_text(svg, encoding="utf-8")

def ensure_columns():
    """Small SQLite-friendly migration helper for beginner local installs."""
    from sqlalchemy import inspect, text
    inspector = inspect(db.engine)
    table_names = inspector.get_table_names()

    if "order" in table_names:
        order_columns = {column["name"] for column in inspector.get_columns("order")}
        order_migrations = {
            "delivery_country": "VARCHAR(80) NOT NULL DEFAULT 'Kenya'",
            "delivery_county": "VARCHAR(80) NOT NULL DEFAULT ''",
            "delivery_town": "VARCHAR(100) NOT NULL DEFAULT ''",
            "delivery_estate": "VARCHAR(120) NOT NULL DEFAULT ''",
            "delivery_street": "VARCHAR(120) NOT NULL DEFAULT ''",
            "delivery_landmark": "VARCHAR(180) NOT NULL DEFAULT ''",
            "delivery_latitude": "FLOAT",
            "delivery_longitude": "FLOAT",
        }
        for column_name, declaration in order_migrations.items():
            if column_name not in order_columns:
                db.session.execute(text(
                    f'ALTER TABLE "order" ADD COLUMN {column_name} {declaration}'
                ))

    if "product" in table_names:
        product_columns = {column["name"] for column in inspector.get_columns("product")}
        if "sku" not in product_columns:
            db.session.execute(text('ALTER TABLE product ADD COLUMN sku VARCHAR(80) DEFAULT ""'))
        if "previous_price_cents" not in product_columns:
            db.session.execute(text('ALTER TABLE product ADD COLUMN previous_price_cents INTEGER'))
        if "reserved_quantity" not in product_columns:
            db.session.execute(text('ALTER TABLE product ADD COLUMN reserved_quantity INTEGER DEFAULT 0 NOT NULL'))
        if "unit_cost_cents" not in product_columns:
            db.session.execute(text('ALTER TABLE product ADD COLUMN unit_cost_cents INTEGER'))
        if "low_stock_threshold" not in product_columns:
            db.session.execute(text('ALTER TABLE product ADD COLUMN low_stock_threshold INTEGER DEFAULT 3 NOT NULL'))
        if "active" not in product_columns:
            db.session.execute(text('ALTER TABLE product ADD COLUMN active BOOLEAN DEFAULT 1 NOT NULL'))
        if "featured" not in product_columns:
            db.session.execute(text('ALTER TABLE product ADD COLUMN featured BOOLEAN DEFAULT 0 NOT NULL'))
        if "size_options" not in product_columns:
            db.session.execute(text('ALTER TABLE product ADD COLUMN size_options VARCHAR(255) DEFAULT ""'))
        if "color_options" not in product_columns:
            db.session.execute(text('ALTER TABLE product ADD COLUMN color_options VARCHAR(255) DEFAULT ""'))

    if "product_image" in table_names:
        image_columns = {column["name"] for column in inspector.get_columns("product_image")}
        if "alt_text" not in image_columns:
            db.session.execute(text('ALTER TABLE product_image ADD COLUMN alt_text VARCHAR(255) DEFAULT "Product image" NOT NULL'))
        if "sort_order" not in image_columns:
            db.session.execute(text('ALTER TABLE product_image ADD COLUMN sort_order INTEGER DEFAULT 0 NOT NULL'))
        if "is_primary" not in image_columns:
            db.session.execute(text('ALTER TABLE product_image ADD COLUMN is_primary BOOLEAN DEFAULT 0 NOT NULL'))
        if "storage_backend" not in image_columns:
            db.session.execute(text("ALTER TABLE product_image ADD COLUMN storage_backend VARCHAR(20) DEFAULT 'local' NOT NULL"))
        if "cloudinary_public_id" not in image_columns:
            db.session.execute(text('ALTER TABLE product_image ADD COLUMN cloudinary_public_id VARCHAR(255)'))

    if "product_variant" in table_names:
        variant_columns = {column["name"] for column in inspector.get_columns("product_variant")}
        if "sku" not in variant_columns:
            db.session.execute(text('ALTER TABLE product_variant ADD COLUMN sku VARCHAR(80) DEFAULT ""'))
        if "size" not in variant_columns:
            db.session.execute(text('ALTER TABLE product_variant ADD COLUMN size VARCHAR(50) DEFAULT ""'))
        if "color" not in variant_columns:
            db.session.execute(text('ALTER TABLE product_variant ADD COLUMN color VARCHAR(50) DEFAULT ""'))
        if "style" not in variant_columns:
            db.session.execute(text('ALTER TABLE product_variant ADD COLUMN style VARCHAR(80) DEFAULT ""'))
        if "material" not in variant_columns:
            db.session.execute(text('ALTER TABLE product_variant ADD COLUMN material VARCHAR(80) DEFAULT ""'))
        if "pack_size" not in variant_columns:
            db.session.execute(text('ALTER TABLE product_variant ADD COLUMN pack_size VARCHAR(80) DEFAULT ""'))
        if "price_cents" not in variant_columns:
            db.session.execute(text('ALTER TABLE product_variant ADD COLUMN price_cents INTEGER'))
        if "previous_price_cents" not in variant_columns:
            db.session.execute(text('ALTER TABLE product_variant ADD COLUMN previous_price_cents INTEGER'))
        if "unit_cost_cents" not in variant_columns:
            db.session.execute(text('ALTER TABLE product_variant ADD COLUMN unit_cost_cents INTEGER'))
        if "stock_quantity" not in variant_columns:
            db.session.execute(text('ALTER TABLE product_variant ADD COLUMN stock_quantity INTEGER DEFAULT 0 NOT NULL'))
        if "reserved_quantity" not in variant_columns:
            db.session.execute(text('ALTER TABLE product_variant ADD COLUMN reserved_quantity INTEGER DEFAULT 0 NOT NULL'))
        if "low_stock_threshold" not in variant_columns:
            db.session.execute(text('ALTER TABLE product_variant ADD COLUMN low_stock_threshold INTEGER DEFAULT 3 NOT NULL'))
        if "active" not in variant_columns:
            db.session.execute(text('ALTER TABLE product_variant ADD COLUMN active BOOLEAN DEFAULT 1 NOT NULL'))
        if "image_id" not in variant_columns:
            db.session.execute(text('ALTER TABLE product_variant ADD COLUMN image_id INTEGER'))
        if "sort_order" not in variant_columns:
            db.session.execute(text('ALTER TABLE product_variant ADD COLUMN sort_order INTEGER DEFAULT 0 NOT NULL'))

    if "inventory_movement" in table_names:
        movement_columns = {column["name"] for column in inspector.get_columns("inventory_movement")}
        if "admin_id" not in movement_columns:
            db.session.execute(text('ALTER TABLE inventory_movement ADD COLUMN admin_id INTEGER'))
        if "variant_id" not in movement_columns:
            db.session.execute(text('ALTER TABLE inventory_movement ADD COLUMN variant_id INTEGER'))

    if "customer_profile" not in table_names or "referral_click" not in table_names:
        db.create_all()
        inspector = inspect(db.engine)
        table_names = inspector.get_table_names()

    if "order" in table_names:
        order_columns = {column["name"] for column in inspector.get_columns("order")}
        if "tracking_token" not in order_columns:
            db.session.execute(text('ALTER TABLE "order" ADD COLUMN tracking_token VARCHAR(96) DEFAULT "" NOT NULL'))
        if "payment_reference" not in order_columns:
            db.session.execute(text('ALTER TABLE "order" ADD COLUMN payment_reference VARCHAR(120) DEFAULT ""'))
        if "payment_proof_filename" not in order_columns:
            db.session.execute(text('ALTER TABLE "order" ADD COLUMN payment_proof_filename VARCHAR(255) DEFAULT ""'))
        if "delivery_fee_cents" not in order_columns:
            db.session.execute(text('ALTER TABLE "order" ADD COLUMN delivery_fee_cents INTEGER DEFAULT 0 NOT NULL'))
        if "discount_cents" not in order_columns:
            db.session.execute(text('ALTER TABLE "order" ADD COLUMN discount_cents INTEGER DEFAULT 0 NOT NULL'))
        if "has_unconfirmed_prices" not in order_columns:
            db.session.execute(text('ALTER TABLE "order" ADD COLUMN has_unconfirmed_prices BOOLEAN DEFAULT 0 NOT NULL'))
        if "referral_code" not in order_columns:
            db.session.execute(text('ALTER TABLE "order" ADD COLUMN referral_code VARCHAR(40) DEFAULT ""'))
        if "referrer_key" not in order_columns:
            db.session.execute(text('ALTER TABLE "order" ADD COLUMN referrer_key VARCHAR(120) DEFAULT ""'))
        if "notes" not in order_columns:
            db.session.execute(text('ALTER TABLE "order" ADD COLUMN notes TEXT DEFAULT ""'))
        for order in Order.query.filter((Order.tracking_token == None) | (Order.tracking_token == "")).all():
            from secrets import token_urlsafe
            order.tracking_token = token_urlsafe(32)

    if "order_item" in table_names:
        item_columns = {column["name"] for column in inspector.get_columns("order_item")}
        if "unit_cost_cents" not in item_columns:
            db.session.execute(text('ALTER TABLE order_item ADD COLUMN unit_cost_cents INTEGER'))
        if "variant_id" not in item_columns:
            db.session.execute(text('ALTER TABLE order_item ADD COLUMN variant_id INTEGER'))
        if "variant_label" not in item_columns:
            db.session.execute(text('ALTER TABLE order_item ADD COLUMN variant_label VARCHAR(255) DEFAULT ""'))
        if "sku" not in item_columns:
            db.session.execute(text('ALTER TABLE order_item ADD COLUMN sku VARCHAR(80) DEFAULT ""'))
        if "size" not in item_columns:
            db.session.execute(text('ALTER TABLE order_item ADD COLUMN size VARCHAR(50)'))
        if "color" not in item_columns:
            db.session.execute(text('ALTER TABLE order_item ADD COLUMN color VARCHAR(50)'))

    if "payment_attempt" in table_names:
        attempt_columns = {column["name"] for column in inspector.get_columns("payment_attempt")}
        if "idempotency_key" not in attempt_columns:
            db.session.execute(text('ALTER TABLE payment_attempt ADD COLUMN idempotency_key VARCHAR(96)'))
        db.session.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_payment_attempt_idempotency_key "
            "ON payment_attempt (idempotency_key)"
        ))
        if "provider" not in attempt_columns:
            db.session.execute(text('ALTER TABLE payment_attempt ADD COLUMN provider VARCHAR(40) DEFAULT "Manual M-Pesa" NOT NULL'))
        if "status" not in attempt_columns:
            db.session.execute(text('ALTER TABLE payment_attempt ADD COLUMN status VARCHAR(30) DEFAULT "pending" NOT NULL'))
        if "expected_amount_cents" not in attempt_columns:
            db.session.execute(text('ALTER TABLE payment_attempt ADD COLUMN expected_amount_cents INTEGER'))
        if "merchant_request_id" not in attempt_columns:
            db.session.execute(text('ALTER TABLE payment_attempt ADD COLUMN merchant_request_id VARCHAR(120) DEFAULT ""'))
        if "checkout_request_id" not in attempt_columns:
            db.session.execute(text('ALTER TABLE payment_attempt ADD COLUMN checkout_request_id VARCHAR(120) DEFAULT ""'))
        if "customer_phone" not in attempt_columns:
            db.session.execute(text('ALTER TABLE payment_attempt ADD COLUMN customer_phone VARCHAR(40) DEFAULT ""'))
        if "result_code" not in attempt_columns:
            db.session.execute(text('ALTER TABLE payment_attempt ADD COLUMN result_code VARCHAR(30) DEFAULT ""'))
        if "result_description" not in attempt_columns:
            db.session.execute(text('ALTER TABLE payment_attempt ADD COLUMN result_description VARCHAR(255) DEFAULT ""'))
        if "raw_payload" not in attempt_columns:
            db.session.execute(text('ALTER TABLE payment_attempt ADD COLUMN raw_payload TEXT DEFAULT ""'))
        if "payment_method" not in attempt_columns:
            db.session.execute(text('ALTER TABLE payment_attempt ADD COLUMN payment_method VARCHAR(40) DEFAULT "Manual M-Pesa"'))
        if "initiated_at" not in attempt_columns:
            db.session.execute(text('ALTER TABLE payment_attempt ADD COLUMN initiated_at DATETIME'))
        if "confirmed_at" not in attempt_columns:
            db.session.execute(text('ALTER TABLE payment_attempt ADD COLUMN confirmed_at DATETIME'))
        if "last_reconciled_at" not in attempt_columns:
            db.session.execute(text('ALTER TABLE payment_attempt ADD COLUMN last_reconciled_at DATETIME'))
        if "investigation_note" not in attempt_columns:
            db.session.execute(text('ALTER TABLE payment_attempt ADD COLUMN investigation_note TEXT DEFAULT ""'))

    if "payment_transaction" in table_names:
        transaction_columns = {column["name"] for column in inspector.get_columns("payment_transaction")}
        if "order_id" not in transaction_columns:
            db.session.execute(text('ALTER TABLE payment_transaction ADD COLUMN order_id INTEGER'))
        if "payment_attempt_id" not in transaction_columns:
            db.session.execute(text('ALTER TABLE payment_transaction ADD COLUMN payment_attempt_id INTEGER'))
        if "provider" not in transaction_columns:
            db.session.execute(text('ALTER TABLE payment_transaction ADD COLUMN provider VARCHAR(40) DEFAULT "M-Pesa" NOT NULL'))
        if "mpesa_receipt" not in transaction_columns:
            db.session.execute(text('ALTER TABLE payment_transaction ADD COLUMN mpesa_receipt VARCHAR(120)'))
        if "amount_cents" not in transaction_columns:
            db.session.execute(text('ALTER TABLE payment_transaction ADD COLUMN amount_cents INTEGER DEFAULT 0 NOT NULL'))
        if "phone" not in transaction_columns:
            db.session.execute(text('ALTER TABLE payment_transaction ADD COLUMN phone VARCHAR(40) DEFAULT ""'))
        if "transaction_time" not in transaction_columns:
            db.session.execute(text('ALTER TABLE payment_transaction ADD COLUMN transaction_time DATETIME'))
        if "status" not in transaction_columns:
            db.session.execute(text('ALTER TABLE payment_transaction ADD COLUMN status VARCHAR(30) DEFAULT "verified" NOT NULL'))
        if "discrepancy" not in transaction_columns:
            db.session.execute(text('ALTER TABLE payment_transaction ADD COLUMN discrepancy VARCHAR(255) DEFAULT ""'))
        if "raw_payload" not in transaction_columns:
            db.session.execute(text('ALTER TABLE payment_transaction ADD COLUMN raw_payload TEXT DEFAULT ""'))

    if "refund_request" in table_names:
        refund_columns = {column["name"] for column in inspector.get_columns("refund_request")}
        if "payment_transaction_id" not in refund_columns:
            db.session.execute(text('ALTER TABLE refund_request ADD COLUMN payment_transaction_id INTEGER'))
        if "status" not in refund_columns:
            db.session.execute(text('ALTER TABLE refund_request ADD COLUMN status VARCHAR(30) DEFAULT "requested" NOT NULL'))
        if "reference" not in refund_columns:
            db.session.execute(text('ALTER TABLE refund_request ADD COLUMN reference VARCHAR(120) DEFAULT ""'))
        if "completed_at" not in refund_columns:
            db.session.execute(text('ALTER TABLE refund_request ADD COLUMN completed_at DATETIME'))
        if "admin_id" not in refund_columns:
            db.session.execute(text('ALTER TABLE refund_request ADD COLUMN admin_id INTEGER'))
        if "note" not in refund_columns:
            db.session.execute(text('ALTER TABLE refund_request ADD COLUMN note TEXT DEFAULT ""'))

    if "customer_account" in table_names:
        account_columns = {column["name"] for column in inspector.get_columns("customer_account")}
        if "two_factor_enabled" not in account_columns:
            db.session.execute(text('ALTER TABLE customer_account ADD COLUMN two_factor_enabled BOOLEAN DEFAULT 0 NOT NULL'))

    if "customer_profile" in table_names:
        profile_columns = {column["name"] for column in inspector.get_columns("customer_profile")}
        if "account_id" not in profile_columns:
            db.session.execute(text("ALTER TABLE customer_profile ADD COLUMN account_id INTEGER REFERENCES customer_account(id)"))
        db.session.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_customer_profile_account_id ON customer_profile (account_id)"))

    if "review" in table_names:
        review_columns = {column["name"] for column in inspector.get_columns("review")}
        if "title" not in review_columns:
            db.session.execute(text('ALTER TABLE review ADD COLUMN title VARCHAR(120) DEFAULT "" NOT NULL'))
        if "customer_account_id" not in review_columns:
            db.session.execute(text('ALTER TABLE review ADD COLUMN customer_account_id INTEGER'))
        db.session.execute(text('CREATE INDEX IF NOT EXISTS ix_review_customer_account_id ON review (customer_account_id)'))

    if "expense" in table_names:
        expense_columns = {column["name"] for column in inspector.get_columns("expense")}
        if "reference" not in expense_columns:
            db.session.execute(text('ALTER TABLE expense ADD COLUMN reference VARCHAR(120) DEFAULT ""'))
        if "admin_id" not in expense_columns:
            db.session.execute(text('ALTER TABLE expense ADD COLUMN admin_id INTEGER'))
        if "voided" not in expense_columns:
            db.session.execute(text('ALTER TABLE expense ADD COLUMN voided BOOLEAN DEFAULT 0 NOT NULL'))
        if "correction_note" not in expense_columns:
            db.session.execute(text('ALTER TABLE expense ADD COLUMN correction_note TEXT DEFAULT ""'))
    if "shop_settings" in table_names:
        settings_columns = {column["name"] for column in inspector.get_columns("shop_settings")}
        if "payment_number" not in settings_columns:
            db.session.execute(text('ALTER TABLE shop_settings ADD COLUMN payment_number VARCHAR(32) DEFAULT "0141809661"'))
        if "contact_email" not in settings_columns:
            db.session.execute(text('ALTER TABLE shop_settings ADD COLUMN contact_email VARCHAR(120) DEFAULT ""'))
        if "public_location" not in settings_columns:
            db.session.execute(text('ALTER TABLE shop_settings ADD COLUMN public_location VARCHAR(255) DEFAULT "Othaya, Kenya"'))
        if "collection_instructions" not in settings_columns:
            db.session.execute(text('ALTER TABLE shop_settings ADD COLUMN collection_instructions TEXT DEFAULT "Collection point in Othaya, Kenya. Confirm the exact meeting spot with the seller before travelling."'))
        if "delivery_area" not in settings_columns:
            db.session.execute(text('ALTER TABLE shop_settings ADD COLUMN delivery_area TEXT DEFAULT "Nearby delivery can be discussed on WhatsApp or by calling 0791305329 before payment."'))
        if "delivery_fee_cents" not in settings_columns:
            db.session.execute(text('ALTER TABLE shop_settings ADD COLUMN delivery_fee_cents INTEGER'))
        if "payment_instructions" not in settings_columns:
            db.session.execute(text('ALTER TABLE shop_settings ADD COLUMN payment_instructions TEXT DEFAULT "M-Pesa payment number: 0141809661. Please confirm item availability first, then enter the M-Pesa reference code at checkout so it appears in the WhatsApp message."'))
        if "currency" not in settings_columns:
            db.session.execute(text('ALTER TABLE shop_settings ADD COLUMN currency VARCHAR(10) DEFAULT "KSh" NOT NULL'))
        if "default_low_stock_threshold" not in settings_columns:
            db.session.execute(text('ALTER TABLE shop_settings ADD COLUMN default_low_stock_threshold INTEGER DEFAULT 3 NOT NULL'))
        if "loyalty_enabled" not in settings_columns:
            db.session.execute(text('ALTER TABLE shop_settings ADD COLUMN loyalty_enabled BOOLEAN DEFAULT false NOT NULL'))
        if "loyalty_points_per_100" not in settings_columns:
            db.session.execute(text('ALTER TABLE shop_settings ADD COLUMN loyalty_points_per_100 INTEGER DEFAULT 1 NOT NULL'))
        if "loyalty_min_redeem_points" not in settings_columns:
            db.session.execute(text('ALTER TABLE shop_settings ADD COLUMN loyalty_min_redeem_points INTEGER DEFAULT 100 NOT NULL'))
        if "loyalty_point_value_cents" not in settings_columns:
            db.session.execute(text('ALTER TABLE shop_settings ADD COLUMN loyalty_point_value_cents INTEGER DEFAULT 100 NOT NULL'))
        if "referral_enabled" not in settings_columns:
            db.session.execute(text('ALTER TABLE shop_settings ADD COLUMN referral_enabled BOOLEAN DEFAULT false NOT NULL'))
        if "referral_reward_points" not in settings_columns:
            db.session.execute(text('ALTER TABLE shop_settings ADD COLUMN referral_reward_points INTEGER DEFAULT 50 NOT NULL'))
        if "referral_min_order_cents" not in settings_columns:
            db.session.execute(text('ALTER TABLE shop_settings ADD COLUMN referral_min_order_cents INTEGER DEFAULT 0 NOT NULL'))

    db.session.commit()


def ensure_product_variant_discount_schema(engine=None):
    """Add the nullable variant previous-price column to an existing store database."""
    from sqlalchemy import inspect, text

    engine = engine or db.engine
    dialect = engine.dialect.name
    if dialect not in {"sqlite", "postgresql"}:
        raise RuntimeError(f"Variant discount schema setup does not support {dialect}.")

    with engine.begin() as connection:
        inspector = inspect(connection)
        if not inspector.has_table("product_variant"):
            return False
        columns = {column["name"] for column in inspector.get_columns("product_variant")}
        if "previous_price_cents" in columns:
            return False
        if dialect == "postgresql":
            connection.execute(text(
                "ALTER TABLE product_variant ADD COLUMN IF NOT EXISTS previous_price_cents INTEGER"
            ))
        else:
            connection.execute(text(
                "ALTER TABLE product_variant ADD COLUMN previous_price_cents INTEGER"
            ))
        return True




