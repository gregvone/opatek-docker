import hashlib
import json
import sqlite3
import stat
import zipfile
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from opatek.persistence import backup as module
from opatek.persistence.backup import BackupError, create_backup, inspect_archive, restore_backup, recover_pending, digest
from opatek.persistence.database import Database, make_engine, migration_config


@pytest.fixture
def data(tmp_path):
    root = tmp_path / 'live'
    database = Database(root)
    database.initialize()
    database.set_setting('appearance','sidebar_collapsed',True,0)
    database.close()
    photo = root / 'media/originals/café.bin'
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b'original photo byte fixture')
    reference = root / 'reference/packages/test/credits.txt'
    reference.parent.mkdir(parents=True)
    reference.write_text('Reference license fixture',encoding='utf-8')
    archive = tmp_path / 'first.opatek.zip'
    preview = create_backup(root, archive)
    return root, archive, preview


def preference(root):
    with closing(sqlite3.connect(root / 'data/app.sqlite3')) as connection:
        return connection.execute('SELECT value_json,revision FROM setting').fetchone()


def change(root):
    database = Database(root)
    database.initialize()
    database.set_setting('appearance','sidebar_collapsed',False,1)
    database.close()
    (root / 'media/originals/café.bin').write_bytes(b'newer photo fixture')


def test_roundtrip_preserves_settings_originals_and_previous_generation(data):
    root, archive, preview = data
    assert preview['setting_count'] == 1 and preview['photo_count'] == 1
    change(root)
    result = restore_backup(root, archive, expected_sha256=preview['sha256'], confirmed=True)
    assert preference(root) == ('true',1)
    assert (root / 'media/originals/café.bin').read_bytes() == b'original photo byte fixture'
    assert (root / 'reference/packages/test/credits.txt').read_text() == 'Reference license fixture'
    assert preference(Path(result['previous_data'])) == ('false',2)
    assert (Path(result['previous_data']) / 'media/originals/café.bin').read_bytes() == b'newer photo fixture'
    assert inspect_archive(result['safety_backup'],root)['setting_count'] == 1
    assert not (root / module.MARKER).exists()


@pytest.mark.parametrize('limit', ['size', 'files', 'manifest'])
def test_valid_restore_preserves_current_workspace_over_archive_limit(data, tmp_path, monkeypatch, limit):
    root, archive, preview = data
    change(root)
    extra = root / 'media/originals/large-original.bin'
    payload = b'new workspace data' * 600
    extra.write_bytes(payload)
    if limit == 'size':
        monkeypatch.setattr(module, 'MAX_BYTES', archive.stat().st_size + 100)
    elif limit == 'files':
        monkeypatch.setattr(module, 'MAX_FILES', preview['file_count'])
    else:
        with zipfile.ZipFile(archive) as package:
            monkeypatch.setattr(module, 'MAX_MANIFEST_BYTES', package.getinfo('manifest.json').file_size + 5)

    with pytest.raises(module.BackupLimitError):
        create_backup(root, tmp_path / 'too-large.zip')
    with pytest.raises(BackupError, match='changed since'):
        restore_backup(root, archive, expected_sha256='0' * 64, confirmed=True)
    assert not list((root / '.restore').iterdir())

    result = restore_backup(root, archive, expected_sha256=preview['sha256'], confirmed=True)
    previous = Path(result['previous_data'])
    assert result['safety_backup'] == str(previous)
    assert preference(previous) == ('false', 2)
    assert (previous / extra.relative_to(root)).read_bytes() == payload
    assert preference(root) == ('true', 1)
    assert (root / 'media/originals/café.bin').read_bytes() == b'original photo byte fixture'
    assert (root / 'reference/packages/test/credits.txt').read_text(encoding='utf-8') == 'Reference license fixture'
    assert not extra.exists()
    assert not list(root.glob('backups/*.zip'))
    assert not list((root / '.restore').glob('restore-stage-*'))


def rewrite(source, destination, transform):
    with zipfile.ZipFile(source) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    transform(files)
    with zipfile.ZipFile(destination,'w') as archive:
        for name, content in files.items():
            archive.writestr(name,content)


@pytest.mark.parametrize('name',['../outside.txt','data/../app.sqlite3','C:/outside.txt','media/originals/CON.txt','media/originals/a\\b','media/originals/name.'])
def test_unsafe_archive_paths_rejected_before_live_change(data,tmp_path,name):
    root, archive, _ = data
    before = digest(root / 'data/app.sqlite3')
    invalid = tmp_path / 'unsafe.zip'
    rewrite(archive,invalid,lambda files: files.update({name:b'unsafe'}))
    with pytest.raises(BackupError):
        inspect_archive(invalid,root)
    assert digest(root / 'data/app.sqlite3') == before
    assert not (tmp_path / 'outside.txt').exists()


def test_checksum_corruption_and_changed_preview_are_rejected(data,tmp_path):
    root, archive, preview = data
    bad = tmp_path / 'bad.zip'
    rewrite(archive,bad,lambda files: files.update({'media/originals/café.bin':b'changed bytes'}))
    with pytest.raises(BackupError):
        inspect_archive(bad,root)
    with pytest.raises(BackupError,match='changed since'):
        restore_backup(root,archive,expected_sha256='0'*64,confirmed=True)
    with pytest.raises(BackupError,match='confirmation'):
        restore_backup(root,archive,expected_sha256=preview['sha256'])
    assert preference(root) == ('true',1)


def test_symlinks_duplicates_and_bomb_rejected(data,tmp_path):
    root, archive, _ = data
    linked = tmp_path / 'link.zip'
    rewrite(archive,linked,lambda files: None)
    with zipfile.ZipFile(linked,'a') as output:
        item = zipfile.ZipInfo('media/originals/link')
        item.create_system=3
        item.external_attr=(stat.S_IFLNK | 0o777)<<16
        output.writestr(item,'outside')
    with pytest.raises(BackupError):
        inspect_archive(linked,root)
    duplicate=tmp_path/'duplicate.zip'
    rewrite(archive,duplicate,lambda files: files.update({'DATA/APP.SQLITE3':files['data/app.sqlite3']}))
    with pytest.raises(BackupError,match='case-conflicting'):
        inspect_archive(duplicate,root)
    bomb=tmp_path/'bomb.zip'
    rewrite(archive,bomb,lambda files: None)
    with zipfile.ZipFile(bomb,'a',compression=zipfile.ZIP_DEFLATED) as output:
        output.writestr('media/originals/zeros',b'0'*(1024*1024))
    with pytest.raises(BackupError,match='compressed'):
        inspect_archive(bomb,root)


def test_future_schema_and_corrupt_database_rejected(data,tmp_path):
    root, archive, _ = data
    database = tmp_path / 'future.sqlite3'
    with zipfile.ZipFile(archive) as package:
        database.write_bytes(package.read('data/app.sqlite3'))
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("UPDATE alembic_version SET version_num='future'")
    bad = tmp_path/'future.zip'
    def modify(files):
        files['data/app.sqlite3']=database.read_bytes()
        manifest=json.loads(files['manifest.json'])
        manifest['schema_revision']='future'
        manifest['files']['data/app.sqlite3']={'bytes':len(files['data/app.sqlite3']),'sha256':digest(database)}
        files['manifest.json']=json.dumps(manifest).encode()
    rewrite(archive,bad,modify)
    with pytest.raises(BackupError,match='future'):
        inspect_archive(bad,root)
    database.write_bytes(b'not a database')
    corrupt=tmp_path/'corrupt.zip'
    rewrite(archive,corrupt,modify)
    with pytest.raises(BackupError,match='database'):
        inspect_archive(corrupt,root)


class PowerLoss(BaseException):
    pass


@pytest.mark.parametrize('step',['prepared','old-data','new-data','old-media','new-media','old-reference','new-reference','committed'])
def test_interrupted_restore_recovers_idempotently(data,step):
    root, archive, preview=data
    change(root)
    def interrupt(current):
        if current == step:
            raise PowerLoss()
    with pytest.raises(PowerLoss):
        restore_backup(root,archive,expected_sha256=preview['sha256'],confirmed=True,checkpoint=interrupt)
    assert (root/module.MARKER).exists()
    assert recover_pending(root) == ('committed' if step=='committed' else 'rolled_back')
    assert recover_pending(root) is None
    assert preference(root) == (('true',1) if step=='committed' else ('false',2))
    assert (root/'media/originals/café.bin').read_bytes() == (b'original photo byte fixture' if step=='committed' else b'newer photo fixture')
    assert len(list((root/'backups').glob('before-restore-*.zip'))) == 1


def test_interrupted_restore_without_archive_rolls_back_current_folders(data, monkeypatch):
    root, archive, preview = data
    change(root)
    extra = root / 'media/originals/oversized.bin'
    extra.write_bytes(b'oversized workspace')
    monkeypatch.setattr(module, 'MAX_FILES', preview['file_count'])

    def interrupt(step):
        if step == 'new-media':
            raise PowerLoss()

    with pytest.raises(PowerLoss):
        restore_backup(root, archive, expected_sha256=preview['sha256'], confirmed=True, checkpoint=interrupt)
    assert recover_pending(root) == 'rolled_back'
    assert recover_pending(root) is None
    assert preference(root) == ('false', 2)
    assert extra.read_bytes() == b'oversized workspace'
    assert not list(root.glob('backups/*.zip'))


def test_failed_safety_backup_and_write_leave_live_data_untouched(data,tmp_path,monkeypatch):
    root, archive, preview=data
    before=digest(root/'data/app.sqlite3')
    def full(*_args,**_kwargs):
        raise OSError('Injected disk full')
    monkeypatch.setattr(module,'create_backup',full)
    with pytest.raises(OSError,match='disk full'):
        restore_backup(root,archive,expected_sha256=preview['sha256'],confirmed=True)
    assert digest(root/'data/app.sqlite3') == before
    assert not (root/module.MARKER).exists()
    monkeypatch.undo()
    with pytest.raises(BackupError,match='already exists'):
        create_backup(root,archive)
    monkeypatch.setattr(zipfile.ZipFile,'write',full)
    destination=tmp_path/'never-completed.zip'
    with pytest.raises(OSError):
        create_backup(root,destination)
    assert not destination.exists()
    assert digest(root/'data/app.sqlite3') == before


def test_older_backup_migrates_only_staged_copy(tmp_path):
    old=tmp_path/'old'
    (old/'data').mkdir(parents=True)
    engine=make_engine(old/'data/app.sqlite3')
    with engine.begin() as connection:
        command.upgrade(migration_config(connection),'0001_foundation')
        connection.exec_driver_sql("INSERT INTO setting(namespace,key,value_json) VALUES('appearance','sidebar_collapsed','true')")
    engine.dispose()
    archive=tmp_path/'old.zip'
    preview=create_backup(old,archive)
    assert preview['schema_revision']=='0001_foundation'
    live=tmp_path/'live'
    db=Database(live); db.initialize(); db.close()
    result=restore_backup(live,archive,expected_sha256=preview['sha256'],confirmed=True)
    assert result['schema_revision']==ScriptDirectory.from_config(migration_config(None)).get_current_head()
    assert preference(live)==('true',1)
    assert inspect_archive(archive,live)['schema_revision']=='0001_foundation'


def test_corrupt_current_database_is_preserved_before_valid_restore(data):
    root, archive, preview=data
    (root/'data/app.sqlite3').write_bytes(b'corrupted current database fixture')
    result=restore_backup(root,archive,expected_sha256=preview['sha256'],confirmed=True)
    assert preference(root)==('true',1)
    assert result['safety_backup'].endswith('.rescue.zip')
    with zipfile.ZipFile(result['safety_backup']) as rescue:
        assert rescue.read('data/app.sqlite3')==b'corrupted current database fixture'
    assert (Path(result['previous_data'])/'data/app.sqlite3').read_bytes()==b'corrupted current database fixture'
    with pytest.raises(BackupError,match='Unsupported backup format'):
        inspect_archive(result['safety_backup'],root)


def test_docker_startup_recovers_interrupted_restore_before_readiness(data):
    from opatek.persistence.backup import recover_pending
    root,archive,preview=data
    change(root)
    def interrupt(step):
        if step=='new-data':
            raise PowerLoss()
    with pytest.raises(PowerLoss):
        restore_backup(root,archive,expected_sha256=preview['sha256'],confirmed=True,checkpoint=interrupt)
    recover_pending(root)
    db=Database(root); db.initialize(); db.close()
    assert preference(root)==('false',2)
    assert not (root/module.MARKER).exists()
