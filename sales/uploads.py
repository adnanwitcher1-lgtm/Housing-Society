"""Upload rules shared by every file the system stores: allowed types, size limit, real content, random names."""
import os
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError

SIGNATURES = {
    ".pdf": (b"%PDF",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
}
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")


def check_upload(file, *, max_mb, extensions=None):
    if getattr(file, "_committed", False):        # already stored: only a new upload is checked
        return
    allowed = extensions or tuple(SIGNATURES)
    ext = os.path.splitext(file.name)[1].lower()
    if ext not in allowed:
        raise ValidationError("Upload a JPG or PNG photo." if extensions else "Upload a PDF, JPG or PNG file.")
    if file.size > max_mb * 1024 * 1024:
        raise ValidationError(f"The file is larger than {max_mb} MB.")
    head = file.read(8)
    file.seek(0)
    if not any(head.startswith(signature) for signature in SIGNATURES[ext]):
        raise ValidationError("The file content does not match its type.")


def validate_customer_file(file):
    check_upload(file, max_mb=getattr(settings, "UPLOAD_MAX_MB", 5))


def validate_photo(file):
    check_upload(file, max_mb=getattr(settings, "UPLOAD_MAX_MB", 5), extensions=IMAGE_EXTENSIONS)


def validate_society_file(file):
    check_upload(file, max_mb=getattr(settings, "SOCIETY_DOCUMENT_MAX_MB", 10))


def _random_name(folder, filename):
    return f"{folder}/{uuid.uuid4().hex}{os.path.splitext(filename)[1].lower()}"


def cnic_path(instance, filename):
    return _random_name("cnic", filename)


def photo_path(instance, filename):
    return _random_name("customers", filename)


def logo_path(instance, filename):
    return _random_name("society_logos", filename)


def society_path(instance, filename):
    return _random_name("society_docs", filename)