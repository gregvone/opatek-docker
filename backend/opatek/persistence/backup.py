"""Versioned backup archives and recoverable offline restore.

Call mutations only with the server stopped and DataLock held. Archive input is
untrusted: never use extractall or execute archive content.
"""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import uuid
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from alembic.script import ScriptDirectory
from opatek.persistence.database import Database, migration_config

MAX_BYTES = 2 * 1024 ** 3
MAX_FILES = 20000
MAX_MANIFEST_BYTES = 1024 ** 2
PARTS = ('data', 'media', 'reference')
MARKER = 'restore-pending.json'


class BackupError(ValueError):
    pass


class BackupLimitError(BackupError):
    pass


def digest(path):
    hasher = hashlib.sha256()
    with Path(path).open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            hasher.update(chunk)
    return hasher.hexdigest()


class OriginalPhotoError(BackupError):
    pass


PHOTO_SUFFIX = {'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp',
                'image/heic': 'heic', 'image/heif': 'heif'}


def culture_original_name(photo_id, mime):
    try:
        return f'media/originals/{uuid.UUID(photo_id)}.{PHOTO_SUFFIX[mime]}'
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise BackupError('Invalid original photo identity.') from exc


def no_link(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
        raise BackupError('Links and junctions are not supported in backup data.')


def safe_name(name):
    if not isinstance(name, str) or not name or len(name) > 240 or '\\' in name:
        raise BackupError('Unsafe archive filename.')
    parts = name.split('/')
    for part in parts:
        if (not part or part in ('.', '..') or part.endswith((' ', '.')) or
            any(ord(char) < 32 or char in ':<>"|?*' for char in part) or
            re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', part)):
            raise BackupError('Unsafe archive filename.')
    if name != 'data/app.sqlite3' and not name.startswith(('media/originals/', 'reference/packages/')):
        raise BackupError('Unexpected archive content.')
    return PurePosixPath(name)


def files_under(base):
    if not base.exists():
        return
    no_link(base)
    for directory, dirs, files in os.walk(base, followlinks=False):
        for name in dirs + files:
            no_link(Path(directory) / name)
        for name in files:
            path = Path(directory) / name
            if not path.is_file():
                raise BackupError('Only regular data files can be backed up.')
            yield path


def db_info(path, members=None):
    no_link(path)
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as connection:
            connection.execute('PRAGMA trusted_schema=OFF')
            # Bound expensive checks on deliberately malformed databases.
            steps = [0]
            def limit():
                steps[0] += 1
                return int(steps[0] > 100000)
            connection.set_progress_handler(limit, 1000)
            if connection.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise BackupError('Database integrity check failed.')
            if connection.execute('PRAGMA foreign_key_check').fetchall():
                raise BackupError('Database relationships are invalid.')
            revisions = connection.execute('SELECT version_num FROM alembic_version').fetchall()
            known = {item.revision for item in ScriptDirectory.from_config(migration_config(None)).walk_revisions()}
            if len(revisions) != 1 or revisions[0][0] not in known:
                raise BackupError('Unsupported or future database schema.')
            if connection.execute('SELECT count(*) FROM app_metadata WHERE id=1').fetchone()[0] != 1:
                raise BackupError('Missing application metadata.')
            if members is not None and connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='culture_photo'"
            ).fetchone():
                for photo_id, mime, checksum, size in connection.execute(
                    'SELECT id, COALESCE(original_mime,mime), sha256, size_bytes FROM culture_photo'
                ):
                    member = members.get(culture_original_name(photo_id, mime))
                    if member is None or member['sha256'] != checksum or member['bytes'] != size:
                        raise OriginalPhotoError('A lab photo original is missing or does not match its saved record.')
            return {'schema_revision': revisions[0][0],
                    'record_count': connection.execute('SELECT count(*) FROM record').fetchone()[0],
                    'setting_count': connection.execute('SELECT count(*) FROM setting').fetchone()[0]}
    except sqlite3.Error as exc:
        raise BackupError('Backup database could not be validated.') from exc


def workspace(root):
    root = Path(root).resolve()
    base = root / '.restore'
    if base.exists():
        no_link(base)
    base.mkdir(parents=True, exist_ok=True)
    return base


def _extract(archive, target):
    """Validate before writing; return a preview derived from extracted bytes."""
    archive = Path(archive).resolve()
    if archive.stat().st_size > MAX_BYTES:
        raise BackupLimitError('Backup exceeds the 2 GiB size limit.')
    before = digest(archive)
    try:
        with zipfile.ZipFile(archive) as package:
            entries = package.infolist()
            if len(entries) > MAX_FILES + 1:
                raise BackupLimitError('Backup exceeds the 20,000-file limit.')
            if len(entries) < 2:
                raise BackupError('Unexpected number of archive members.')
            names = [entry.filename for entry in entries]
            if len({name.casefold() for name in names}) != len(names):
                raise BackupError('Duplicate or case-conflicting archive names.')
            manifest_entry = package.getinfo('manifest.json')
            if manifest_entry.file_size > MAX_MANIFEST_BYTES:
                raise BackupLimitError('Backup manifest is too large.')
            total = 0
            for entry in entries:
                total += entry.file_size
                if (entry.is_dir() or entry.flag_bits & 1 or stat.S_ISLNK(entry.external_attr >> 16) or
                    entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) or
                    entry.file_size > MAX_BYTES or entry.file_size > max(entry.compress_size, 1) * 200):
                    raise BackupError('Unsupported, linked, encrypted or excessively compressed archive member.')
                if entry.filename != 'manifest.json':
                    safe_name(entry.filename)
            if total > MAX_BYTES:
                raise BackupLimitError('Expanded backup exceeds the 2 GiB limit.')
            manifest = json.loads(package.read('manifest.json'))
            if not isinstance(manifest, dict) or manifest.get('application') != 'Opa TEK' or type(manifest.get('format')) is not int or manifest.get('format') != 1:
                raise BackupError('Unsupported backup format.')
            members = manifest.get('files')
            if not isinstance(members, dict) or set(members) != set(names) - {'manifest.json'} or 'data/app.sqlite3' not in members:
                raise BackupError('Manifest does not match the archive contents.')
            for entry in entries:
                if entry.filename == 'manifest.json':
                    continue
                info = members[entry.filename]
                if not isinstance(info, dict) or info.get('bytes') != entry.file_size or not re.fullmatch('[0-9a-f]{64}', str(info.get('sha256', ''))):
                    raise BackupError('Invalid file manifest.')
                destination = target.joinpath(*safe_name(entry.filename).parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                with package.open(entry) as source, destination.open('xb') as output:
                    shutil.copyfileobj(source, output, 1024 * 1024)
                if digest(destination) != info['sha256']:
                    raise BackupError('Backup checksum mismatch.')
            actual = db_info(target / 'data/app.sqlite3', members)
            if any(manifest.get(key) != value for key, value in actual.items()):
                raise BackupError('Manifest database summary does not match the data.')
            created = manifest.get('created_at')
            if not isinstance(created, str) or datetime.fromisoformat(created).tzinfo is None:
                raise BackupError('Invalid backup date.')
        if digest(archive) != before:
            raise BackupError('Backup changed during validation; select it again.')
        return {**actual, 'created_at': created, 'file_count': len(members), 'bytes': total,
                'sha256': before, 'photo_count': sum(name.startswith('media/originals/') for name in members)}
    except (zipfile.BadZipFile, KeyError, json.JSONDecodeError, TypeError, OverflowError) as exc:
        raise BackupError('Invalid or incomplete backup archive.') from exc


def inspect_archive(archive, root):
    base = workspace(root)
    with tempfile.TemporaryDirectory(prefix='preview-', dir=base) as temporary:
        target = Path(temporary)
        assert target.resolve().is_relative_to(base.resolve())
        return _extract(archive, target)


def _deleted_originals(connection):
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return {culture_original_name(photo_id, mime)
            for table in ('deleted_photo', 'pending_material_media') if table in tables
            for photo_id, mime in connection.execute(f'SELECT id, mime FROM {table}')}


def create_backup(root, destination):
    """Server must be stopped and data-folder lock held for all file capture."""
    root, destination = Path(root).resolve(), Path(destination).resolve()
    if destination.exists():
        raise BackupError('That backup filename already exists. Choose a new filename.')
    if any(destination.is_relative_to(root / part) for part in (*PARTS, '.restore')):
        raise BackupError('Choose a backup location outside the active data/media/reference folders.')
    if (root / MARKER).exists():
        raise BackupError('Finish interrupted restore recovery before making a backup.')
    for relative in (*PARTS, 'media/originals', 'reference/packages'):
        if (root / relative).exists():
            no_link(root / relative)
    source_db = root / 'data/app.sqlite3'
    db_info(source_db)
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + '.' + uuid.uuid4().hex + '.partial')
    with tempfile.TemporaryDirectory(prefix='snapshot-', dir=workspace(root)) as temporary:
        stage = Path(temporary)
        assert stage.resolve().is_relative_to(workspace(root).resolve())
        snapshot = stage / 'app.sqlite3'
        with closing(sqlite3.connect(source_db.as_uri() + '?mode=ro', uri=True)) as source:
            with closing(sqlite3.connect(snapshot)) as target:
                source.backup(target)
                deleted_originals = _deleted_originals(target)
        sources = {'data/app.sqlite3': snapshot}
        for relative in ('media/originals', 'reference/packages'):
            for file in files_under(root / relative):
                name = file.relative_to(root).as_posix()
                safe_name(name)
                if name not in deleted_originals:
                    sources[name] = file
        if len(sources) > MAX_FILES or sum(file.stat().st_size for file in sources.values()) > MAX_BYTES:
            raise BackupLimitError('Backup exceeds the 2 GiB or 20,000-file limit.')
        members = {name: {'bytes': file.stat().st_size, 'sha256': digest(file)}
                   for name, file in sources.items()}
        summary = db_info(snapshot, members)
        manifest = {'application': 'Opa TEK', 'format': 1, 'created_at': datetime.now(timezone.utc).isoformat(),
                    **summary, 'files': members, 'excluded': ['thumbnails', 'logs', 'locks', 'runtime secrets', 'older backups']}
        manifest_bytes = json.dumps(manifest, ensure_ascii=False).encode('utf-8')
        if len(manifest_bytes) > MAX_MANIFEST_BYTES:
            raise BackupLimitError('Backup manifest is too large.')
        output = partial.open('xb')
        try:
            with output:
                with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_STORED) as package:
                    for name, file in sources.items():
                        package.write(file, name)
                    package.writestr('manifest.json', manifest_bytes)
                output.flush()
                os.fsync(output.fileno())
            preview = inspect_archive(partial, root)
            # On Linux a hard link publishes the archive atomically and fails if it exists.
            # Windows rename also refuses an existing destination and supports local verification.
            if os.name == 'nt':
                partial.rename(destination)
            else:
                os.link(partial, destination)
        finally:
            partial.unlink(missing_ok=True)
    return {**preview, 'path': str(destination)}


def _rescue_current(root, destination):
    """Byte-verified preservation of unreadable data; never imported as a backup."""
    sources = {}
    for part in PARTS:
        if (root / part).exists():
            no_link(root / part)
    for relative in ('data', 'media/originals', 'reference/packages'):
        for file in files_under(root / relative):
            sources[file.relative_to(root).as_posix()] = file
    source_db = sources.get('data/app.sqlite3')
    if source_db is not None:
        try:
            with closing(sqlite3.connect(source_db.as_uri() + '?mode=ro', uri=True)) as connection:
                connection.execute('PRAGMA trusted_schema=OFF')
                excluded = _deleted_originals(connection)
        except (sqlite3.Error, BackupError):
            # Rescue cannot identify deleted originals if their metadata is unreadable.
            excluded = set()
        for name in excluded:
            sources.pop(name, None)
    if len(sources) > MAX_FILES or sum(file.stat().st_size for file in sources.values()) > MAX_BYTES:
        raise BackupLimitError('Current data exceeds the rescue archive limits.')
    if not sources:
        raise BackupError('No current data files were available to preserve.')
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix('.partial')
    manifest = {'application': 'Opa TEK', 'format': 'rescue-1',
                'purpose': 'Unreadable current data; manual recovery only', 'files': {}}
    with zipfile.ZipFile(partial, 'x', compression=zipfile.ZIP_STORED) as package:
        for name, file in sources.items():
            manifest['files'][name] = {'bytes': file.stat().st_size, 'sha256': digest(file)}
            package.write(file, name)
        package.writestr('manifest.json', json.dumps(manifest))
    with partial.open('r+b') as file:
        os.fsync(file.fileno())
    with zipfile.ZipFile(partial) as package:
        for name, item in manifest['files'].items():
            with package.open(name) as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != item['sha256']:
                    raise BackupError('Current-data safety copy failed verification.')
    partial.rename(destination)
    return destination


def _save_journal(root, value):
    temporary = root / (MARKER + '.tmp')
    with temporary.open('w', encoding='utf-8') as output:
        json.dump(value, output)
        output.flush()
        os.fsync(output.fileno())
    os.replace(temporary, root / MARKER)


def recover_pending(root):
    """Idempotently roll back any swap not durably marked committed."""
    root = Path(root).resolve()
    marker = root / MARKER
    if not marker.exists():
        return None
    no_link(marker)
    try:
        state = json.loads(marker.read_text(encoding='utf-8'))
        if (not isinstance(state, dict) or state.get('format') != 1 or not re.fullmatch('[0-9a-f]{32}', state.get('id', '')) or
            state.get('phase') not in ('prepared', 'committed') or
            set(state.get('original', {})) != set(PARTS) or
            any(type(value) is not bool for value in state['original'].values())):
            raise BackupError('Invalid restore journal; preserve the data folder for recovery.')
        generation = workspace(root) / state['id']
        no_link(generation)
        if state['phase'] == 'prepared':
            for part in PARTS:
                live, old = root / part, generation / 'old' / part
                if old.exists():
                    no_link(old)
                    if live.exists():
                        no_link(live)
                        live.rename(generation / ('interrupted-' + part + '-' + uuid.uuid4().hex))
                    old.rename(live)
                elif not state['original'][part] and live.exists():
                    no_link(live)
                    live.rename(generation / ('interrupted-' + part + '-' + uuid.uuid4().hex))
                elif state['original'][part] and not live.exists():
                    raise BackupError('Recovery data is missing; normal startup is blocked.')
            result = 'rolled_back'
        else:
            db_info(root / 'data/app.sqlite3')
            result = 'committed'
        marker.unlink()
        return result
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise BackupError('Interrupted restore needs manual recovery; preserve all data folders.') from exc


def _stage_restore(archive, target, expected_sha256):
    preview = _extract(archive, target)
    if preview['sha256'] != expected_sha256:
        raise BackupError('Backup changed since the preview. Review it again before restoring.')
    # Upgrade/verify only the staged copy; the live database is still untouched.
    staged = Database(target)
    try:
        staged.initialize()
        # A restored backup must never reactivate a previously revoked phone.
        with staged.write() as connection:
            connection.exec_driver_sql("UPDATE phone_device SET revoked_at = datetime('now') WHERE revoked_at IS NULL")
        return staged.summary()
    finally:
        staged.close()


def _generation_hashes(root):
    return {file.relative_to(root).as_posix(): digest(file)
            for part in PARTS for file in files_under(root / part)}


def _safety_archive(root, identifier):
    try:
        db_info(root / 'data/app.sqlite3')
    except (BackupError, FileNotFoundError):
        return _rescue_archive(root, identifier)
    safety = root / 'backups' / f'before-restore-{identifier}.opatek.zip'
    try:
        create_backup(root, safety)
    except BackupLimitError:
        return None
    except OriginalPhotoError:
        return _rescue_archive(root, identifier)
    return safety


def _rescue_archive(root, identifier):
    try:
        return _rescue_current(root, root / 'backups' / f'before-restore-{identifier}.rescue.zip')
    except BackupLimitError:
        return None


def restore_backup(root, archive, *, expected_sha256, confirmed=False, checkpoint=lambda _step: None):
    if confirmed is not True:
        raise BackupError('Restore requires explicit confirmation of the validated preview.')
    root = Path(root).resolve()
    recover_pending(root)
    identifier = uuid.uuid4().hex
    base = workspace(root)
    generation = base / identifier
    new = generation / 'new'
    old = generation / 'old'
    with tempfile.TemporaryDirectory(prefix='restore-stage-', dir=base) as temporary:
        target = Path(temporary) / 'new'
        target.mkdir()
        restored_summary = _stage_restore(archive, target, expected_sha256)
        expected_files = _generation_hashes(target)
        safety = _safety_archive(root, identifier)
        original = {part: (root / part).exists() for part in PARTS}
        for part, present in original.items():
            if present:
                no_link(root / part)
        previous_files = _generation_hashes(root) if safety is None else None
        old.mkdir(parents=True)
        target.rename(new)
    state = {'format': 1, 'id': identifier, 'phase': 'prepared', 'original': original}
    _save_journal(root, state)
    checkpoint('prepared')
    try:
        for part in PARTS:
            live = root / part
            if live.exists():
                live.rename(old / part)
            checkpoint('old-' + part)
            replacement = new / part
            if replacement.exists():
                replacement.rename(live)
            checkpoint('new-' + part)
        if _generation_hashes(root) != expected_files:
            raise BackupError('Restored files did not match the staged files.')
        if previous_files is not None and (
            _generation_hashes(old) != previous_files or
            any((old / part).exists() != present for part, present in original.items())
        ):
            raise BackupError('Previous data did not match the recovery folder.')
        actual = db_info(root / 'data/app.sqlite3')
        if actual['record_count'] != restored_summary['record_count']:
            raise BackupError('Restored record count did not match the staged database.')
        state['phase'] = 'committed'
        _save_journal(root, state)
        checkpoint('committed')
        (root / MARKER).unlink()
        return {'safety_backup': str(safety or old), 'previous_data': str(old), **actual}
    except Exception:
        recover_pending(root)
        raise
