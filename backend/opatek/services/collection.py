"""Transactional strain collection. Saving a strain never registers material."""
import base64
import binascii
import hashlib
import json
from datetime import datetime, timezone
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import text
from opatek.persistence.database import allocate_identity, StaleSetting
from opatek.services.image_content import InvalidPhoto, decode_image


MAX_PICTURE_BYTES = 5 * 1024 * 1024
MAX_ENCODED_PICTURE = 4 * ((MAX_PICTURE_BYTES + 2) // 3)
MAX_PROFILE_REQUEST = MAX_ENCODED_PICTURE + 256 * 1024


class StrainFields(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=160)
    species_label: str = Field(default='Unspecified', min_length=1, max_length=160)
    characteristics: str = Field(default='', max_length=10000)
    origin: str = Field(default='', max_length=10000)
    picture: str | None = Field(default=None, max_length=MAX_ENCODED_PICTURE)
    notes: str = Field(default='', max_length=10000)
    reference_id: UUID | None = None
    edible_confirmed: StrictBool | None = None  # Retain compatibility with saved pre-link requests.


class CreateStrain(StrainFields):
    request_id: UUID


class EditStrain(StrainFields):
    revision: int = Field(strict=True, ge=1)


def stamp():
    return datetime.now(timezone.utc).isoformat()


def _get(connection, identifier):
    row = connection.execute(text('''
        SELECT r.id, r.code, r.title AS name, r.revision, r.created_at, r.updated_at,
               s.species_label, s.notes, s.characteristics, s.origin,
               s.reference_id, i.cached_name AS reference_name,
               EXISTS (SELECT 1 FROM strain_picture WHERE strain_id=r.id) AS has_picture,
               (SELECT count(*) FROM culture WHERE strain_id=r.id) AS culture_count
        FROM record r JOIN personal_strain s ON r.id=s.record_id
        LEFT JOIN reference_identity i ON i.id=s.reference_id WHERE r.id=:id
    '''), {'id': identifier}).mappings().first()
    if row is None:
        raise KeyError('Strain not found.')
    return dict(row)


def list_strains(database, query=''):
    with database.engine.connect() as connection:
        rows = connection.execute(text('SELECT r.id FROM record r JOIN personal_strain s ON r.id=s.record_id ORDER BY r.title COLLATE NOCASE,r.code')).scalars().all()
        values = [_get(connection, identifier) for identifier in rows]
    needle = query.strip().casefold()
    return [v for v in values if needle in (v['name']+' '+v['species_label']+' '+v['code']).casefold()]


def get_strain(database, identifier):
    with database.engine.connect() as connection:
        value = _get(connection, identifier)
        value['history'] = [dict(row) for row in connection.execute(text('SELECT revision,snapshot_json,recorded_at FROM strain_history WHERE record_id=:id ORDER BY revision DESC'), {'id': identifier}).mappings()]
        for row in value['history']:
            row['snapshot'] = json.loads(row.pop('snapshot_json'))
        value['photos'] = [dict(row) for row in connection.execute(text('''
            SELECT p.id, p.imported_at, r.id AS record_id, COALESCE(f.container_code, r.code) AS code,
                   r.title AS name, r.kind, c.culture_type, c.form
            FROM culture_photo p JOIN record r ON r.id=p.culture_id
            LEFT JOIN container f ON f.record_id=r.id
            LEFT JOIN culture c ON c.record_id=r.id
            WHERE c.strain_id=:id OR f.strain_id=:id
            ORDER BY p.imported_at DESC, p.id
        '''), {'id': identifier}).mappings()]
        return value


def strain_picture(database, identifier):
    with database.engine.connect() as connection:
        row = connection.execute(text(
            'SELECT content, mime FROM strain_picture WHERE strain_id=:id'
        ), {'id': identifier}).first()
    if row is None:
        raise KeyError('Profile picture not found.')
    return row.content, row.mime


def _decode_picture(encoded):
    if encoded is None:
        return None
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise InvalidPhoto('Choose a valid profile picture.') from exc
    if not 0 < len(data) <= MAX_PICTURE_BYTES:
        raise InvalidPhoto('Choose a profile picture up to 5 MiB.')
    mime, _, _ = decode_image(data)
    return data, mime


def _save_picture(connection, identifier, picture):
    if picture is None:
        return
    data, mime = picture
    connection.execute(text('''
        INSERT INTO strain_picture(strain_id, content, mime) VALUES (:id, :content, :mime)
        ON CONFLICT(strain_id) DO UPDATE SET content=excluded.content, mime=excluded.mime
    '''), {'id': identifier, 'content': data, 'mime': mime})


def _history(connection, identifier, revision, fields, now):
    connection.execute(text('INSERT INTO strain_history(record_id,revision,snapshot_json,recorded_at) VALUES(:id,:revision,:snapshot,:now)'), {'id': identifier, 'revision': revision, 'snapshot': json.dumps(fields, ensure_ascii=False), 'now': now})


def find_reference_strain(connection, reference_id):
    return connection.execute(text(
        'SELECT record_id FROM personal_strain WHERE reference_id=:id'
    ), {'id': reference_id}).scalar_one_or_none()


def _check_reference(connection, reference_id, identifier=None):
    if reference_id is None:
        return
    if connection.execute(text('SELECT 1 FROM reference_identity WHERE id=:id'),
                          {'id': reference_id}).first() is None:
        raise KeyError('Encyclopedia entry not found.')
    existing = find_reference_strain(connection, reference_id)
    if existing is not None and existing != identifier:
        raise StaleSetting('This encyclopedia entry already has a linked strain. Use that strain from My Collection.')


def insert_strain(connection, fields):
    reference_id = fields.get('reference_id')
    _check_reference(connection, reference_id)
    identifier, code = allocate_identity(connection, 'personal_strain')
    now = stamp()
    connection.execute(text('''
        INSERT INTO record(id,code,kind,title,revision,created_at,updated_at)
        VALUES(:id,:code,'personal_strain',:name,1,:now,:now)
    '''), {'id': identifier, 'code': code, 'name': fields['name'], 'now': now})
    connection.execute(text('''
        INSERT INTO personal_strain(record_id,species_label,notes,reference_id)
        VALUES(:id,:species_label,:notes,:reference_id)
    '''), {**fields, 'id': identifier, 'reference_id': reference_id})
    if fields.get('characteristics') or fields.get('origin'):
        connection.execute(text('''
            UPDATE personal_strain SET characteristics=:characteristics, origin=:origin WHERE record_id=:id
        '''), {'id': identifier, 'characteristics': fields.get('characteristics', ''), 'origin': fields.get('origin', '')})
    _history(connection, identifier, 1, fields, now)
    return identifier


def create_strain(database, command):
    command = CreateStrain.model_validate(command)
    picture = _decode_picture(command.picture)
    fields = command.model_dump(mode='json', exclude={'request_id', 'picture'}, exclude_none=True)
    fields = {key: value for key, value in fields.items() if key not in {'characteristics', 'origin'} or value}
    if picture:
        fields['picture_sha256'] = hashlib.sha256(picture[0]).hexdigest()
    payload_hash = hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    with database.write() as connection:
        receipt = connection.execute(text('SELECT payload_hash,record_id FROM strain_command WHERE request_id=:id'), {'id': str(command.request_id)}).first()
        if receipt:
            if receipt[0] != payload_hash:
                raise StaleSetting('This save request was already used with different values. Reload before starting a new entry.')
            return _get(connection, receipt[1])
        identifier = insert_strain(connection, fields)
        _save_picture(connection, identifier, picture)
        connection.execute(text('INSERT INTO strain_command(request_id,payload_hash,record_id) VALUES(:request,:hash,:id)'), {'request': str(command.request_id), 'hash': payload_hash, 'id': identifier})
        return _get(connection, identifier)


def edit_strain(database, identifier, command):
    command = EditStrain.model_validate(command)
    picture = _decode_picture(command.picture)
    with database.write() as connection:
        current = _get(connection, identifier)
        if current['revision'] != command.revision:
            raise StaleSetting('This strain changed in another window. Your draft is kept; reload the saved entry before editing again.')
        now = stamp()
        connection.execute(text('UPDATE record SET title=:name,revision=revision+1,updated_at=:now WHERE id=:id'), {'id': identifier, 'name': command.name, 'now': now})
        fields = command.model_dump(mode='json', exclude={'revision', 'picture'}, exclude_none=True)
        if picture:
            fields['picture_sha256'] = hashlib.sha256(picture[0]).hexdigest()
        _save_picture(connection, identifier, picture)
        if 'reference_id' not in command.model_fields_set:
            fields['reference_id'] = current['reference_id']
        reference_id = fields.get('reference_id')
        _check_reference(connection, reference_id, identifier)
        connection.execute(text('''
            UPDATE personal_strain SET species_label=:species_label,notes=:notes,reference_id=:reference_id,
                                   characteristics=:characteristics,origin=:origin
            WHERE record_id=:id
        '''), {**fields, 'id': identifier, 'reference_id': reference_id})
        _history(connection, identifier, command.revision+1, {**fields, 'reference_id': reference_id}, now)
        return _get(connection, identifier)


def delete_strain_picture(database, identifier, revision):
    with database.write() as connection:
        current = _get(connection, identifier)
        if not current['has_picture']:
            return current
        if current['revision'] != revision:
            raise StaleSetting('This strain changed in another window. Reload before removing its picture.')
        now = stamp()
        params = {'id': identifier, 'now': now}
        connection.execute(text('DELETE FROM strain_picture WHERE strain_id=:id'), params)
        connection.execute(text('UPDATE record SET revision=revision+1,updated_at=:now WHERE id=:id'), params)
        fields = {key: current[key] for key in ('name', 'species_label', 'notes', 'reference_id', 'characteristics', 'origin')}
        _history(connection, identifier, revision + 1, {**fields, 'picture_removed': True}, now)
        return _get(connection, identifier)
