"""Preserve verified photo originals and regenerate display thumbnails on demand."""
import hashlib
import os
from contextlib import suppress
from datetime import UTC
from io import BytesIO
from tempfile import NamedTemporaryFile
from uuid import UUID

from PIL import Image, ImageOps
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text

from opatek.persistence.backup import BackupError, culture_original_name, digest, no_link
from opatek.persistence.database import StaleSetting, StorageUnavailable
from opatek.services.collection import stamp
from opatek.services.cultures import AddObservation, _details, _get, store_observation
from opatek.services.image_content import FORMATS, InvalidPhoto, decode_image


MAX_PHOTO_BYTES = 20 * 1024 * 1024


class PhotoMetadata(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    caption: str | None = Field(default=None, max_length=500)
    captured_at: AwareDatetime | None = None
    observation_id: UUID | None = None
    observation: AddObservation | None = None
    flush_id: UUID | None = None
    harvest_id: UUID | None = None

    @model_validator(mode='after')
    def one_observation(self):
        associations = sum(value is not None for value in
                           (self.observation_id, self.observation, self.flush_id, self.harvest_id))
        if associations > 1:
            raise ValueError('Attach each photo to one observation, flush, or harvest.')
        return self


def _media_folder(root, folder, *, create=False):
    path = root
    for component in ('media', folder):
        path = path / component
        if create:
            path.mkdir(exist_ok=True)
        no_link(path)
    return path


def _write_file(destination, data, *, staging=None):
    path = None
    try:
        with NamedTemporaryFile(dir=staging or destination.parent, suffix='.part', delete=False) as file:
            path = file.name
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(path, destination)
    finally:
        if path is not None and os.path.exists(path):
            os.unlink(path)


def save_photo(database, identifier, photo_id, observation_id, data, *, get_record=_get, details=_details,
               metadata=None):
    with database.write() as connection:
        record = get_record(connection, identifier)
        caption = captured_at = flush_id = harvest_id = None
        if metadata is not None:
            caption = metadata.caption or None
            captured_at = metadata.captured_at.astimezone(UTC).isoformat() if metadata.captured_at else None
            flush_id = str(metadata.flush_id) if metadata.flush_id else None
            harvest_id = str(metadata.harvest_id) if metadata.harvest_id else None
            if metadata.observation is not None:
                store_observation(connection, record, metadata.observation)
                observation_id = str(metadata.observation.request_id)
            elif metadata.observation_id is not None:
                observation_id = str(metadata.observation_id)
        store_photo(database, connection, record, photo_id, observation_id, data, caption=caption,
                    captured_at=captured_at, flush_id=flush_id, harvest_id=harvest_id)
        return details(connection, identifier)


def store_photo(database, connection, record, photo_id, observation_id, data, *, caption=None, captured_at=None,
                flush_id=None, harvest_id=None):
    identifier = record['id']
    if not 0 < len(data) <= MAX_PHOTO_BYTES:
        raise InvalidPhoto('Choose a photo up to 20 MiB.')
    original_mime, width, height = decode_image(data, allow_heif=True)
    mime = 'image/jpeg' if original_mime in ('image/heic', 'image/heif') else original_mime
    checksum = hashlib.sha256(data).hexdigest()
    if connection.execute(text('''
        SELECT 1 FROM deleted_photo WHERE id=:id
        UNION ALL SELECT 1 FROM pending_material_media WHERE id=:id
    '''), {'id': photo_id}).first():
        raise StaleSetting('This photo was deleted. Select a photo again to start a new upload.')
    saved = connection.execute(text('''
        SELECT culture_id, observation_id, sha256, caption, captured_at, flush_id, harvest_id,
               COALESCE(original_mime,mime) AS original_mime FROM culture_photo WHERE id=:id
    '''), {'id': photo_id}).first()
    if saved is not None:
        if tuple(saved) != (identifier, observation_id, checksum, caption, captured_at,
                            flush_id, harvest_id, original_mime):
            raise StaleSetting('This photo request was already used for a different attachment.')
        return
    if record['archived_at']:
        raise StaleSetting('Restore this record before adding a photo.')
    if observation_id is not None and connection.execute(text('''
        SELECT 1 FROM culture_observation WHERE id=:id AND culture_id=:culture
    '''), {'id': observation_id, 'culture': identifier}).first() is None:
        raise KeyError('Observation not found on this record.')
    if flush_id is not None and connection.execute(text('''
        SELECT 1 FROM flush WHERE id=:event AND container_id=:container
    '''), {'event': flush_id, 'container': identifier}).first() is None:
        raise KeyError('Flush not found on this container.')
    if harvest_id is not None and connection.execute(text('''
        SELECT 1 FROM harvest h JOIN flush f ON f.id=h.flush_id
        WHERE h.id=:event AND f.container_id=:container
    '''), {'event': harvest_id, 'container': identifier}).first() is None:
        raise KeyError('Harvest not found on this container.')

    # Publish the original before committing its row. An interrupted commit can
    # leave an unreferenced original. Retrying the same ID safely reuses it.
    try:
        _media_folder(database.root, 'originals', create=True)
        stage = _media_folder(database.root, 'staging', create=True)
        destination = database.root / culture_original_name(photo_id, original_mime)
        if os.path.lexists(destination):
            no_link(destination)
            if digest(destination) != checksum:
                raise StaleSetting('This photo ID already has a different original.')
        else:
            _write_file(destination, data, staging=stage)
    except (OSError, BackupError) as exc:
        raise StorageUnavailable('The original photo could not be saved. Check the media folder and available space.') from exc
    now = stamp()
    manual_cover = connection.execute(text('''
        SELECT 1 FROM culture_photo WHERE culture_id=:culture AND is_cover=1 AND manual_cover=1
    '''), {'culture': identifier}).first() is not None
    is_cover = not manual_cover
    if is_cover:
        connection.execute(text('UPDATE culture_photo SET is_cover=0 WHERE culture_id=:culture AND is_cover=1'),
                           {'culture': identifier})
    connection.execute(text('''
        INSERT INTO culture_photo (id, culture_id, observation_id, mime, sha256, size_bytes,
                                   width, height, imported_at, is_cover, manual_cover, caption, captured_at,
                                   flush_id, harvest_id, original_mime)
        VALUES (:id, :culture, :observation, :mime, :hash, :size, :width, :height, :now,
                :cover, 0, :caption, :captured, :flush, :harvest, :original_mime)
    '''), {'id': photo_id, 'culture': identifier, 'observation': observation_id, 'mime': mime,
           'hash': checksum, 'size': len(data), 'width': width, 'height': height, 'now': now,
           'cover': is_cover, 'caption': caption, 'captured': captured_at,
           'flush': flush_id, 'harvest': harvest_id, 'original_mime': original_mime})
    connection.execute(text('UPDATE record SET updated_at=:now WHERE id=:id'), {'id': identifier, 'now': now})


def choose_cover(database, identifier, photo_id, *, get_record=_get, details=_details):
    with database.write() as connection:
        record = get_record(connection, identifier)
        if record['archived_at']:
            raise StaleSetting('Restore this record before changing the cover photo.')
        if connection.execute(text('''
            SELECT 1 FROM culture_photo WHERE culture_id=:culture AND id=:id
        '''), {'culture': identifier, 'id': photo_id}).first() is None:
            raise KeyError('Photo not found on this record.')
        connection.execute(text('UPDATE culture_photo SET is_cover=0, manual_cover=0 WHERE culture_id=:culture'),
                           {'culture': identifier})
        connection.execute(text('UPDATE culture_photo SET is_cover=1, manual_cover=1 WHERE id=:id'), {'id': photo_id})
        connection.execute(text('UPDATE record SET updated_at=:now WHERE id=:id'), {'id': identifier, 'now': stamp()})
        return details(connection, identifier)


def delete_photo(database, identifier, photo_id, *, get_record=_get, details=_details):
    params = {'id': photo_id, 'record_id': identifier}
    with database.write() as connection:
        record = get_record(connection, identifier)
        mime = connection.execute(text('''
            SELECT mime FROM deleted_photo WHERE id=:id AND record_id=:record_id
        '''), params).scalar_one_or_none()
        if mime is None:
            if record['archived_at']:
                raise StaleSetting('Restore this record before deleting a photo.')
            photo = connection.execute(text('''
                SELECT COALESCE(original_mime,mime) AS mime, is_cover FROM culture_photo WHERE id=:id AND culture_id=:record_id
            '''), params).first()
            if photo is None:
                raise KeyError('Photo not found on this record.')
            mime = photo.mime
            connection.execute(text('INSERT INTO deleted_photo VALUES (:id, :record_id, :mime)'), {**params, 'mime': mime})
            connection.execute(text('UPDATE container_harvest SET photo_id=NULL WHERE photo_id=:id'), params)
            connection.execute(text('DELETE FROM culture_photo WHERE id=:id'), params)
            if photo.is_cover:
                connection.execute(text('''
                    UPDATE culture_photo SET is_cover=1, manual_cover=0 WHERE id=(
                        SELECT id FROM culture_photo WHERE culture_id=:record_id
                        ORDER BY imported_at DESC, id DESC LIMIT 1
                    )
                '''), params)
            connection.execute(text('UPDATE record SET updated_at=:now WHERE id=:record_id'), {**params, 'now': stamp()})
        result = details(connection, identifier)

    # Commit the detach first so an interrupted operation cannot leave a live row without its original.
    try:
        for relative in (culture_original_name(photo_id, mime), f'media/thumbnails/{photo_id}.jpg'):
            path = database.root / relative
            with suppress(FileNotFoundError):
                _media_folder(database.root, path.parent.name)
                no_link(path)
                path.unlink(missing_ok=True)
    except (OSError, BackupError) as exc:
        raise StorageUnavailable('Photo detached, but its file could not be removed. Retry Delete photo to finish.') from exc
    return result


def read_photo(database, photo_id, thumbnail):
    with database.engine.connect() as connection:
        photo = connection.execute(text('SELECT COALESCE(original_mime,mime) AS mime FROM culture_photo WHERE id=:id'), {'id': photo_id}).first()
    if photo is None:
        raise KeyError('Photo not found.')
    try:
        _media_folder(database.root, 'originals')
        original = database.root / culture_original_name(photo_id, photo.mime)
        no_link(original)
        if not original.is_file():
            raise FileNotFoundError(original)
    except (OSError, BackupError) as exc:
        raise KeyError('Original photo is unavailable.') from exc
    if not thumbnail:
        return original, photo.mime
    try:
        cache = _media_folder(database.root, 'thumbnails', create=True)
        destination = cache / (photo_id + '.jpg')
        if os.path.lexists(destination):
            no_link(destination)
        else:
            with Image.open(original, formats=list(FORMATS)) as image, BytesIO() as output:
                thumbnail_image = ImageOps.exif_transpose(image)
                thumbnail_image.thumbnail((640, 640))
                thumbnail_image.convert('RGB').save(output, format='JPEG', quality=85)
                _write_file(destination, output.getvalue())
        return destination, 'image/jpeg'
    except (OSError, BackupError, Image.DecompressionBombError) as exc:
        raise StorageUnavailable('Thumbnail could not be generated. The original is still available.') from exc
