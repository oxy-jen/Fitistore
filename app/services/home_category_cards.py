from sqlalchemy import func, inspect, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload

from flask import current_app, url_for

from app.extensions import db
from app.models import Category, HomeCategoryCard, Product, ProductImage
from app.services.product_images import (
    product_display_image,
    product_image_alt,
    product_image_url,
    valid_product_image,
)


HOME_CATEGORY_CARD_SCHEMA_LOCK = 724930127
HOME_CATEGORY_CARD_BASE_TABLES = {"category", "product", "product_image"}
HOME_CATEGORY_CARD_ADDITIVE_COLUMNS = {
    "display_name": "VARCHAR(100) NOT NULL DEFAULT ''",
    "image_offset_x": "INTEGER NOT NULL DEFAULT 0",
    "image_offset_y": "INTEGER NOT NULL DEFAULT 0",
    "sort_order": "INTEGER",
}


class HomeCategoryCardSchemaError(RuntimeError):
    """Raised when homepage category-card storage is unavailable or incomplete."""


def _bounded_offset(value, maximum):
    try:
        return max(-maximum, min(maximum, int(value or 0)))
    except (TypeError, ValueError):
        return 0


def _create_home_category_card_table(connection):
    existing_tables = set(inspect(connection).get_table_names())
    missing_base_tables = HOME_CATEGORY_CARD_BASE_TABLES - existing_tables
    if missing_base_tables:
        raise HomeCategoryCardSchemaError(
            "Required catalogue tables are missing: "
            + ", ".join(sorted(missing_base_tables))
        )

    HomeCategoryCard.__table__.create(bind=connection, checkfirst=True)
    available_columns = {
        column["name"]
        for column in inspect(connection).get_columns(HomeCategoryCard.__tablename__)
    }
    for column_name, column_definition in HOME_CATEGORY_CARD_ADDITIVE_COLUMNS.items():
        if column_name not in available_columns:
            connection.exec_driver_sql(
                f'ALTER TABLE "{HomeCategoryCard.__tablename__}" '
                f'ADD COLUMN "{column_name}" {column_definition}'
            )
    available_columns = {
        column["name"]
        for column in inspect(connection).get_columns(HomeCategoryCard.__tablename__)
    }
    missing_columns = {
        column.name for column in HomeCategoryCard.__table__.columns
    } - available_columns
    if missing_columns:
        raise HomeCategoryCardSchemaError(
            "Incomplete homepage category-card table; missing columns: "
            + ", ".join(sorted(missing_columns))
        )


def ensure_home_category_card_schema(engine=None):
    """Create the additive homepage card table without changing catalogue rows."""
    engine = engine or db.engine
    if engine.dialect.name == "postgresql":
        with engine.begin() as connection:
            connection.execute(
                text("SELECT pg_advisory_xact_lock(:lock_id)"),
                {"lock_id": HOME_CATEGORY_CARD_SCHEMA_LOCK},
            )
            _create_home_category_card_table(connection)
    elif engine.dialect.name == "sqlite":
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                _create_home_category_card_table(connection)
                transaction.commit()
            except Exception:
                transaction.rollback()
                raise
    else:
        raise HomeCategoryCardSchemaError(
            f"Unsupported database dialect: {engine.dialect.name}"
        )
    return True


def home_category_card_schema_ready():
    """Check that the optional homepage card table can be queried safely."""
    startup_state = current_app.extensions.get("home_category_card_schema_ready")
    if startup_state is not None:
        return bool(startup_state)
    try:
        inspector = inspect(db.engine)
        if not inspector.has_table(HomeCategoryCard.__tablename__):
            return False
        columns = {
            column["name"]
            for column in inspector.get_columns(HomeCategoryCard.__tablename__)
        }
        return not (
            {column.name for column in HomeCategoryCard.__table__.columns} - columns
        )
    except SQLAlchemyError as exc:
        db.session.rollback()
        current_app.logger.error(
            "Homepage category-card schema check failed (%s).",
            type(exc).__name__,
        )
        return False


def get_home_category_cards(categories=None):
    """Build category tiles using saved overrides and current product images."""
    if categories is None:
        categories = (
            Category.query.join(Product)
            .filter(Product.active.is_(True))
            .distinct()
            .order_by(Category.name.asc())
            .all()
        )
    if not categories:
        return []

    category_ids = [category.id for category in categories]
    cards_by_category = {}
    if home_category_card_schema_ready():
        cards_by_category = {
            card.category_id: card
            for card in HomeCategoryCard.query.filter(
                HomeCategoryCard.category_id.in_(category_ids)
            ).all()
        }

    latest_products_with_images = (
        db.session.query(
            Product.category_id.label("category_id"),
            func.max(Product.id).label("product_id"),
        )
        .join(ProductImage, ProductImage.product_id == Product.id)
        .filter(
            Product.active.is_(True),
            Product.category_id.in_(category_ids),
        )
        .group_by(Product.category_id)
        .subquery()
    )
    fallback_products = (
        Product.query.options(selectinload(Product.images))
        .join(latest_products_with_images, Product.id == latest_products_with_images.c.product_id)
        .all()
    )
    fallback_by_category = {
        product.category_id: product for product in fallback_products
    }

    categories_by_id = {category.id: category for category in categories}
    target_product_ids = {
        card.destination_product_id
        for card in cards_by_category.values()
        if card.destination_type == "product" and card.destination_product_id
    }
    target_products = {}
    if target_product_ids:
        target_products = {
            product.id: product
            for product in Product.query.filter(
                Product.id.in_(target_product_ids),
                Product.active.is_(True),
            ).all()
        }

    result = []
    for category in categories:
        customization = cards_by_category.get(category.id)
        display_name = (
            (customization.display_name or "").strip() if customization else ""
        ) or category.name
        custom_image = (
            customization
            if customization and valid_product_image(customization)
            else None
        )
        fallback_product = fallback_by_category.get(category.id)
        image = custom_image or (
            product_display_image(fallback_product) if fallback_product else None
        )

        destination_category = category
        destination_product = None
        if customization and customization.destination_type == "product":
            destination_product = target_products.get(
                customization.destination_product_id
            )
        elif customization and customization.destination_type == "category":
            destination_category = categories_by_id.get(
                customization.destination_category_id, category
            )

        if destination_product:
            destination_url = url_for(
                "public.product_detail", slug=destination_product.slug
            )
            destination_value = f"product:{destination_product.id}"
            link_aria_label = (
                f"View {destination_product.name} from {display_name}"
            )
            destination_label = f"Product: {destination_product.name}"
        else:
            destination_url = url_for(
                "public.shop", category=destination_category.slug
            )
            destination_value = f"category:{destination_category.id}"
            link_aria_label = f"Shop {display_name}"
            destination_label = f"Category: {destination_category.name}"

        result.append(
            {
                "category": category,
                "display_name": display_name,
                "customization": customization,
                "image_offset_x": _bounded_offset(
                    customization.image_offset_x if customization else 0, 40
                ),
                "image_offset_y": _bounded_offset(
                    customization.image_offset_y if customization else 0, 18
                ),
                "sort_order": (
                    customization.sort_order if customization else None
                ),
                "image_url": product_image_url(image),
                "image_alt": (
                    category.name
                    if image is custom_image
                    else product_image_alt(image, category.name)
                ),
                "has_custom_image": custom_image is not None,
                "fallback_product": fallback_product,
                "destination_url": destination_url,
                "destination_value": destination_value,
                "destination_label": destination_label,
                "link_aria_label": link_aria_label,
            }
        )
    result.sort(
        key=lambda card: (
            card["sort_order"] is None,
            card["sort_order"] if card["sort_order"] is not None else 0,
            card["category"].name.casefold(),
            card["category"].id,
        )
    )
    return result
