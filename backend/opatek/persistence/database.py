import json
import os
import sqlite3
import sys
import threading
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, text, URL

from opatek.services.material_alerts import validate_thresholds
from opatek.services.culture_preferences import CULTURE_TABS, CulturePreferences
from opatek.services.reminder_preferences import Override, Policy

RESOURCE_ROOT = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[3]))
MIGRATIONS = RESOURCE_ROOT / 'backend' / 'migrations'


class StorageUnavailable(RuntimeError):
    pass


class StaleSetting(ValueError):
    pass


def make_engine(path):
    engine = create_engine(URL.create('sqlite', database=str(path)), hide_parameters=True)

    @event.listens_for(engine, 'connect')
    def configure(dbapi, _record):
        dbapi.isolation_level = None
        cursor = dbapi.cursor()
        cursor.execute('PRAGMA foreign_keys=ON')
        cursor.execute('PRAGMA busy_timeout=5000')
        if cursor.execute('PRAGMA foreign_keys').fetchone()[0] != 1:
            raise StorageUnavailable('Foreign key enforcement could not be enabled.')
        cursor.close()

    @event.listens_for(engine, 'begin')
    def begin(connection):
        mode = connection.get_execution_options().get('sqlite_begin_mode', 'DEFERRED')
        if mode not in ('DEFERRED', 'IMMEDIATE'):
            raise ValueError('Invalid transaction mode')
        connection.exec_driver_sql('BEGIN ' + mode)

    return engine


def migration_config(connection, directory=MIGRATIONS):
    config = Config()
    config.set_main_option('script_location', str(directory).replace('%', '%%'))
    config.attributes['connection'] = connection
    return config


def validate(connection):
    if connection.exec_driver_sql('PRAGMA integrity_check').scalars().all() != ['ok']:
        raise StorageUnavailable('Database integrity check failed.')
    if connection.exec_driver_sql('PRAGMA foreign_key_check').all():
        raise StorageUnavailable('Database relationship check failed.')


class Database:
    """Initialize only while holding the launcher's data-folder lock."""
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.path = self.root / 'data' / 'app.sqlite3'
        self.marker = self.root / 'data' / 'upgrade-pending.json'
        self.engine = None
        self.ready = False
        self._condition = threading.Condition()
        self._maintenance = False
        self._active_writes = 0
        self._active_mutation_requests = 0
        self.revision = None

    def initialize(self):
        if self.ready:
            return
        if self.marker.exists():
            raise StorageUnavailable(f'A previous database upgrade needs recovery. Preserve {self.marker} and the safety copy; normal startup is blocked.')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = make_engine(self.path)
        try:
            with self.engine.connect() as connection:
                validate(connection)
                mode = connection.exec_driver_sql('PRAGMA journal_mode').scalar_one()
                if mode != 'delete':
                    raise StorageUnavailable('This release requires rollback-journal storage; do not convert an existing database automatically.')
                tables = set(connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").scalars())
                current = None
                if 'alembic_version' in tables:
                    versions = connection.exec_driver_sql('SELECT version_num FROM alembic_version').scalars().all()
                    if len(versions) != 1:
                        raise StorageUnavailable('Database migration history is invalid.')
                    current = versions[0]
                elif tables:
                    raise StorageUnavailable('Unrecognized existing database; it will not be modified.')
                scripts = ScriptDirectory.from_config(migration_config(connection))
                head = scripts.get_current_head()
                known = {revision.revision for revision in scripts.walk_revisions()}
                if current is not None and current not in known:
                    raise StorageUnavailable('This database belongs to an unsupported or newer application version.')
            if current != head:
                backup = self._safety_copy() if current is not None else None
                with self.marker.open('x', encoding='utf-8') as marker:
                    json.dump({'from_revision': current, 'to_revision': head,
                               'safety_copy': str(backup) if backup else None}, marker)
                    marker.flush()
                    os.fsync(marker.fileno())
                # Explicit SQLite transaction covers both DDL and Alembic's revision stamp.
                with self.engine.connect().execution_options(sqlite_begin_mode='IMMEDIATE') as connection:
                    with connection.begin():
                        command.upgrade(migration_config(connection), 'head')
                        validate(connection)
                with self.engine.connect() as connection:
                    if connection.exec_driver_sql('SELECT version_num FROM alembic_version').scalar_one() != head:
                        raise StorageUnavailable('Database version verification failed.')
                self.marker.unlink()
            self.revision = head
            self.ready = True
        except Exception as exc:
            self.ready = False
            self.engine.dispose()
            if isinstance(exc, StorageUnavailable):
                raise
            raise StorageUnavailable('Database initialization failed. Normal writes are blocked; preserve the database and upgrade marker for recovery.') from exc

    def _safety_copy(self):
        directory = self.root / 'backups' / 'upgrades'
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / (str(uuid.uuid4()) + '.sqlite3')
        with closing(sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True)) as source, source:
            with closing(sqlite3.connect(target)) as destination, destination:
                source.backup(destination)
                if destination.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                    raise StorageUnavailable('Pre-upgrade safety copy failed verification.')
                if destination.execute('PRAGMA foreign_key_check').fetchall():
                    raise StorageUnavailable('Pre-upgrade safety copy contains invalid relationships.')
        return target

    @contextmanager
    def write(self):
        with self._condition:
            if not self.ready or self._maintenance or self.marker.exists():
                raise StorageUnavailable('Database is unavailable or undergoing maintenance; retry later.')
            self._active_writes += 1
        try:
            with self.engine.connect().execution_options(sqlite_begin_mode='IMMEDIATE') as connection:
                with connection.begin():
                    yield connection
        finally:
            with self._condition:
                self._active_writes -= 1
                self._condition.notify_all()

    @contextmanager
    def maintenance(self):
        with self._condition:
            if self._maintenance:
                raise StorageUnavailable('Maintenance is already running.')
            self._maintenance = True
            while self._active_writes or self._active_mutation_requests:
                self._condition.wait()
        try:
            yield
        finally:
            with self._condition:
                self._maintenance = False

    def enter_mutation_request(self):
        with self._condition:
            if not self.ready or self._maintenance or self.marker.exists():
                raise StorageUnavailable('Database is unavailable or undergoing maintenance; retry later.')
            self._active_mutation_requests += 1

    def leave_mutation_request(self):
        with self._condition:
            self._active_mutation_requests -= 1
            self._condition.notify_all()

    @property
    def maintenance_active(self):
        with self._condition:
            return self._maintenance

    def summary(self):
        if not self.ready:
            raise StorageUnavailable('Database is not ready.')
        with self.engine.connect() as connection:
            count = connection.exec_driver_sql('SELECT count(*) FROM record').scalar_one()
        return {'status': 'ready', 'schema_revision': self.revision, 'record_count': count}

    def get_setting(self, namespace, key, default=None):
        self._validate_key(namespace, key)
        if not self.ready:
            raise StorageUnavailable('Database is not ready.')
        with self.engine.connect() as connection:
            row = connection.execute(text('SELECT value_json, revision FROM setting WHERE namespace=:ns AND key=:key'), {'ns': namespace, 'key': key}).first()
        return (json.loads(row[0]), row[1]) if row else (default, 0)

    @staticmethod
    def _validate_key(namespace, key):
        if (namespace, key) in (('appearance', 'sidebar_collapsed'), ('reminders', 'observations'),
                                ('material_alerts', 'defaults'), ('labels', 'active_stock'),
                                ('labels', 'confirmed_address')):
            return
        if namespace in {'reminder_override', 'material_alert_override'} and str(uuid.UUID(key)) == key:
            return
        if namespace != 'culture_library' or key not in CULTURE_TABS:
            raise ValueError('Unknown setting; add a validated setting contract first.')

    def set_setting(self, namespace, key, value, expected_revision):
        self._validate_key(namespace, key)
        if namespace == 'culture_library':
            value = CulturePreferences.model_validate(value).model_dump()
        elif namespace == 'reminders':
            value = Policy.model_validate(value).model_dump()
        elif namespace == 'reminder_override':
            value = Override.model_validate(value).model_dump()
        elif namespace in {'material_alerts', 'material_alert_override'}:
            value = validate_thresholds(value)
        elif namespace == 'appearance' and type(value) is not bool:
            raise ValueError('sidebar_collapsed must be a boolean')
        with self.write() as connection:
            row = connection.execute(text('SELECT revision FROM setting WHERE namespace=:ns AND key=:key'), {'ns': namespace, 'key': key}).first()
            current = row[0] if row else 0
            if expected_revision != current:
                raise StaleSetting('This setting changed; reload before saving.')
            connection.execute(text('INSERT INTO setting(namespace,key,value_json,format_version,revision) VALUES(:ns,:key,:value,1,:revision) ON CONFLICT(namespace,key) DO UPDATE SET value_json=excluded.value_json, revision=excluded.revision'),
                {'ns': namespace, 'key': key, 'value': json.dumps(value), 'revision': current + 1})
        return current + 1

    def close(self):
        with self.maintenance():
            self.ready = False
            if self.engine is not None:
                self.engine.dispose()


def allocate_identity(connection, kind, *, code_prefix=None):
    """Called inside the future record-creation transaction; never creates a record itself."""
    row = connection.execute(text('SELECT prefix FROM record_kind WHERE name=:kind'), {'kind': kind}).first()
    if row is None:
        raise ValueError('Unknown record kind')
    number = connection.execute(text('UPDATE code_counter SET next_value=next_value+1 WHERE kind=:kind RETURNING next_value-1'), {'kind': kind}).scalar_one()
    return str(uuid.uuid4()), f'{code_prefix or row[0]}-{number:06d}'
