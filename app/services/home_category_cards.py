from sqlalchemy import func, inspect, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload

from flask import current_app, url_for

from app.extensions import db
from app.models import (
    Category,
    HomeCategoryCard,
    HomeCategoryCustomCard,
    Product,
    ProductImage,
)
from app.services.product_images import (
    product_display_image,
    product_image_alt,
    product_image_url,
    valid_product_image,
)


HOME_CATEGORY_CARD_SCHEMA_LOCK = 724930127
HOME_CATEGORY_CARD_BASE_TABLES = {"category", "product", "product_image"}
HOME_CATEGORY_CARD_IMAGE_OFFSET_X_MAX = 50
HOME_CATEGORY_CARD_IMAGE_OFFSET_Y_MAX = 50
HOME_CATEGORY_CARD_IMAGE_SCALE_MIN = 40
HOME_CATEGORY_CARD_IMAGE_SCALE_MAX = 150
HOME_CATEGORY_CARD_IMAGE_SCALE_DEFAULT = 78
HOME_CATEGORY_CARD_ADDITIVE_COLUMNS = {
    "display_name": "VARCHAR(100) NOT NULL DEFAULT ''",
    "image_offset_x": "INTEGER NOT NULL DEFAULT 0",
    "image_offset_y": "INTEGER NOT NULL DEFAULT 0",
    "image_scale": "INTEGER NOT NULL DEFAULT 78",
    "sort_order": "INTEGER",
}
HOME_CATEGORY_CUSTOM_CARD_ADDITIVE_COLUMNS = {
    "image_scale": "INTEGER NOT NULL DEFAULT 78",
}


class HomeCategoryCardSchemaError(RuntimeError):
    """Raised when homepage category-card storage is unavailable or incomplete."""


def _bounded_offset(value, maximum):
    try:
        return max(-maximum, min(maximum, int(value or 0)))
    except (TypeError, ValueError):
        return 0


def _bounded_image_scale(value):
    try:
        return max(
            HOME_CATEGORY_CARD_IMAGE_SCALE_MIN,
            min(HOME_CATEGORY_CARD_IMAGE_SCALE_MAX, int(value)),
        )
    except (TypeError, ValueError):
        return HOME_CATEGORY_CARD_IMAGE_SCALE_DEFAULT


def _create_home_category_card_table(connection):
    existing_tables = set(inspect(connection).get_table_names())
    missing_base_tables = HOME_CATEGORY_CARD_BASE_TABLES - existing_tables
    if missing_base_tables:
        raise HomeCategoryCardSchemaError(
            "Required catalogue tables are missing: "
            + ", ".join(sorted(missing_base_tables))
        )

    HomeCategoryCard.__table__.create(bind=connection, checkfirst=True)
    HomeCategoryCustomCard.__table__.create(bind=connection, checkfirst=True)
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
    custom_columns = {
        column["name"]
        for column in inspect(connection).get_columns(
            HomeCategoryCustomCard.__tablename__
        )
    }
    for column_name, column_definition in HOME_CATEGORY_CUSTOM_CARD_ADDITIVE_COLUMNS.items():
        if column_name not in custom_columns:
            connection.exec_driver_sql(
                f'ALTER TABLE "{HomeCategoryCustomCard.__tablename__}" '
                f'ADD COLUMN "{column_name}" {column_definition}'
            )
    custom_columns = {
        column["name"]
        for column in inspect(connection).get_columns(
            HomeCategoryCustomCard.__tablename__
        )
    }
    missing_custom_columns = {
        column.name for column in HomeCategoryCustomCard.__table__.columns
    } - custom_columns
    if missing_custom_columns:
        raise HomeCategoryCardSchemaError(
            "Incomplete custom homepage card table; missing columns: "
            + ", ".join(sorted(missing_custom_columns))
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
        if not inspector.has_table(HomeCategoryCard.__tablename__) or not inspector.has_table(
            HomeCategoryCustomCard.__tablename__
        ):
            return False
        category_card_columns = {
            column["name"]
            for column in inspector.get_columns(HomeCategoryCard.__tablename__)
        }
        custom_card_columns = {
            column["name"]
            for column in inspector.get_columns(HomeCategoryCustomCard.__tablename__)
        }
        return (
            not (
                {column.name for column in HomeCategoryCard.__table__.columns}
                - category_card_columns
            )
            and not (
                {column.name for column in HomeCategoryCustomCard.__table__.columns}
                - custom_card_columns
            )
        )
    except SQLAlchemyError as exc:
        db.session.rollback()
        current_app.logger.error(
            "Homepage category-card schema check failed (%s).",
            type(exc).__name__,
        )
        return False


def get_home_category_cards(categories=None):
    """Build category-linked and independent homepage cards."""
    if categories is None:
        categories = (
            Category.query.join(Product)
            .filter(Product.active.is_(True))
            .distinct()
            .order_by(Category.name.asc())
            .all()
        )
    category_ids = [category.id for category in categories]
    cards_by_category = {}
    custom_cards = []
    if home_category_card_schema_ready():
        if category_ids:
            cards_by_category = {
                card.category_id: card
                for card in HomeCategoryCard.query.filter(
                    HomeCategoryCard.category_id.in_(category_ids)
                ).all()
            }
        custom_cards = HomeCategoryCustomCard.query.order_by(
            HomeCategoryCustomCard.id.asc()
        ).all()

    fallback_products = []
    if category_ids:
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
            .join(
                latest_products_with_images,
                Product.id == latest_products_with_images.c.product_id,
            )
            .all()
        )
    fallback_by_category = {
        product.category_id: product for product in fallback_products
    }

    categories_by_id = {category.id: category for category in categories}
    all_customizations = [
        *cards_by_category.values(),
        *custom_cards,
    ]
    target_product_ids = {
        card.destination_product_id
        for card in all_customizations
        if card.destination_type == "product" and card.destination_product_id
    }
    target_products = {}
    if target_product_ids:
        target_products = {
            product.id: product
            for product in Product.query.options(selectinload(Product.images)).filter(
                Product.id.in_(target_product_ids), Product.active.is_(True)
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

        destination_category = (
            categories_by_id.get(customization.destination_category_id, category)
            if customization and customization.destination_category_id
            else category
        )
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
                "card_key": f"category:{category.id}",
                "card_type": "category",
                "category": category,
                "display_name": display_name,
                "customization": customization,
                "image_offset_x": _bounded_offset(
                    customization.image_offset_x
                    if customization
                    else 0,
                    HOME_CATEGORY_CARD_IMAGE_OFFSET_X_MAX,
                ),
                "image_offset_y": _bounded_offset(
                    customization.image_offset_y
                    if customization
                    else 0,
                    HOME_CATEGORY_CARD_IMAGE_OFFSET_Y_MAX,
                ),
                "image_scale": _bounded_image_scale(
                    customization.image_scale
                    if customization
                    else HOME_CATEGORY_CARD_IMAGE_SCALE_DEFAULT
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

    for customization in custom_cards:
        display_name = (customization.display_name or "").strip() or "Featured"
        destination_product = (
            target_products.get(customization.destination_product_id)
            if customization.destination_type == "product"
            else None
        )
        destination_category = categories_by_id.get(
            customization.destination_category_id
        )
        custom_image = (
            customization
            if valid_product_image(customization)
            else None
        )
        fallback_product = destination_product or (
            fallback_by_category.get(destination_category.id)
            if destination_category
            else None
        )
        image = custom_image or (
            product_display_image(fallback_product) if fallback_product else None
        )

        if destination_product:
            destination_url = url_for(
                "public.product_detail", slug=destination_product.slug
            )
            destination_value = f"product:{destination_product.id}"
            link_aria_label = f"View {destination_product.name} from {display_name}"
            destination_label = f"Product: {destination_product.name}"
        elif destination_category:
            destination_url = url_for(
                "public.shop", category=destination_category.slug
            )
            destination_value = f"category:{destination_category.id}"
            link_aria_label = f"Shop {display_name}"
            destination_label = f"Category: {destination_category.name}"
        else:
            destination_url = url_for("public.shop")
            destination_value = ""
            link_aria_label = f"Shop {display_name}"
            destination_label = "All products"

        result.append(
            {
                "card_key": f"custom:{customization.id}",
                "card_type": "custom",
                "category": None,
                "display_name": display_name,
                "customization": customization,
                "image_offset_x": _bounded_offset(
                    customization.image_offset_x,
                    HOME_CATEGORY_CARD_IMAGE_OFFSET_X_MAX,
                ),
                "image_offset_y": _bounded_offset(
                    customization.image_offset_y,
                    HOME_CATEGORY_CARD_IMAGE_OFFSET_Y_MAX,
                ),
                "image_scale": _bounded_image_scale(customization.image_scale),
                "sort_order": customization.sort_order,
                "image_url": product_image_url(image),
                "image_alt": (
                    display_name
                    if image is custom_image
                    else product_image_alt(image, display_name)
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
            0 if card["card_type"] == "category" else 1,
            (
                card["category"].name
                if card["category"]
                else card["display_name"]
            ).casefold(),
            card["category"].id if card["category"] else card["customization"].id,
        )
    )
    return result
