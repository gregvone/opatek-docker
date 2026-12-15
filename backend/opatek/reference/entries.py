"""Save local encyclopedia entries and original images in one transaction."""

import base64
import hashlib
import json
from collections import defaultdict
from typing import Annotated
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from opatek.persistence.database import StaleSetting
from opatek.services.image_content import decode_image

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_IMAGE_BYTES = 20 * 1024 * 1024
MAX_REQUEST_BYTES = 28 * 1024 * 1024
EncodedImage = Annotated[str, Field(min_length=4, max_length=4 * ((MAX_IMAGE_BYTES + 2) // 3))]


class EntryFields(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=160)
    characteristics: str = Field(default='', max_length=10000)
    origins_and_habitat: str = Field(default='', max_length=10000)
    potency: str = Field(default='', max_length=10000)
    images: list[EncodedImage] = Field(default_factory=list, max_length=8)


class CreateEntry(EntryFields):
    request_id: UUID


class EditEntry(EntryFields):
    revision: int = Field(ge=0, strict=True)


def _images(encoded_images):
    images = []
    total = 0
    for encoded in encoded_images:
        try:
            data = base64.b64decode(encoded, validate=True)
        except ValueError as error:
            raise ValueError('An image could not be read. Select its original file again.') from error
        if not 0 < len(data) <= MAX_IMAGE_BYTES:
            raise ValueError('Choose images up to 5 MiB each.')
        total += len(data)
        if total > MAX_TOTAL_IMAGE_BYTES:
            raise ValueError('Choose up to 20 MiB of images per entry.')
        mime, _, _ = decode_image(data)
        images.append((mime, data))
    return images


def create_entry(database, command):
    fields = command.model_dump(exclude={'request_id', 'images'})
    images = _images(command.images)
    fields_digest = {
        **fields, 'images': [hashlib.sha256(data).hexdigest() for _, data in images],
    }
    checksum = hashlib.sha256(json.dumps(fields_digest, sort_keys=True).encode()).hexdigest()
    identifier = str(command.request_id)
    with database.write() as connection:
        saved = connection.execute(text('SELECT request_hash FROM reference_entry WHERE id=:id'),
                                   {'id': identifier}).scalar_one_or_none()
        if saved is not None:
            if saved != checksum:
                raise StaleSetting('This entry was already saved. Open the saved entry before starting another.')
            return {'id': identifier}
        if connection.execute(text('SELECT 1 FROM reference_identity WHERE id=:id'),
                              {'id': identifier}).first():
            raise StaleSetting('This encyclopedia identity already exists. Start a new entry.')
        values = fields | {'id': identifier, 'hash': checksum}
        connection.execute(text("""
            INSERT INTO reference_identity (id, cached_name, content_kind)
            VALUES (:id, :name, 'educational')
        """), values)
        connection.execute(text("""
            INSERT INTO reference_entry (id, characteristics, origins_and_habitat, potency, request_hash)
            VALUES (:id, :characteristics, :origins_and_habitat, :potency, :hash)
        """), values)
        _append_images(connection, identifier, images)
    return {'id': identifier}


def _append_images(connection, identifier, images):
    if not images:
        return
    count, total = connection.execute(text("""
        SELECT COUNT(*), COALESCE(SUM(length(data)), 0)
        FROM reference_entry_image WHERE entry_id=:id
    """), {'id': identifier}).one()
    if count + len(images) > 8 or total + sum(len(data) for _, data in images) > MAX_TOTAL_IMAGE_BYTES:
        raise ValueError('An entry can keep up to 8 added images and 20 MiB total.')
    connection.execute(text("""
        INSERT INTO reference_entry_image (id, entry_id, position, mime, data)
        VALUES (:id, :entry, :position, :mime, :data)
    """), [
        {'id': str(uuid4()), 'entry': identifier, 'position': position, 'mime': mime, 'data': data}
        for position, (mime, data) in enumerate(images, start=count + 1)
    ])


def edit_entry(database, identifier, command):
    fields = command.model_dump(exclude={'images', 'revision'})
    images = _images(command.images)
    with database.write() as connection:
        if connection.execute(text('SELECT 1 FROM reference_identity WHERE id=:id'), {'id': identifier}).first() is None:
            raise KeyError('Encyclopedia entry not found.')
        revision = connection.execute(text('SELECT revision FROM reference_entry WHERE id=:id'),
                                      {'id': identifier}).scalar_one_or_none() or 0
        if revision != command.revision:
            raise StaleSetting('This entry has changed. Reopen it to see the saved version before editing again.')
        values = fields | {'id': identifier, 'revision': revision + 1}
        connection.execute(text('UPDATE reference_identity SET cached_name=:name WHERE id=:id'), values)
        connection.execute(text("""
            INSERT INTO reference_entry (id, characteristics, origins_and_habitat, potency, request_hash, revision)
            VALUES (:id, :characteristics, :origins_and_habitat, :potency, '', :revision)
            ON CONFLICT(id) DO UPDATE SET characteristics=excluded.characteristics,
                origins_and_habitat=excluded.origins_and_habitat, potency=excluded.potency,
                revision=excluded.revision
        """), values)
        _append_images(connection, identifier, images)
    return {'id': identifier}


def linked_lab_images(database, identifier):
    with database.engine.connect() as connection:
        images = connection.execute(text("""
            SELECT p.id, p.imported_at, r.id AS record_id, COALESCE(f.container_code, r.code) AS code, r.title AS name, r.kind,
                   c.culture_type, c.form
            FROM culture_photo p JOIN record r ON r.id=p.culture_id
            LEFT JOIN container f ON f.record_id=r.id
            LEFT JOIN culture c ON c.record_id=r.id
            JOIN personal_strain s ON s.record_id=COALESCE(f.strain_id, c.strain_id)
            WHERE s.reference_id=:id
            ORDER BY p.imported_at DESC, p.id
        """), {'id': identifier}).mappings()
        return [dict(image) for image in images]


def authored_entries(connection):
    photos = defaultdict(list)
    for row in connection.execute(text('SELECT id, entry_id, position FROM reference_entry_image ORDER BY position')):
        photos[row.entry_id].append({
            'id': row.id, 'caption': f'Encyclopedia image {row.position}',
            'credit': None, 'license': None, 'local': True,
        })
    rows = connection.execute(text("""
        SELECT i.id, i.cached_name AS name, e.characteristics, e.origins_and_habitat, e.potency, e.revision
        FROM reference_entry e JOIN reference_identity i ON i.id=e.id
    """)).mappings()
    return [
        {**row, 'authored': True, 'photos': photos[row['id']]}
        for row in rows
    ]


def entry_image(database, entry_id, image_id):
    with database.engine.connect() as connection:
        image = connection.execute(text("""
            SELECT data, mime FROM reference_entry_image WHERE entry_id=:entry AND id=:image
        """), {'entry': entry_id, 'image': image_id}).first()
    if image is None:
        raise KeyError('Encyclopedia image is unavailable.')
    return image.data, image.mime
