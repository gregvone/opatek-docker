"""Encyclopedia browsing, bookmarks, and read-only compatibility for earlier profiles."""
import hashlib
import json
import sqlite3
from contextlib import closing
from io import BytesIO
from pathlib import Path
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator
from PIL import Image
from sqlalchemy import text
from opatek.persistence.backup import no_link
from opatek.persistence.database import StaleSetting
from opatek.reference.entries import authored_entries
from opatek.services.collection import stamp


class PackageError(ValueError):
    pass


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Source(Contract):
    id: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=300)
    author: str | None = Field(default=None, max_length=300)
    url: str | None = Field(default=None, max_length=2000)
    published_on: str | None = Field(default=None, max_length=100)

    @field_validator('url')
    @classmethod
    def safe_url(cls, value):
        if value is not None:
            from urllib.parse import urlsplit
            parsed = urlsplit(value)
            if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError('Reference links must be ordinary HTTPS URLs.')
        return value


PHOTO_FORMATS = {
    'image/jpeg': ('jpg', 'JPEG'),
    'image/png': ('png', 'PNG'),
    'image/webp': ('webp', 'WEBP'),
}
MAX_PHOTO_BYTES = 10 * 1024 * 1024
MAX_PACKAGE_PHOTO_BYTES = 500 * 1024 * 1024


class ReferencePhoto(Contract):
    id: UUID
    mime: Literal['image/jpeg', 'image/png', 'image/webp']
    sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    caption: str = Field(min_length=1, max_length=300)
    credit: str = Field(min_length=1, max_length=300)
    license: str = Field(min_length=1, max_length=300)


class Claim(Contract):
    text: str = Field(min_length=1, max_length=5000)
    evidence: Literal['documented', 'community-reported', 'disputed', 'unverified']
    source_ids: list[str] = Field(default_factory=list, max_length=30)


class Profile(Contract):
    id: UUID
    name: str = Field(min_length=1, max_length=160)
    species_label: str = Field(min_length=1, max_length=160)
    description: str = Field(max_length=10000)
    aliases: list[str] = Field(default_factory=list, max_length=100)
    claims: list[Claim] = Field(default_factory=list, max_length=100)
    sources: list[Source] = Field(default_factory=list, max_length=100)
    photos: list[ReferencePhoto] = Field(default_factory=list, max_length=8)

    @field_validator('aliases')
    @classmethod
    def aliases_valid(cls, values):
        if any(not x.strip() or len(x) > 160 for x in values):
            raise ValueError('Invalid reference alias.')
        return values


class Manifest(Contract):
    format_version: Literal[1, 2]
    package_id: UUID
    content_version: str = Field(min_length=1, max_length=100)
    content_kind: Literal['educational']
    database_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    profile_count: int = Field(strict=True, ge=0, le=500)
    synthetic_fixture: StrictBool = False
    release: int | None = Field(default=None, strict=True, ge=1, le=2147483647)


class BookmarkUpdate(Contract):
    favorite: StrictBool
    note: str = Field(default='', max_length=10000)
    revision: int = Field(strict=True, ge=0)


def _hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _photo_bytes(directory, photo):
    parent = directory / 'photos'
    no_link(parent)
    suffix, _ = PHOTO_FORMATS[photo.mime]
    path = parent / f'{photo.id}.{suffix}'
    no_link(path)
    if not path.is_file() or not 0 < path.stat().st_size <= MAX_PHOTO_BYTES:
        raise PackageError('Reference photo file is missing or oversized.')
    with path.open('rb') as stream:
        data = stream.read(MAX_PHOTO_BYTES + 1)
    if len(data) > MAX_PHOTO_BYTES or hashlib.sha256(data).hexdigest() != photo.sha256:
        raise PackageError('Reference photo checksum does not match.')
    return data


def _verify_photo(directory, photo):
    data = _photo_bytes(directory, photo)
    try:
        with Image.open(BytesIO(data), formats=[PHOTO_FORMATS[photo.mime][1]]) as image:
            if image.width * image.height > 30_000_000 or getattr(image, 'is_animated', False):
                raise PackageError('Reference photo must be a single image up to 30 megapixels.')
            image.verify()
        with Image.open(BytesIO(data), formats=[PHOTO_FORMATS[photo.mime][1]]) as image:
            image.load()
    except (Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise PackageError('Reference photo could not be decoded.') from exc
    return len(data)


def read_package(directory, expected_manifest_hash=None, *, verify_photos=True):
    """Fixed paths, read-only SQLite, bounded content, strict plain-text model."""
    directory = Path(directory)
    try:
        no_link(directory)
        manifest_path, database_path = directory / 'manifest.json', directory / 'reference.sqlite3'
        for path, limit in ((manifest_path, 16384), (database_path, 20*1024*1024)):
            no_link(path)
            if not path.is_file() or path.stat().st_size > limit:
                raise PackageError('Reference package file is missing or oversized.')
        manifest_hash = _hash(manifest_path)
        if expected_manifest_hash and manifest_hash != expected_manifest_hash:
            raise PackageError('Reference manifest has changed; the package is unavailable.')
        manifest = Manifest.model_validate_json(manifest_path.read_bytes())
        if directory.name != str(manifest.package_id):
            raise PackageError('Reference package identity does not match its folder.')
        if _hash(database_path) != manifest.database_sha256:
            raise PackageError('Reference database checksum does not match.')
        with closing(sqlite3.connect(database_path.resolve().as_uri()+'?mode=ro&immutable=1', uri=True)) as connection:
            connection.execute('PRAGMA trusted_schema=OFF')
            connection.execute('PRAGMA query_only=ON')
            ticks = [0]
            def bounded():
                ticks[0] += 1
                return int(ticks[0] > 10000)
            connection.set_progress_handler(bounded, 1000)
            schema = connection.execute("SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
            if sorted(schema) != [('table', 'profile')]:
                raise PackageError('Unsupported reference database structure.')
            if connection.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise PackageError('Reference integrity check failed.')
            if [row[1] for row in connection.execute('PRAGMA table_info(profile)')] != ['id','document_json']:
                raise PackageError('Unsupported profile columns.')
            rows = connection.execute('SELECT id,document_json FROM profile LIMIT 501').fetchall()
            if len(rows) != manifest.profile_count:
                raise PackageError('Reference profile count does not match.')
            profiles = []
            photo_ids = set()
            photo_bytes = 0
            for identifier, document in rows:
                profile = Profile.model_validate_json(document)
                if str(profile.id) != identifier:
                    raise PackageError('Reference profile identity mismatch.')
                sources = {source.id for source in profile.sources}
                if len(sources) != len(profile.sources) or any(set(claim.source_ids)-sources for claim in profile.claims):
                    raise PackageError('Reference claim has invalid sources.')
                if any(claim.evidence == 'documented' and not claim.source_ids for claim in profile.claims):
                    raise PackageError('Documented claims require a source.')
                if manifest.format_version == 1 and 'photos' in profile.model_fields_set:
                    raise PackageError('Reference photos require package format 2.')
                for photo in profile.photos:
                    if photo.id in photo_ids:
                        raise PackageError('Duplicate reference photo identity.')
                    photo_ids.add(photo.id)
                    if len(photo_ids) > 500:
                        raise PackageError('Reference package contains too many photos.')
                    if verify_photos:
                        photo_bytes += _verify_photo(directory, photo)
                        if photo_bytes > MAX_PACKAGE_PHOTO_BYTES:
                            raise PackageError('Reference package photos exceed the total size limit.')
                profiles.append(profile.model_dump(mode='json'))
            if len({p['id'] for p in profiles}) != len(profiles):
                raise PackageError('Duplicate reference identities.')
        return manifest.model_dump(mode='json'), profiles, manifest_hash
    except (OSError, sqlite3.Error, ValueError) as exc:
        if isinstance(exc, PackageError):
            raise
        raise PackageError('Reference package could not be validated.') from exc


def species_key(label):
    return ' '.join(label.casefold().split())


def read_legacy_package(database, connection):
    active = connection.execute(text('SELECT package_id,manifest_hash FROM reference_package WHERE id=1')).first()
    if active is None:
        return None, []
    try:
        identifier = str(UUID(active[0]))
        for path in (database.root / 'reference', database.root / 'reference/packages'):
            no_link(path)
        manifest, profiles, _ = read_package(database.root / 'reference/packages' / identifier, active[1], verify_photos=False)
        return manifest, profiles
    except (OSError, ValueError) as exc:
        raise PackageError('Installed reference package is unavailable or invalid. Your favorites and notes are retained.') from exc


CURRENT_INSTALLATIONS = """
    SELECT i.package_id, i.species_key, i.release, i.manifest_hash
    FROM reference_installation i
    WHERE i.release=(SELECT MAX(v.release) FROM reference_installation v WHERE v.species_key=i.species_key)
"""


def _read_installation(database, installation):
    for path in (database.root / 'reference', database.root / 'reference/packages'):
        no_link(path)
    folder = database.root / 'reference/packages' / str(UUID(installation.package_id))
    manifest, profiles, _ = read_package(folder, installation.manifest_hash, verify_photos=False)
    return manifest, profiles


def _catalog(database, connection):
    current = connection.execute(text(CURRENT_INSTALLATIONS + ' ORDER BY i.species_key')).all()
    packages, profiles, errors = [], [], []
    for installation in current:
        try:
            manifest, entries = _read_installation(database, installation)
            if not entries:
                raise PackageError('Installed species package has no profiles.')
        except (OSError, ValueError):
            errors.append('An installed species package is unavailable or invalid. Your bookmarks are retained.')
            continue
        packages.append({**manifest, 'species_label': entries[0]['species_label']})
        profiles.extend({**entry, 'package_id': manifest['package_id']} for entry in entries)
    try:
        legacy, entries = read_legacy_package(database, connection)
    except PackageError as exc:
        errors.append(str(exc))
    else:
        if legacy is not None:
            replaced = {row.species_key for row in current}
            remaining = [entry for entry in entries if species_key(entry['species_label']) not in replaced]
            if remaining or (not entries and not current):
                packages.append(legacy)
                profiles.extend({**entry, 'package_id': legacy['package_id']} for entry in remaining)
    by_id = {entry['id']: entry for entry in profiles}
    for entry in authored_entries(connection):
        original = by_id.get(entry['id'], {
            'package_id': None, 'species_label': '', 'description': '', 'aliases': [],
            'claims': [], 'sources': [], 'photos': [],
        })
        by_id[entry['id']] = {**original, **entry, 'photos': original['photos'] + entry['photos']}
    return packages, list(by_id.values()), ' '.join(dict.fromkeys(errors)) or None


def active_profile(database, connection, identifier):
    _, profiles, error = _catalog(database, connection)
    for profile in profiles:
        if profile['id'] == identifier:
            return profile
    if error:
        raise StaleSetting('An earlier encyclopedia entry is unavailable. Use a saved strain or check the reference library.')
    raise KeyError('Encyclopedia entry is unavailable in the current library.')


def reference_photo(database, package_id, photo_id):
    with database.engine.connect() as connection:
        try:
            installed = connection.execute(text(CURRENT_INSTALLATIONS + ' AND i.package_id=:id'),
                                           {'id': package_id}).first()
            if installed is not None:
                _, profiles = _read_installation(database, installed)
            else:
                legacy, profiles = read_legacy_package(database, connection)
                if legacy is None or legacy['package_id'] != package_id:
                    raise KeyError('Reference photo is unavailable.')
                replaced = set(connection.execute(text('SELECT DISTINCT species_key FROM reference_installation')).scalars())
                profiles = [entry for entry in profiles if species_key(entry['species_label']) not in replaced]
            for profile in profiles:
                for entry in profile['photos']:
                    if entry['id'] == photo_id:
                        photo = ReferencePhoto.model_validate(entry)
                        directory = database.root / 'reference/packages' / package_id
                        return _photo_bytes(directory, photo), photo.mime
        except (OSError, ValueError) as exc:
            raise KeyError('Reference photo is unavailable.') from exc
    raise KeyError('Reference photo is unavailable.')


def list_reference(database, query='', favorites_only=False):
    with database.engine.connect() as connection:
        packages, profiles, error = _catalog(database, connection)
        saved = {row['id']: dict(row) for row in connection.execute(text('SELECT i.id,i.cached_name AS name,b.favorite,b.note,b.revision FROM reference_identity i JOIN reference_bookmark b ON b.reference_id=i.id')).mappings()}
    alias_counts = {}
    for profile in profiles:
        for alias in set(a.casefold() for a in profile['aliases']):
            alias_counts[alias] = alias_counts.get(alias, 0)+1
    items = []
    for profile in profiles:
        bookmark = saved.pop(profile['id'], {'favorite': False, 'note': '', 'revision': 0})
        items.append({**profile, 'favorite': bool(bookmark['favorite']), 'note': bookmark['note'], 'bookmark_revision': bookmark['revision'], 'available': True,
                      'ambiguous_aliases': [a for a in profile['aliases'] if alias_counts[a.casefold()] > 1]})
    for identifier, bookmark in saved.items():
        items.append({'id': identifier, 'name': bookmark['name'], 'species_label': '', 'description': 'This entry is unavailable. Your saved note is retained.', 'aliases': [], 'claims': [], 'sources': [], 'photos': [], 'favorite': bool(bookmark['favorite']), 'note': bookmark['note'], 'bookmark_revision': bookmark['revision'], 'available': False, 'package_id': None, 'ambiguous_aliases': []})
    needle = query.strip().casefold()
    items = [item for item in items if (not favorites_only or item['favorite']) and needle in (' '.join([item['name'], item['species_label'], *item['aliases']])).casefold()]
    return {'package': packages[0] if len(packages) == 1 else None, 'packages': packages, 'error': error, 'items': sorted(items, key=lambda p: (p['name'].casefold(), p['id']))}


def save_bookmark(database, identifier, command):
    command = BookmarkUpdate.model_validate(command)
    with database.write() as connection:
        if connection.execute(text('SELECT id FROM reference_identity WHERE id=:id'), {'id': identifier}).first() is None:
            raise KeyError('Reference profile not found.')
        current = connection.execute(text('SELECT revision FROM reference_bookmark WHERE reference_id=:id'), {'id': identifier}).scalar_one_or_none() or 0
        if current != command.revision:
            raise StaleSetting('This reference note changed in another window. Your draft is kept; reload the saved profile before editing again.')
        now = stamp()
        connection.execute(text('INSERT INTO reference_bookmark(reference_id,favorite,note,revision,created_at,updated_at) VALUES(:id,:favorite,:note,:revision,:now,:now) ON CONFLICT(reference_id) DO UPDATE SET favorite=excluded.favorite,note=excluded.note,revision=excluded.revision,updated_at=excluded.updated_at'), {'id': identifier, 'favorite': command.favorite, 'note': command.note, 'revision': current+1, 'now': now})
    return {'favorite': command.favorite, 'note': command.note, 'revision': current+1}
