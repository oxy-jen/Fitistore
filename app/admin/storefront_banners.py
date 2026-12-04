from __future__ import annotations

import re
from urllib.parse import urlsplit
from uuid import uuid4

from flask import current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.models import StorefrontBanner, StorefrontBannerSettings
from app.services.product_images import ImageStorageError, legacy_local_image_path
from app.services.storefront_banners import (
    STOREFRONT_BANNER_DEFAULT_INTERVAL_MS,
    STOREFRONT_BANNER_PAGES,
    storefront_banner_image_url,
    storefront_banner_schema_ready,
)


def _safe_destination(value):
    value = (value or "").strip()
    if not value:
        return ""
    if (
        len(value) > 1000
        or any(ord(character) < 32 or character.isspace() for character in value)
        or "\\" in value
    ):
        raise ValueError("Banner button destinations must be valid links.")
    if value.startswith("/") and not value.startswith("//"):
        return value
    if re.fullmatch(r"#[A-Za-z0-9_-]+", value):
        return value
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise ValueError("Use a local path or a valid HTTP or HTTPS button link.") from None
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.netloc
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or (port is not None and not 1 <= port <= 65535)
    ):
        raise ValueError("Use a local path or a valid HTTP or HTTPS button link.")
    return value


def _form_values(*, default_name=""):
    page_identifier = (request.form.get("page_identifier") or "").strip()
    if page_identifier not in STOREFRONT_BANNER_PAGES:
        return None, "Choose a page for this banner."

    fields = {
        "name": ("Banner name", 120, False),
        "eyebrow": ("Eyebrow", 100, False),
        "heading": ("Heading", 180, False),
        "heading_accent": ("Heading accent", 120, False),
        "description": ("Description", 500, False),
        "image_alt": ("Image description", 255, False),
        "button_label": ("Button label", 60, False),
        "secondary_button_label": ("Second button label", 60, False),
    }
    values = {"page_identifier": page_identifier}
    for field, (label, maximum, required) in fields.items():
        value = (request.form.get(field) or "").strip()
        if required and not value:
            return None, f"Enter a {label.lower()}."
        if len(value) > maximum:
            return None, f"{label} must be {maximum} characters or fewer."
        values[field] = value
    if not values["name"]:
        image_file = request.files.get("image")
        filename = image_file.filename if image_file else ""
        filename = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
        stem = filename.rsplit(".", 1)[0] if "." in filename else filename
        generated_name = " ".join(
            stem.replace("_", " ").replace("-", " ").split()
        )
        values["name"] = (default_name or generated_name or "Image banner")[:120]
    theme = (request.form.get("theme") or "dark").strip().lower()
    if theme not in {"dark", "light"}:
        return None, "Choose a valid text theme."
    values["theme"] = theme
    text_background = (
        request.form.get("text_background") or "transparent"
    ).strip().lower()
    if text_background not in {"transparent", "white"}:
        return None, "Choose a valid text background."
    values["text_background"] = text_background
    background_color = (request.form.get("background_color") or "#ffffff").strip().lower()
    if not re.fullmatch(r"#[0-9a-f]{6}", background_color):
        return None, "Choose a valid banner background color."
    values["background_color"] = background_color

    for field, minimum, maximum, default, label in (
        ("image_zoom_percent", 50, 100, 100, "Image scale"),
        ("image_offset_x", -50, 50, 0, "Horizontal image position"),
        ("image_offset_y", -50, 50, 0, "Vertical image position"),
        ("banner_height_px", 240, 720, 340, "Banner height"),
        ("banner_width_percent", 60, 100, 100, "Banner width"),
        ("text_position_x", 0, 100, 28, "Text horizontal position"),
        ("text_position_y", 0, 100, 50, "Text vertical position"),
        ("button_position_x", 0, 100, 6, "Button horizontal position"),
        ("button_position_y", 0, 100, 60, "Button vertical position"),
        ("overlay_opacity", 0, 80, 0, "Image darkening"),
    ):
        raw_value = (request.form.get(field) or str(default)).strip()
        try:
            value = int(raw_value)
        except ValueError:
            return None, f"{label} must be a whole number."
        if not minimum <= value <= maximum:
            return None, f"{label} must be between {minimum} and {maximum}."
        values[field] = value

    try:
        values["button_url"] = _safe_destination(request.form.get("button_url"))
        values["secondary_button_url"] = _safe_destination(
            request.form.get("secondary_button_url")
        )
    except ValueError as exc:
        return None, str(exc)
    for label_field, url_field in (
        ("button_label", "button_url"),
        ("secondary_button_label", "secondary_button_url"),
    ):
        if bool(values[label_field]) != bool(values[url_field]):
            return None, "Each button needs both a label and a destination."

    if not values["image_alt"]:
        values["image_alt"] = values["name"]
    return values, None


def register_storefront_banner_routes(
    admin_bp,
    *,
    validate_image_bytes,
    store_admin_image_upload,
    cleanup_admin_image_upload,
):
    def manager_url(page_identifier="home"):
        return redirect(
            url_for("admin.storefront_banners", page=page_identifier)
        )

    def migration_required():
        flash(
            "Banner storage is not ready. Run "
            "`flask --app manage:app migrate-storefront-banners`, then reload.",
            "error",
        )
        return manager_url()

    def selected_page():
        page = (request.args.get("page") or "home").strip()
        return page if page in STOREFRONT_BANNER_PAGES else "home"

    def render_banner_form(*, banner=None, form_data=None, status=200):
        preview_page = (
            form_data.get("page_identifier")
            if form_data
            else (banner.page_identifier if banner else selected_page())
        )
        setting = StorefrontBannerSettings.query.filter_by(
            page_identifier=preview_page
        ).first()
        return render_template(
            "admin/storefront_banner_form.html",
            title="Edit storefront banner" if banner else "Add storefront banner",
            banner=banner,
            form_data=form_data or {},
            pages=STOREFRONT_BANNER_PAGES,
            page=preview_page,
            image_url=storefront_banner_image_url(banner) if banner else "",
            full_width=setting.full_width if setting else False,
        ), status

    def read_banner_upload():
        image_file = request.files.get("image")
        if not image_file or not image_file.filename:
            return None, None
        maximum_bytes = int(
            current_app.config.get("MAX_CONTENT_LENGTH") or 10 * 1024 * 1024
        )
        data = image_file.read(maximum_bytes + 1)
        extension, error = validate_image_bytes(image_file.filename, data)
        if error:
            return None, error
        filename_extension = (
            image_file.filename.rsplit(".", 1)[-1].lower()
            if "." in image_file.filename
            else ""
        )
        upload_filename = image_file.filename
        if filename_extension != extension:
            stem = (
                image_file.filename.rsplit(".", 1)[0]
                if "." in image_file.filename
                else image_file.filename
            )
            upload_filename = f"{stem}.{extension}"
        try:
            uploaded = store_admin_image_upload(
                data,
                upload_filename,
                "storefront-banners",
                f"banner-{uuid4().hex}.{extension}",
            )
        except (ImageStorageError, OSError, ValueError) as exc:
            current_app.logger.warning(
                "Storefront banner image upload failed (%s).", type(exc).__name__
            )
            return None, "The banner image could not be uploaded. Check it and try again."
        return uploaded, None

    @admin_bp.get("/storefront-banners")
    @login_required
    def storefront_banners():
        if not storefront_banner_schema_ready():
            return render_template(
                "admin/storefront_banners.html",
                title="Storefront banners",
                schema_ready=False,
                pages=STOREFRONT_BANNER_PAGES,
                page="home",
                banners=[],
                interval_seconds=STOREFRONT_BANNER_DEFAULT_INTERVAL_MS // 1000,
                is_managed=False,
            )
        page = selected_page()
        try:
            setting = StorefrontBannerSettings.query.filter_by(
                page_identifier=page
            ).first()
            banners = StorefrontBanner.query.filter_by(
                page_identifier=page
            ).order_by(StorefrontBanner.display_order, StorefrontBanner.id).all()
        except SQLAlchemyError as exc:
            db.session.rollback()
            current_app.logger.error(
                "Storefront banners could not be loaded (%s).", type(exc).__name__
            )
            flash("Banners could not be loaded. Please reload and try again.", "error")
            setting, banners = None, []
        return render_template(
            "admin/storefront_banners.html",
            title="Storefront banners",
            schema_ready=True,
            pages=STOREFRONT_BANNER_PAGES,
            page=page,
            banners=[
                {"banner": banner, "image_url": storefront_banner_image_url(banner)}
                for banner in banners
            ],
            interval_seconds=(
                setting.interval_ms // 1000
                if setting
                else STOREFRONT_BANNER_DEFAULT_INTERVAL_MS // 1000
            ),
            is_managed=setting.is_managed if setting else False,
            full_width=setting.full_width if setting else False,
        )

    @admin_bp.post("/storefront-banners/settings")
    @login_required
    def save_storefront_banner_settings():
        if not storefront_banner_schema_ready():
            return migration_required()
        page_identifier = (request.form.get("page_identifier") or "").strip()
        if page_identifier not in STOREFRONT_BANNER_PAGES:
            flash("Choose a valid page for banner settings.", "error")
            return manager_url()
        raw_interval = (request.form.get("interval_seconds") or "").strip()
        if not re.fullmatch(r"\d{1,3}", raw_interval):
            flash("Autoplay time must be a whole number from 5 to 120 seconds.", "error")
            return manager_url(page_identifier)
        interval = int(raw_interval)
        if not 5 <= interval <= 120:
            flash("Autoplay time must be between 5 and 120 seconds.", "error")
            return manager_url(page_identifier)
        try:
            setting = StorefrontBannerSettings.query.filter_by(
                page_identifier=page_identifier
            ).first()
            if setting is None:
                setting = StorefrontBannerSettings(page_identifier=page_identifier)
                db.session.add(setting)
            setting.interval_ms = interval * 1000
            setting.is_managed = request.form.get("is_managed") == "1"
            setting.full_width = request.form.get("full_width") == "1"
            db.session.commit()
        except SQLAlchemyError as exc:
            db.session.rollback()
            current_app.logger.error(
                "Storefront banner settings could not be saved (%s).",
                type(exc).__name__,
            )
            flash("Banner settings were not saved. Please try again.", "error")
            return manager_url(page_identifier)
        flash("Page banner settings saved.", "success")
        return manager_url(page_identifier)

    @admin_bp.route("/storefront-banners/new", methods=["GET", "POST"])
    @login_required
    def storefront_banner_new():
        if not storefront_banner_schema_ready():
            return migration_required()
        if request.method == "GET":
            return render_banner_form()
        values, error = _form_values()
        if error:
            flash(error, "error")
            return render_banner_form(form_data=request.form, status=400)
        uploaded, error = read_banner_upload()
        if error:
            flash(error, "error")
            return render_banner_form(form_data=request.form, status=400)
        if not uploaded:
            flash("Choose an image for this banner.", "error")
            return render_banner_form(form_data=request.form, status=400)

        try:
            next_order = (
                db.session.query(db.func.max(StorefrontBanner.display_order))
                .filter_by(page_identifier=values["page_identifier"])
                .scalar()
            )
            banner = StorefrontBanner(
                **values,
                image_path="",
                filename=uploaded["filename"],
                storage_backend=uploaded["storage_backend"],
                cloudinary_public_id=uploaded["cloudinary_public_id"],
                display_order=(next_order if next_order is not None else -1) + 1,
                is_published=False,
                is_enabled=True,
                created_by_id=current_user.id,
            )
            db.session.add(banner)
            setting = StorefrontBannerSettings.query.filter_by(
                page_identifier=values["page_identifier"]
            ).first()
            if setting is None:
                setting = StorefrontBannerSettings(
                    page_identifier=values["page_identifier"]
                )
                db.session.add(setting)
            setting.is_managed = True
            db.session.commit()
        except SQLAlchemyError as exc:
            db.session.rollback()
            cleanup_admin_image_upload(
                uploaded["cloudinary_public_id"],
                uploaded["local_path"],
                "failed storefront banner upload",
            )
            current_app.logger.error(
                "Storefront banner could not be created (%s).", type(exc).__name__
            )
            flash("The banner could not be saved. Please try again.", "error")
            return render_banner_form(form_data=request.form, status=503)
        flash("Banner saved as a draft. Publish it when it is ready.", "success")
        return manager_url(values["page_identifier"])

    @admin_bp.route(
        "/storefront-banners/<int:banner_id>/edit", methods=["GET", "POST"]
    )
    @login_required
    def storefront_banner_edit(banner_id):
        if not storefront_banner_schema_ready():
            return migration_required()
        banner = StorefrontBanner.query.get_or_404(banner_id)
        if request.method == "GET":
            return render_banner_form(banner=banner)
        values, error = _form_values(default_name=banner.name)
        if error:
            flash(error, "error")
            return render_banner_form(
                banner=banner, form_data=request.form, status=400
            )
        uploaded, error = read_banner_upload()
        if error:
            flash(error, "error")
            return render_banner_form(
                banner=banner, form_data=request.form, status=400
            )
        old_image = (
            banner.cloudinary_public_id,
            legacy_local_image_path(banner),
        ) if uploaded else (None, None)
        try:
            old_page = banner.page_identifier
            for field, value in values.items():
                setattr(banner, field, value)
            if uploaded:
                banner.image_path = ""
                banner.filename = uploaded["filename"]
                banner.storage_backend = uploaded["storage_backend"]
                banner.cloudinary_public_id = uploaded["cloudinary_public_id"]
            if old_page != banner.page_identifier:
                previous = StorefrontBannerSettings.query.filter_by(
                    page_identifier=old_page
                ).first()
                if previous and not StorefrontBanner.query.filter(
                    StorefrontBanner.page_identifier == old_page,
                    StorefrontBanner.id != banner.id,
                ).first():
                    previous.is_managed = False
            setting = StorefrontBannerSettings.query.filter_by(
                page_identifier=banner.page_identifier
            ).first()
            if setting is None:
                setting = StorefrontBannerSettings(
                    page_identifier=banner.page_identifier
                )
                db.session.add(setting)
            setting.is_managed = True
            db.session.commit()
        except SQLAlchemyError as exc:
            db.session.rollback()
            if uploaded:
                cleanup_admin_image_upload(
                    uploaded["cloudinary_public_id"],
                    uploaded["local_path"],
                    f"failed replacement banner {banner_id}",
                )
            current_app.logger.error(
                "Storefront banner %s could not be updated (%s).",
                banner_id,
                type(exc).__name__,
            )
            flash("The banner could not be saved. Please try again.", "error")
            return render_banner_form(
                banner=banner, form_data=request.form, status=503
            )
        if uploaded:
            cleanup_admin_image_upload(
                old_image[0],
                old_image[1],
                f"replaced storefront banner {banner_id}",
            )
        flash("Banner changes saved.", "success")
        return manager_url(banner.page_identifier)

    @admin_bp.post("/storefront-banners/<int:banner_id>/action")
    @login_required
    def storefront_banner_action(banner_id):
        if not storefront_banner_schema_ready():
            return migration_required()
        banner = StorefrontBanner.query.get_or_404(banner_id)
        page_identifier = banner.page_identifier
        action = (request.form.get("action") or "").strip()
        if action == "delete":
            old_cloudinary_id = banner.cloudinary_public_id
            old_local_path = legacy_local_image_path(banner)
            try:
                db.session.delete(banner)
                db.session.commit()
            except SQLAlchemyError as exc:
                db.session.rollback()
                current_app.logger.error(
                    "Storefront banner %s could not be deleted (%s).",
                    banner_id,
                    type(exc).__name__,
                )
                flash("The banner could not be deleted. Please try again.", "error")
                return manager_url(page_identifier)
            cleanup_admin_image_upload(
                old_cloudinary_id,
                old_local_path,
                f"deleted storefront banner {banner_id}",
            )
            flash("Banner deleted.", "success")
            return manager_url(page_identifier)

        if action == "publish":
            if not (banner.image_path or banner.filename):
                flash("Add a banner image before publishing.", "error")
                return manager_url(page_identifier)
            banner.is_published = True
            banner.is_enabled = True
        elif action == "unpublish":
            banner.is_published = False
        elif action == "toggle":
            banner.is_enabled = not banner.is_enabled
        elif action in {"up", "down"}:
            siblings = StorefrontBanner.query.filter_by(
                page_identifier=page_identifier
            ).order_by(StorefrontBanner.display_order, StorefrontBanner.id).all()
            current_index = siblings.index(banner)
            target_index = current_index - 1 if action == "up" else current_index + 1
            if 0 <= target_index < len(siblings):
                siblings[current_index], siblings[target_index] = (
                    siblings[target_index],
                    siblings[current_index],
                )
                for order, sibling in enumerate(siblings):
                    sibling.display_order = order
        else:
            flash("Choose a valid banner action.", "error")
            return manager_url(page_identifier)

        try:
            db.session.commit()
        except SQLAlchemyError as exc:
            db.session.rollback()
            current_app.logger.error(
                "Storefront banner %s action %s failed (%s).",
                banner_id,
                action,
                type(exc).__name__,
            )
            flash("The banner was not updated. Please try again.", "error")
            return manager_url(page_identifier)
        messages = {
            "publish": "Banner published.",
            "unpublish": "Banner unpublished and saved as a draft.",
            "toggle": "Banner availability updated.",
            "up": "Banner order updated.",
            "down": "Banner order updated.",
        }
        flash(messages[action], "success")
        return manager_url(page_identifier)
