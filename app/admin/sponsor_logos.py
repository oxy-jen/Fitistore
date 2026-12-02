import re
from uuid import uuid4

from flask import current_app, flash, redirect, render_template, request, url_for
from flask_login import login_required
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.models import SponsorLogo
from app.services.product_images import legacy_local_image_path, product_image_url
from app.services.sponsor_logos import (
    SPONSOR_COMPANY_DESCRIPTION_MAX_LENGTH,
    SPONSOR_LOGO_DEFAULT_COLORS,
    SPONSOR_LOGO_DEFAULT_ZOOM_PERCENT,
    normalize_sponsor_color,
    normalize_sponsor_website_url,
    sponsor_logo_schema_ready,
)


IMAGE_OFFSET_MAX = 50
IMAGE_ZOOM_PERCENT_MIN = 1
IMAGE_ZOOM_PERCENT_MAX = 2147483647


def _form_values():
    name = (request.form.get("name") or "").strip()
    if len(name) > 100:
        return None, "Sponsor names must be 100 characters or fewer."
    company_description = (request.form.get("company_description") or "").strip()
    if len(company_description) > SPONSOR_COMPANY_DESCRIPTION_MAX_LENGTH:
        return None, (
            "Company information must be "
            f"{SPONSOR_COMPANY_DESCRIPTION_MAX_LENGTH} characters or fewer."
        )
    try:
        website_url = normalize_sponsor_website_url(request.form.get("website_url"))
        colors = {
            field: normalize_sponsor_color(
                request.form.get(field) or SPONSOR_LOGO_DEFAULT_COLORS[field]
            )
            for field in SPONSOR_LOGO_DEFAULT_COLORS
        }
    except ValueError as exc:
        return None, str(exc)

    alt_text = (request.form.get("alt_text") or "").strip()
    if len(alt_text) > 255:
        return None, "Logo descriptions must be 255 characters or fewer."
    if not alt_text:
        alt_text = f"{name} logo" if name else "Sponsor logo"

    numeric_fields = (
        ("image_offset_x", -IMAGE_OFFSET_MAX, IMAGE_OFFSET_MAX, 0),
        ("image_offset_y", -IMAGE_OFFSET_MAX, IMAGE_OFFSET_MAX, 0),
        (
            "image_zoom_percent",
            IMAGE_ZOOM_PERCENT_MIN,
            IMAGE_ZOOM_PERCENT_MAX,
            SPONSOR_LOGO_DEFAULT_ZOOM_PERCENT,
        ),
        ("display_order", 0, 10000, 0),
    )
    numbers = {}
    for field, minimum, maximum, default in numeric_fields:
        raw_value = (request.form.get(field) or str(default)).strip()
        if not re.fullmatch(r"-?\d+", raw_value):
            return None, "Image placement, size, and order must be whole numbers."
        value = int(raw_value)
        if not minimum <= value <= maximum:
            return None, "Image placement, size, or order is outside the allowed range."
        numbers[field] = value

    return {
        "name": name,
        "website_url": website_url,
        "company_description": company_description,
        "alt_text": alt_text,
        "is_active": request.form.get("is_active") == "1",
        **numbers,
        **colors,
    }, None


def register_sponsor_logo_routes(
    admin_bp,
    *,
    validate_image_bytes,
    store_admin_image_upload,
    cleanup_admin_image_upload,
):
    def sponsor_logos_url():
        return redirect(url_for("admin.sponsor_logos"))

    def upload_sponsor_image(image_file):
        if not image_file or not image_file.filename:
            return None, None
        maximum_bytes = int(current_app.config.get("MAX_CONTENT_LENGTH") or 10 * 1024 * 1024)
        data = image_file.read(maximum_bytes + 1)
        extension, error = validate_image_bytes(image_file.filename, data)
        if error:
            return None, error
        upload_key = uuid4().hex
        try:
            uploaded = store_admin_image_upload(
                data,
                image_file.filename,
                "sponsor-logos",
                f"sponsor-{upload_key}.{extension}",
            )
        except Exception as exc:
            current_app.logger.warning(
                "Sponsor logo image upload failed (%s).", type(exc).__name__
            )
            return None, "The logo image could not be uploaded. Check the file and try again."
        return uploaded, None

    @admin_bp.get("/sponsor-logos")
    @login_required
    def sponsor_logos():
        schema_ready = sponsor_logo_schema_ready()
        logos = []
        next_display_order = 0
        if schema_ready:
            try:
                logos = SponsorLogo.query.order_by(
                    SponsorLogo.display_order.asc(), SponsorLogo.id.asc()
                ).all()
                logos = [
                    {"logo": logo, "image_url": product_image_url(logo)}
                    for logo in logos
                ]
                next_display_order = (
                    db.session.query(func.max(SponsorLogo.display_order)).scalar() or 0
                ) + 1
            except SQLAlchemyError as exc:
                db.session.rollback()
                current_app.logger.error(
                    "Sponsor logos could not be loaded in admin (%s).",
                    type(exc).__name__,
                )
                flash("Sponsor logos could not be loaded. Please reload and try again.", "error")
        return render_template(
            "admin/sponsor_logos.html",
            title="Homepage sponsor logos",
            schema_ready=schema_ready,
            logos=logos,
            next_display_order=next_display_order,
            default_colors=SPONSOR_LOGO_DEFAULT_COLORS,
            image_offset_max=IMAGE_OFFSET_MAX,
            image_zoom_percent_min=IMAGE_ZOOM_PERCENT_MIN,
            image_zoom_percent_default=SPONSOR_LOGO_DEFAULT_ZOOM_PERCENT,
            company_description_max_length=SPONSOR_COMPANY_DESCRIPTION_MAX_LENGTH,
        )

    @admin_bp.post("/sponsor-logos")
    @login_required
    def create_sponsor_logo():
        if not sponsor_logo_schema_ready():
            flash("Sponsor-logo storage is not ready. Run `flask --app manage:app migrate-home-sponsor-logos` and try again.", "error")
            return sponsor_logos_url()

        values, error = _form_values()
        if error:
            flash(error, "error")
            return sponsor_logos_url()
        uploaded, error = upload_sponsor_image(request.files.get("image"))
        if error:
            flash(error, "error")
            return sponsor_logos_url()
        if not uploaded:
            flash("Choose an image for the new sponsor logo.", "error")
            return sponsor_logos_url()

        logo = SponsorLogo(
            **values,
            filename=uploaded["filename"],
            storage_backend=uploaded["storage_backend"],
            cloudinary_public_id=uploaded["cloudinary_public_id"],
        )
        try:
            db.session.add(logo)
            db.session.commit()
        except SQLAlchemyError as exc:
            db.session.rollback()
            cleanup_admin_image_upload(
                uploaded["cloudinary_public_id"],
                uploaded["local_path"],
                "failed sponsor logo upload",
            )
            current_app.logger.error(
                "Sponsor logo could not be saved (%s).", type(exc).__name__
            )
            flash("The sponsor logo could not be saved. Please try again.", "error")
            return sponsor_logos_url()
        flash("Sponsor logo added.", "success")
        return sponsor_logos_url()

    @admin_bp.post("/sponsor-logos/<int:logo_id>")
    @login_required
    def save_sponsor_logo(logo_id):
        if not sponsor_logo_schema_ready():
            flash("Sponsor-logo storage is not ready. Run `flask --app manage:app migrate-home-sponsor-logos` and try again.", "error")
            return sponsor_logos_url()
        logo = SponsorLogo.query.get_or_404(logo_id)
        values, error = _form_values()
        if error:
            flash(error, "error")
            return sponsor_logos_url()
        if "company_description" not in request.form:
            values["company_description"] = logo.company_description or ""

        uploaded, error = upload_sponsor_image(request.files.get("image"))
        if error:
            flash(error, "error")
            return sponsor_logos_url()
        old_cloudinary_id = logo.cloudinary_public_id if uploaded else None
        old_local_path = legacy_local_image_path(logo) if uploaded else None
        for field, value in values.items():
            setattr(logo, field, value)
        if uploaded:
            logo.filename = uploaded["filename"]
            logo.storage_backend = uploaded["storage_backend"]
            logo.cloudinary_public_id = uploaded["cloudinary_public_id"]

        try:
            db.session.commit()
        except SQLAlchemyError as exc:
            db.session.rollback()
            if uploaded:
                cleanup_admin_image_upload(
                    uploaded["cloudinary_public_id"],
                    uploaded["local_path"],
                    f"failed replacement sponsor logo {logo_id}",
                )
            current_app.logger.error(
                "Sponsor logo %s could not be updated (%s).",
                logo_id,
                type(exc).__name__,
            )
            flash("The sponsor logo could not be updated. Please try again.", "error")
            return sponsor_logos_url()
        if uploaded:
            cleanup_admin_image_upload(
                old_cloudinary_id,
                old_local_path,
                f"replaced sponsor logo {logo_id}",
            )
        flash("Sponsor logo saved.", "success")
        return sponsor_logos_url()

    @admin_bp.post("/sponsor-logos/<int:logo_id>/delete")
    @login_required
    def delete_sponsor_logo(logo_id):
        if not sponsor_logo_schema_ready():
            flash("Sponsor-logo storage is not ready. Run `flask --app manage:app migrate-home-sponsor-logos` and try again.", "error")
            return sponsor_logos_url()
        logo = SponsorLogo.query.get_or_404(logo_id)
        old_cloudinary_id = logo.cloudinary_public_id
        old_local_path = legacy_local_image_path(logo)
        try:
            db.session.delete(logo)
            db.session.commit()
        except SQLAlchemyError as exc:
            db.session.rollback()
            current_app.logger.error(
                "Sponsor logo %s could not be deleted (%s).",
                logo_id,
                type(exc).__name__,
            )
            flash("The sponsor logo could not be deleted. Please try again.", "error")
            return sponsor_logos_url()
        cleanup_admin_image_upload(
            old_cloudinary_id,
            old_local_path,
            f"deleted sponsor logo {logo_id}",
        )
        flash("Sponsor logo deleted.", "success")
        return sponsor_logos_url()
