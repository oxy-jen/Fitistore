from __future__ import annotations

from flask import current_app, has_request_context, request
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.models import StorefrontBanner, StorefrontBannerSettings
from app.services.product_images import product_image_url


STOREFRONT_BANNER_PAGES = {
    "home": "Homepage",
    "shop": "Shop",
    "product": "Product details",
    "cart": "Shopping cart",
    "checkout": "Checkout",
    "upcoming": "Upcoming products",
    "about": "About",
    "contact": "Contact",
    "reviews": "Reviews",
    "track": "Order tracking",
    "referrals": "Rewards",
    "policies": "Policies",
}
STOREFRONT_BANNER_DEFAULT_INTERVAL_MS = 7500
STOREFRONT_BANNER_SCHEMA_LOCK = 724931002
STOREFRONT_BANNER_TABLES = (
    StorefrontBanner.__table__,
    StorefrontBannerSettings.__table__,
)
STOREFRONT_BANNER_BASE_TABLES = {"admin_user"}

_LEGACY_HOME_BANNERS = (
    {
        "name": "Black Friday",
        "eyebrow": "Black Friday",
        "heading": "Get ready for",
        "heading_accent": "Black Friday.",
        "description": "Your wish list starts here—explore standout finds and seasonal offers.",
        "image_path": "/static/images/home-banner/home3banner.webp",
        "image_alt": "Black Friday FityStores fashion and footwear offer",
        "theme": "dark",
        "button_label": "Explore the shop",
        "button_url": "/shop",
    },
    {
        "name": "Shop smart, dress better",
        "eyebrow": "Fashion · Comfort · Style",
        "heading": "Shop Smart.",
        "heading_accent": "Dress Better.",
        "description": "Trendy outfits, quality shoes and everyday essentials—all in one place.",
        "image_path": "/static/images/home-banner/home1banner.webp",
        "image_alt": "FityStores shoppers showing apparel, footwear and accessories",
        "theme": "light",
        "button_label": "Shop now",
        "button_url": "/shop",
        "secondary_button_label": "Track order",
        "secondary_button_url": "/track",
    },
    {
        "name": "Everyday favourites",
        "eyebrow": "Fity finds",
        "heading": "Find your new",
        "heading_accent": "everyday favourite.",
        "description": "Fresh fits and footwear for every plan on your calendar.",
        "image_path": "/static/images/home-banner/home2banner.webp",
        "image_alt": "FityStores fashion and footwear collection",
        "theme": "dark",
        "button_label": "Explore styles",
        "button_url": "/shop",
    },
    {
        "name": "Everyday style",
        "eyebrow": "FityStores · Fits Poa",
        "heading": "Style that fits",
        "heading_accent": "your everyday.",
        "description": "From comfortable fits to finishing touches, find pieces for every day.",
        "image_path": "/static/images/shop-hero/home-banner.png",
        "image_alt": "Fity apparel, shoes, socks, cap and gift box",
        "theme": "dark",
        "button_label": "Shop essentials",
        "button_url": "/shop",
    },
)
_LEGACY_PAGE_BANNERS = {
    "shop": {
        "name": "Shop everyday essentials",
        "eyebrow": "FityStores · Everyday essentials",
        "heading": "Good finds. Fair prices.",
        "heading_accent": "Fits poa.",
        "description": "Shop everyday essentials with clear prices and quick WhatsApp support.",
        "image_path": "/static/images/shop-hero/shop1.jpg",
        "image_alt": "FityStores everyday fashion and accessories",
        "theme": "dark",
        "button_label": "Shop now",
        "button_url": "/shop",
    },
    "upcoming": {
        "name": "Upcoming products",
        "eyebrow": "Product sneak peek",
        "heading": "Something Good Is Coming",
        "heading_accent": "",
        "description": "Preview products that are not in the catalogue yet. New arrivals appear here after the FityStores team adds them.",
        "image_path": "/static/images/shop-hero/comingup.jpg",
        "image_alt": "Preview of upcoming FityStores products",
        "theme": "dark",
        "button_label": "Explore upcoming",
        "button_url": "#upcoming-products",
        "secondary_button_label": "Request a product",
        "secondary_button_url": "#upcoming-request",
    },
}

_ENDPOINT_PAGE = {
    "public.home": "home",
    "public.shop": "shop",
    "public.product_detail": "product",
    "public.cart": "cart",
    "public.checkout": "checkout",
    "public.upcoming": "upcoming",
    "public.about": "about",
    "public.contact": "contact",
    "public.reviews": "reviews",
    "public.track_order": "track",
    "public.track_order_link": "track",
    "public.referrals": "referrals",
    "public.delivery_policy": "policies",
    "public.payment_policy": "policies",
    "public.returns_policy": "policies",
    "public.privacy_policy": "policies",
    "public.terms": "policies",
}


class StorefrontBannerSchemaError(RuntimeError):
    """Raised when storefront banner storage cannot be safely initialized."""


def _validate_schema(connection):
    inspector = inspect(connection)
    problems = []
    for table in STOREFRONT_BANNER_TABLES:
        if not inspector.has_table(table.name):
            problems.append(f"{table.name} table")
            continue
        columns = {column["name"] for column in inspector.get_columns(table.name)}
        missing = {column.name for column in table.columns} - columns
        if missing:
            problems.append(
                f"{table.name} columns: " + ", ".join(sorted(missing))
            )
    if problems:
        raise StorefrontBannerSchemaError(
            "Incomplete storefront banner schema: " + "; ".join(problems)
        )


def _seed_initial_content(connection):
    settings_table = StorefrontBannerSettings.__table__
    banner_table = StorefrontBanner.__table__
    existing_pages = set(
        connection.execute(select(settings_table.c.page_identifier)).scalars()
    )
    missing_pages = set(STOREFRONT_BANNER_PAGES) - existing_pages
    if missing_pages:
        connection.execute(
            settings_table.insert(),
            [
                {
                    "page_identifier": page,
                    "interval_ms": STOREFRONT_BANNER_DEFAULT_INTERVAL_MS,
                    "is_managed": page in {"home", "shop", "upcoming"},
                    "full_width": False,
                }
                for page in missing_pages
            ],
        )
    existing_home_banner = connection.execute(
        select(banner_table.c.id)
        .where(banner_table.c.page_identifier == "home")
        .limit(1)
    ).first()
    if not existing_home_banner:
        connection.execute(
            banner_table.insert(),
            [
                {
                    "page_identifier": "home",
                    "display_order": order,
                    "is_published": True,
                    "is_enabled": True,
                    "name": banner["name"],
                    "eyebrow": banner["eyebrow"],
                    "heading": banner["heading"],
                    "heading_accent": banner["heading_accent"],
                    "description": banner["description"],
                    "image_path": banner["image_path"],
                    "image_alt": banner["image_alt"],
                    "filename": "",
                    "storage_backend": "local",
                    "cloudinary_public_id": None,
                    "theme": banner["theme"],
                    "button_label": banner["button_label"],
                    "button_url": banner["button_url"],
                    "secondary_button_label": banner.get("secondary_button_label", ""),
                    "secondary_button_url": banner.get("secondary_button_url", ""),
                }
                for order, banner in enumerate(_LEGACY_HOME_BANNERS)
            ],
        )
    for page, banner in _LEGACY_PAGE_BANNERS.items():
        existing_banner = connection.execute(
            select(banner_table.c.id)
            .where(banner_table.c.page_identifier == page)
            .limit(1)
        ).first()
        if existing_banner:
            continue
        connection.execute(
            banner_table.insert().values(
                page_identifier=page,
                display_order=0,
                is_published=True,
                is_enabled=True,
                **banner,
            )
        )


def _create_banner_schema(connection):
    existing_tables = set(inspect(connection).get_table_names())
    missing_base = STOREFRONT_BANNER_BASE_TABLES - existing_tables
    if missing_base:
        raise StorefrontBannerSchemaError(
            "Required store tables are missing: " + ", ".join(sorted(missing_base))
        )
    db.metadata.create_all(
        bind=connection,
        tables=list(STOREFRONT_BANNER_TABLES),
        checkfirst=True,
    )
    _add_image_adjustment_columns(connection)
    _add_banner_text_columns(connection)
    _add_banner_settings_columns(connection)
    _seed_initial_content(connection)
    _validate_schema(connection)


def _add_image_adjustment_columns(connection):
    columns = {
        column["name"]
        for column in inspect(connection).get_columns(StorefrontBanner.__tablename__)
    }
    for column_name, default in (
        ("image_zoom_percent", 100),
        ("image_offset_x", 0),
        ("image_offset_y", 0),
        ("banner_height_px", 340),
        ("banner_width_percent", 100),
    ):
        if column_name in columns:
            continue
        connection.exec_driver_sql(
            f"ALTER TABLE {StorefrontBanner.__tablename__} "
            f"ADD COLUMN {column_name} INTEGER NOT NULL DEFAULT {default}"
        )
        columns.add(column_name)


def _add_banner_text_columns(connection):
    columns = {
        column["name"]
        for column in inspect(connection).get_columns(StorefrontBanner.__tablename__)
    }
    for column_name, declaration in (
        ("text_position_x", "INTEGER NOT NULL DEFAULT 28"),
        ("text_position_y", "INTEGER NOT NULL DEFAULT 50"),
        ("button_position_x", "INTEGER NOT NULL DEFAULT 6"),
        ("button_position_y", "INTEGER NOT NULL DEFAULT 60"),
        ("overlay_opacity", "INTEGER NOT NULL DEFAULT 0"),
        ("text_background", "VARCHAR(16) NOT NULL DEFAULT 'transparent'"),
        ("background_color", "VARCHAR(7) NOT NULL DEFAULT '#ffffff'"),
    ):
        if column_name in columns:
            continue
        connection.exec_driver_sql(
            f"ALTER TABLE {StorefrontBanner.__tablename__} "
            f"ADD COLUMN {column_name} {declaration}"
        )
        columns.add(column_name)


def _add_banner_settings_columns(connection):
    columns = {
        column["name"]
        for column in inspect(connection).get_columns(StorefrontBannerSettings.__tablename__)
    }
    if "full_width" not in columns:
        connection.exec_driver_sql(
            f"ALTER TABLE {StorefrontBannerSettings.__tablename__} "
            "ADD COLUMN full_width BOOLEAN NOT NULL DEFAULT FALSE"
        )
    # Older installs seeded every page as full width, so compact that default once.
    if "compact_width_defaults_migrated" not in columns:
        connection.exec_driver_sql(
            f"UPDATE {StorefrontBannerSettings.__tablename__} "
            "SET full_width = FALSE"
        )
        connection.exec_driver_sql(
            f"ALTER TABLE {StorefrontBannerSettings.__tablename__} "
            "ADD COLUMN compact_width_defaults_migrated BOOLEAN NOT NULL DEFAULT TRUE"
        )


def ensure_storefront_banner_schema(engine=None):
    """Create banner tables and seed the existing Home, Shop, and Upcoming heroes."""
    engine = engine or db.engine
    dialect = engine.dialect.name
    if dialect == "postgresql":
        with engine.begin() as connection:
            connection.execute(
                text("SELECT pg_advisory_xact_lock(:lock_id)"),
                {"lock_id": STOREFRONT_BANNER_SCHEMA_LOCK},
            )
            _create_banner_schema(connection)
    elif dialect == "sqlite":
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                _create_banner_schema(connection)
                transaction.commit()
            except Exception:
                transaction.rollback()
                raise
    else:
        raise StorefrontBannerSchemaError(
            f"Unsupported database dialect: {dialect}"
        )
    return True


def storefront_banner_schema_ready():
    startup_state = current_app.extensions.get("storefront_banner_schema_ready")
    if startup_state is not None:
        return bool(startup_state)
    try:
        inspector = inspect(db.engine)
        for model in (StorefrontBanner, StorefrontBannerSettings):
            if not inspector.has_table(model.__tablename__):
                return False
            actual = {
                column["name"]
                for column in inspector.get_columns(model.__tablename__)
            }
            expected = {column.name for column in model.__table__.columns}
            if expected - actual:
                return False
    except SQLAlchemyError as exc:
        db.session.rollback()
        current_app.logger.error(
            "Storefront banner schema check failed (%s).", type(exc).__name__
        )
        return False
    return True


def storefront_banner_page_for_request():
    if not has_request_context():
        return None
    return _ENDPOINT_PAGE.get(request.endpoint)


def storefront_banner_context(page_identifier):
    context = {
        "storefront_banner_page": page_identifier,
        "storefront_banner_schema_ready": storefront_banner_schema_ready(),
        "storefront_banner_initialized": False,
        "storefront_banner_managed": False,
        "storefront_banner_full_width": False,
        "storefront_banners": [],
        "storefront_banner_interval": STOREFRONT_BANNER_DEFAULT_INTERVAL_MS,
    }
    if not page_identifier or not context["storefront_banner_schema_ready"]:
        return context
    try:
        settings = StorefrontBannerSettings.query.filter_by(
            page_identifier=page_identifier
        ).first()
        if not settings:
            return context
        context["storefront_banner_initialized"] = True
        context["storefront_banner_managed"] = settings.is_managed
        context["storefront_banner_full_width"] = settings.full_width
        context["storefront_banner_interval"] = settings.interval_ms
        if settings.is_managed:
            banners = StorefrontBanner.query.filter_by(
                page_identifier=page_identifier,
                is_enabled=True,
                is_published=True,
            ).order_by(StorefrontBanner.display_order, StorefrontBanner.id).all()
            context["storefront_banners"] = [
                {"banner": banner, "image_url": storefront_banner_image_url(banner)}
                for banner in banners
            ]
    except SQLAlchemyError as exc:
        db.session.rollback()
        current_app.logger.error(
            "Storefront banners could not be loaded for %s (%s).",
            page_identifier,
            type(exc).__name__,
        )
    return context


def storefront_banner_image_url(banner):
    image_path = (banner.image_path or "").strip()
    if image_path.startswith("/static/") and not image_path.startswith("//"):
        return image_path
    return product_image_url(banner)
