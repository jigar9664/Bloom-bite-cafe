import os
import uuid

import cloudinary
import cloudinary.uploader
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from PIL import Image, UnidentifiedImageError

MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_IMAGE_WIDTH = 4096
MAX_IMAGE_HEIGHT = 4096
MAX_IMAGE_PIXELS = 16_000_000  # 16 megapixels
ALLOWED_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
ALLOWED_PIL_FORMATS = {"JPEG", "PNG", "WEBP"}

Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS


def configure_cloudinary():
    """Configure Cloudinary SDK from settings (.env only). Raises ValueError if unconfigured."""
    cloud_name = (getattr(settings, "CLOUDINARY_CLOUD_NAME", "") or "").strip()
    api_key = (getattr(settings, "CLOUDINARY_API_KEY", "") or "").strip()
    api_secret = (getattr(settings, "CLOUDINARY_API_SECRET", "") or "").strip()
    if (
        not cloud_name
        or not api_key
        or not api_secret
        or cloud_name.startswith("your_")
        or cloud_name.startswith("replace-with-")
    ):
        raise ValueError("Cloudinary credentials are not configured in .env.")
    cloudinary.config(
        cloud_name=cloud_name,
        api_key=api_key,
        api_secret=api_secret,
        secure=True,
    )


def validate_uploaded_image(uploaded_file):
    """Validate extension, <=5 MB size, and actual image binary content via Pillow."""
    if uploaded_file is None:
        raise DjangoValidationError("No image file provided.")

    size = getattr(uploaded_file, "size", 0) or 0
    if size <= 0:
        raise DjangoValidationError("Uploaded image file is empty.")
    if size > MAX_IMAGE_BYTES:
        raise DjangoValidationError("Image size exceeds the 5 MB maximum limit.")

    _, ext = os.path.splitext((getattr(uploaded_file, "name", "") or "").lower())
    if ext not in ALLOWED_EXTS:
        raise DjangoValidationError("Unsupported image format. Allowed formats: JPG, JPEG, PNG, WEBP.")

    try:
        uploaded_file.seek(0)
        with Image.open(uploaded_file) as img:
            width, height = img.size
            fmt = (img.format or "").upper()
            if width <= 0 or height <= 0:
                raise DjangoValidationError("Invalid image dimensions.")
            if width > MAX_IMAGE_WIDTH or height > MAX_IMAGE_HEIGHT:
                raise DjangoValidationError(
                    f"Image dimensions ({width}x{height}) exceed the {MAX_IMAGE_WIDTH}x{MAX_IMAGE_HEIGHT} limit."
                )
            if (width * height) > MAX_IMAGE_PIXELS:
                raise DjangoValidationError("Image exceeds the 16 megapixel maximum limit.")
            img.verify()
        uploaded_file.seek(0)
    except DjangoValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise DjangoValidationError("Image exceeds the 16 megapixel decompression limit.") from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise DjangoValidationError("Invalid or corrupted image file content.") from exc

    if fmt not in ALLOWED_PIL_FORMATS:
        raise DjangoValidationError("Invalid image content. Allowed formats: JPEG, PNG, WEBP.")


def build_optimized_cloudinary_url(secure_url: str, width: int = 600) -> str:
    """Inject f_auto,q_auto,w_<width>,c_fill delivery transformation into a Cloudinary URL."""
    url = (secure_url or "").strip()
    if not url:
        return ""
    marker = "/image/upload/"
    if marker not in url:
        return url
    transform = f"f_auto,q_auto,w_{width},c_fill/"
    prefix, rest = url.split(marker, 1)
    if rest.startswith("f_auto,"):
        return url
    return f"{prefix}{marker}{transform}{rest}"


def build_responsive_srcset(secure_url: str) -> str:
    """Return responsive srcset for 360w, 600w, and 900w Cloudinary variants."""
    if not (secure_url or "").strip() or "/image/upload/" not in secure_url:
        return ""
    return ", ".join(
        f"{build_optimized_cloudinary_url(secure_url, w)} {w}w" for w in (360, 600, 900)
    )


def upload_menu_item_image(uploaded_file, item_code: str):
    """Upload validated image to Cloudinary under bloom_bite/menu and return (secure_url, public_id)."""
    configure_cloudinary()
    safe_code = "".join(ch for ch in (item_code or "item").lower() if ch.isalnum() or ch in ("-", "_")) or "item"
    public_id_hint = f"{safe_code}_{uuid.uuid4().hex[:8]}"
    result = cloudinary.uploader.upload(
        uploaded_file,
        folder="bloom_bite/menu",
        public_id=public_id_hint,
        resource_type="image",
        overwrite=False,
        unique_filename=True,
    )
    secure_url = (result.get("secure_url") or "").strip()
    public_id = (result.get("public_id") or "").strip()
    if not secure_url or not public_id:
        raise RuntimeError("Cloudinary upload did not return secure_url and public_id.")
    return secure_url, public_id


def destroy_cloudinary_image(public_id: str) -> bool:
    """Delete a Cloudinary asset by public_id; returns True if deleted or empty."""
    pid = (public_id or "").strip()
    if not pid:
        return True
    try:
        configure_cloudinary()
        cloudinary.uploader.destroy(pid, resource_type="image")
        return True
    except Exception:
        return False
