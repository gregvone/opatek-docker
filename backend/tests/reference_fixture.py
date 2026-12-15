"""Synthetic content only; never shipped to personal data or the Windows bundle."""
import hashlib
import json
import sqlite3
from contextlib import closing
from uuid import UUID, uuid4

from PIL import Image
from sqlalchemy import text

from opatek.persistence.backup import no_link
from opatek.reference.library import PackageError, read_package

PROFILE_A = '11111111-2222-4333-8444-555555555551'
PROFILE_B = '11111111-2222-4333-8444-555555555552'
PHOTO_A = '11111111-2222-4333-8444-555555555561'


def make_package(root, ids=(PROFILE_A, PROFILE_B), *, with_photo=False):
    identifier = str(uuid4())
    directory = root / 'reference/packages' / identifier
    directory.mkdir(parents=True)
    database = directory / 'reference.sqlite3'
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute('CREATE TABLE profile(id TEXT PRIMARY KEY,document_json TEXT NOT NULL)')
        for profile_id in ids:
            profile = {'id': profile_id, 'name': 'Synthetic reference ' + ('A' if profile_id == PROFILE_A else 'B'), 'species_label': 'Synthetic species label (not factual)',
                       'description': 'Synthetic fixture only. No biological or historical claims.', 'aliases': ['Shared synthetic alias'],
                       'claims': [{'text': 'Synthetic unverified statement.', 'evidence': 'unverified', 'source_ids': []}],
                       'sources': [{'id': 'unknown', 'title': 'Synthetic source with unknown author/date', 'author': None, 'url': None, 'published_on': None}]}
            if with_photo and profile_id == PROFILE_A:
                photos = directory / 'photos'
                photos.mkdir()
                image = photos / (PHOTO_A + '.png')
                Image.new('RGB', (48, 24), 'green').save(image)
                profile['species_label'] = 'P. cubensis'
                profile['photos'] = [{
                    'id': PHOTO_A, 'mime': 'image/png', 'sha256': hashlib.sha256(image.read_bytes()).hexdigest(),
                    'caption': 'Synthetic test image', 'credit': 'Synthetic fixture', 'license': 'Test fixture only',
                }]
            connection.execute('INSERT INTO profile VALUES(?,?)', (profile_id, json.dumps(profile)))
    manifest = {'format_version': 2 if with_photo else 1, 'package_id': identifier, 'content_version': 'synthetic-test-1', 'content_kind': 'educational', 'profile_count': len(ids), 'synthetic_fixture': True, 'database_sha256': hashlib.sha256(database.read_bytes()).hexdigest()}
    (directory / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    return identifier, directory


def activate_package(database, package_id, *, allow_synthetic=False):
    """Prepare an already-existing legacy package in an isolated test workspace."""
    package_id = str(UUID(str(package_id)))
    base = database.root / 'reference' / 'packages'
    for path in (database.root / 'reference', base):
        no_link(path)
    manifest, profiles, checksum = read_package(base / package_id)
    if manifest['synthetic_fixture'] and not allow_synthetic:
        raise PackageError('Synthetic packages are restricted to isolated verification.')
    with database.write() as connection:
        cache_profiles(connection, profiles)
        connection.execute(text('INSERT INTO reference_package(id,package_id,manifest_hash) VALUES(1,:id,:hash) ON CONFLICT(id) DO UPDATE SET package_id=excluded.package_id,manifest_hash=excluded.manifest_hash'), {'id': package_id, 'hash': checksum})


def cache_profiles(connection, profiles):
    if not profiles:
        return
    connection.execute(text("""
        INSERT INTO reference_identity (id, cached_name, content_kind)
        VALUES (:id, :name, 'educational') ON CONFLICT(id) DO UPDATE SET cached_name=excluded.cached_name
    """), [{'id': profile['id'], 'name': profile['name']} for profile in profiles])
