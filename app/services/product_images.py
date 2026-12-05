from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageOps, UnidentifiedImageError
from uuid import uuid4
from urllib.parse import quote

from flask import current_app, url_for

SAMPLE_IMAGE_PREFIX = "sample-"
MAX_IMAGE_OPTIMIZATION_PIXELS = 4_000_000


class ImageStorageError(RuntimeError):
    pass


def cloudinary_configured() -> bool:
    return all(
        current_app.config.get(name)
        for name in ("CLOUDINARY_CLOUD_NAME", "CLOUDINARY_API_KEY", "CLOUDINARY_API_SECRET")
    )


def configure_cloudinary(require_secret: bool = True):
    required = ("CLOUDINARY_CLOUD_NAME",) if not require_secret else ("CLOUDINARY_CLOUD_NAME", "CLOUDINARY_API_KEY", "CLOUDINARY_API_SECRET")
    if not all(current_app.config.get(name) for name in required):
        raise ImageStorageError("Cloudinary is not configured. Set the Cloudinary environment variables before uploading product images.")
    import cloudinary

    cloudinary.config(
        cloud_name=current_app.config["CLOUDINARY_CLOUD_NAME"],
        api_key=current_app.config.get("CLOUDINARY_API_KEY"),
        api_secret=current_app.config.get("CLOUDINARY_API_SECRET"),
        secure=True,
    )


def cloudinary_public_id(product, original_filename: str, prefix: str = "products", content_hash: str | None = None) -> str:
    safe_name = Path(original_filename or "product").stem[:60] or "product"
    safe_name = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "-" for ch in safe_name).strip("-_") or "product"
    product_part = f"product-{product.id}" if getattr(product, "id", None) else "new-product"
    asset_key = content_hash or uuid4().hex
    return f"fity/{prefix}/{product_part}/{asset_key}-{safe_name}"


def image_content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def optimize_image_bytes(data: bytes) -> bytes:
    """Optimize small static raster uploads without decoding oversized images."""
    try:
        with Image.open(BytesIO(data)) as image:
            if image.width * image.height > MAX_IMAGE_OPTIMIZATION_PIXELS:
                return data
            if getattr(image, "n_frames", 1) > 1:
                return data
            image = ImageOps.exif_transpose(image)
            image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
            output = BytesIO()
            mode = "RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB"
            image.convert(mode).save(output, format="WEBP", quality=82, method=5)
            optimized = output.getvalue()
            return optimized if len(optimized) < len(data) else data
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return data
def upload_image_bytes(data: bytes, public_id: str, resource_type: str = "image", overwrite: bool = False) -> dict:
    if resource_type == "image":
        data = optimize_image_bytes(data)
    configure_cloudinary()
    import cloudinary.uploader

    try:
        return cloudinary.uploader.upload(
            data,
            public_id=public_id,
            resource_type=resource_type,
            overwrite=overwrite,
            unique_filename=False,
            secure=True,
        )
    except Exception as exc:
        raise ImageStorageError("Cloudinary upload failed. Please try again.") from exc


def delete_cloudinary_asset(public_id: str) -> None:
    if not public_id:
        return
    configure_cloudinary()
    import cloudinary.uploader

    try:
        result = cloudinary.uploader.destroy(public_id, resource_type="image", invalidate=True)
    except Exception as exc:
        raise ImageStorageError("Cloudinary deletion failed. The product image was kept so cleanup can be retried.") from exc
    if result.get("result") not in {"ok", "not found"}:
        raise ImageStorageError("Cloudinary deletion was not confirmed. The product image was kept so cleanup can be retried.")


def cloudinary_image_url(image) -> str:
    public_id = getattr(image, "cloudinary_public_id", "")
    cloud_name = current_app.config.get("CLOUDINARY_CLOUD_NAME")
    if not public_id or not cloud_name:
        return ""
    return f"https://res.cloudinary.com/{quote(cloud_name, safe='')}/image/upload/{quote(public_id, safe='/')}"

def legacy_local_image_path(image):
    if not image or not getattr(image, "filename", ""):
        return None
    upload_dir = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    image_path = (upload_dir / image.filename).resolve()
    if image_path.parent != upload_dir:
        return None
    ext = image_path.suffix.lower().lstrip(".")
    if ext not in current_app.config["ALLOWED_IMAGE_EXTENSIONS"] and not image.filename.startswith(SAMPLE_IMAGE_PREFIX):
        return None
    return image_path


def product_image_content_hash(image):
    if not image:
        return None
    public_id = getattr(image, "cloudinary_public_id", "")
    if public_id:
        asset_key = public_id.rsplit("/", 1)[-1].split("-", 1)[0].lower()
        if len(asset_key) == 64 and all(character in "0123456789abcdef" for character in asset_key):
            return asset_key
    image_path = legacy_local_image_path(image)
    if image_path and image_path.is_file():
        try:
            return image_content_hash(image_path.read_bytes())
        except OSError:
            return None
    return None


def valid_product_image(image) -> bool:
    if not image:
        return False
    if getattr(image, "cloudinary_public_id", ""):
        # Cloudinary may be configured on one environment but absent on another.
        # In that case use the retained local upload instead of hiding a valid image.
        if cloudinary_image_url(image):
            return True
    image_path = legacy_local_image_path(image)
    if not image_path:
        return False
    # Sample catalogue artwork is shipped as a static asset, not necessarily
    # copied into the writable upload directory used by every environment.
    if Path(getattr(image, "filename", "")).name.startswith(SAMPLE_IMAGE_PREFIX):
        return True
    return image_path.is_file()


def product_image_url(image) -> str:
    if image and getattr(image, "cloudinary_public_id", ""):
        url = cloudinary_image_url(image)
        if url:
            return url
    image_path = legacy_local_image_path(image)
    if image_path and (
        image_path.is_file()
        or Path(getattr(image, "filename", "")).name.startswith(SAMPLE_IMAGE_PREFIX)
    ):
        return url_for("static", filename="uploads/" + image.filename)
    return url_for("static", filename="images/mainLogo-160.png")


def product_image_alt(image, fallback="Temporary product placeholder") -> str:
    if valid_product_image(image):
        return image.alt_text
    return fallback


def product_display_image(product):
    images = list(product.images)
    primary_cloudinary = [image for image in images if image.is_primary and getattr(image, "cloudinary_public_id", "")]
    cloudinary = [image for image in images if getattr(image, "cloudinary_public_id", "")]
    primary_legacy = [image for image in images if image.is_primary and not getattr(image, "cloudinary_public_id", "")]
    legacy = [image for image in images if not getattr(image, "cloudinary_public_id", "")]
    for image in primary_cloudinary + cloudinary + primary_legacy + legacy:
        if valid_product_image(image):
            return image
    return None


def product_gallery_images(product, main_image=None):
    images = list(product.images)
    main_image = main_image or product_display_image(product)
    if main_image:
        images = [main_image, *(image for image in images if image is not main_image)]

    gallery = []
    seen = set()
    for image in images:
        if not valid_product_image(image):
            continue
        content_hash = product_image_content_hash(image)
        public_id = getattr(image, "cloudinary_public_id", "")
        if content_hash:
            key = ("content", content_hash)
        elif public_id:
            key = ("cloudinary", public_id)
            source_key = (
                "legacy-cloudinary-source",
                (getattr(image, "filename", "") or "").casefold(),
                (getattr(image, "alt_text", "") or "").casefold(),
            )
            if source_key in seen:
                continue
            seen.add(source_key)
        else:
            key = ("local", getattr(image, "filename", "").casefold())
        if key in seen:
            continue
        seen.add(key)
        gallery.append(image)
    return gallery
