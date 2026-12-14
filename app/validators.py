"""
Manual validation of request data.

Usage:
    v = Validator(data)
    title = v.string('title', max_length=250)
    latitude = v.number('latitude', min_value=-90, max_value=90)
    v.raise_if_errors()   # 400 with every field error at once
"""
import base64
import binascii
import math
import re
from typing import Any, Dict, Iterable, Optional, Tuple

from django.conf import settings

from app.responses import ValidationError

_MISSING = object()


class Validator:
    def __init__(self, data: Dict[str, Any]):
        self.data = data
        self.errors: Dict[str, str] = {}

    def _get(self, name: str, required: bool) -> Any:
        value = self.data.get(name, _MISSING)
        if value is None:
            value = _MISSING
        if value is _MISSING and required:
            self.errors[name] = 'This field is required.'
        return value

    def string(self, name: str, *, required: bool = True, min_length: int = 1, max_length: Optional[int] = None,
               pattern: Optional[str] = None, pattern_message: str = 'Invalid format.',
               default: Optional[str] = None, strip: bool = True) -> Optional[str]:
        value = self._get(name, required)
        if value is _MISSING:
            return default
        if not isinstance(value, str):
            self.errors[name] = 'Must be a string.'
            return default
        if strip:
            value = value.strip()
        if not required and value == '':
            return default
        if len(value) < min_length:
            self.errors[name] = 'This field may not be blank.' if min_length == 1 else f'Must have at least {min_length} characters.'
        elif max_length is not None and len(value) > max_length:
            self.errors[name] = f'Must have at most {max_length} characters.'
        elif pattern is not None and not re.fullmatch(pattern, value):
            self.errors[name] = pattern_message
        return value

    def number(self, name: str, *, required: bool = True, min_value: Optional[float] = None,
               max_value: Optional[float] = None) -> Optional[float]:
        value = self._get(name, required)
        if value is _MISSING:
            return None
        # bool is a subclass of int in Python: true/false must not pass as 1/0
        # Python's json also accepts NaN and Infinity, which are not valid coordinates
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            self.errors[name] = 'Must be a number.'
            return None
        if min_value is not None and value < min_value or max_value is not None and value > max_value:
            self.errors[name] = f'Must be between {min_value} and {max_value}.'
        return float(value)

    def integer(self, name: str, *, required: bool = True, min_value: Optional[int] = None) -> Optional[int]:
        value = self._get(name, required)
        if value is _MISSING:
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            self.errors[name] = 'Must be an integer.'
            return None
        if min_value is not None and value < min_value:
            self.errors[name] = f'Must be at least {min_value}.'
        return value

    def choice(self, name: str, choices: Iterable[str], *, required: bool = True,
               default: Optional[str] = None) -> Optional[str]:
        choices = list(choices)
        value = self._get(name, required)
        if value is _MISSING:
            return default
        if not isinstance(value, str) or value not in choices:
            self.errors[name] = f'Must be one of: {", ".join(choices)}.'
            return default
        return value

    def add_error(self, name: str, message: str) -> None:
        self.errors.setdefault(name, message)

    def raise_if_errors(self) -> None:
        if self.errors:
            raise ValidationError(self.errors)


# --- Photos -----------------------------------------------------------------------------------------

# File signatures ("magic numbers") of the accepted image formats.
_IMAGE_SIGNATURES = (
    (b'\xff\xd8\xff', 'image/jpeg'),
    (b'\x89PNG\r\n\x1a\n', 'image/png'),
)


def _detect_image_type(head: bytes) -> Optional[str]:
    for signature, content_type in _IMAGE_SIGNATURES:
        if head.startswith(signature):
            return content_type
    if head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        return 'image/webp'
    return None


def validate_photo(encoded: Any) -> Tuple[bytes, str]:
    """
    The photo comes base64-encoded in the JSON field "photo" (so it can travel inside the RSA envelope).
    Returns (image bytes, real content type taken from the bytes, not from the client's word).

    TODO(Pillow): this only checks the file signature and size. With Pillow installed we can
    open the image to confirm it really decodes, limit its dimensions and strip EXIF metadata
    (which may hold the GPS position of the phone).
    """
    if not isinstance(encoded, str) or not encoded:
        raise ValidationError({'photo': 'Send the image base64-encoded in the "photo" field.'})
    max_bytes = settings.REPORT_PHOTO_MAX_BYTES
    if len(encoded) > (max_bytes * 4) // 3 + 4:
        raise ValidationError({'photo': f'The image may have at most {max_bytes // (1024 * 1024)} MB.'})
    try:
        content = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise ValidationError({'photo': 'Not valid base64.'})
    if len(content) > max_bytes:
        raise ValidationError({'photo': f'The image may have at most {max_bytes // (1024 * 1024)} MB.'})
    content_type = _detect_image_type(content[:16])
    if content_type is None:
        raise ValidationError({'photo': 'Only JPEG, PNG and WebP images are accepted.'})
    return content, content_type
