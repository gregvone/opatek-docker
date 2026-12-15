"""Validate a supported single image before preserving its original bytes."""

from io import BytesIO

from PIL import Image

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:  # The pinned runtime dependency is required for HEIC/HEIF uploads.
    pillow_heif = None

FORMATS = {'JPEG': 'image/jpeg', 'PNG': 'image/png', 'WEBP': 'image/webp', 'HEIF': 'image/jpeg'}
HEIF_MIMES = {'image/heic', 'image/heif'}
MAX_IMAGE_PIXELS = 30_000_000


class InvalidPhoto(ValueError):
    pass


def decode_image(data, *, allow_heif=False):
    try:
        file_mime = None
        if allow_heif and pillow_heif is not None:
            file_mime = pillow_heif.get_file_mimetype(BytesIO(data))
        if file_mime and file_mime.endswith('-sequence'):
            raise InvalidPhoto('Use a single HEIC or HEIF image, not a sequence or other format.')
        if file_mime not in HEIF_MIMES:
            file_mime = None
        formats = list(FORMATS) if allow_heif else list(FORMATS.keys())[:3]
        if not allow_heif:
            formats = ['JPEG', 'PNG', 'WEBP']
        if allow_heif and pillow_heif is None:
            raise InvalidPhoto('HEIC/HEIF photo support is unavailable in this portable build.')
        with Image.open(BytesIO(data), formats=formats) as image:
            if image.width * image.height > MAX_IMAGE_PIXELS or getattr(image, 'is_animated', False):
                raise InvalidPhoto('Use a single image up to 30 megapixels.')
            mime = file_mime if image.format == 'HEIF' else FORMATS[image.format]
            image.verify()
        with Image.open(BytesIO(data), formats=formats) as image:
            image.load()
            return mime, image.width, image.height
    except (OSError, Image.DecompressionBombError, SyntaxError) as exc:
        raise InvalidPhoto('The photo could not be decoded as JPEG, PNG or WebP.') from exc
