"""Inventory catalog, immutable materials list versions and ledger commands."""
import hashlib
import json
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import bindparam, text

from opatek.persistence.database import StaleSetting
from opatek.services.collection import stamp
from opatek.services.inventory_models import (
    AddEquipment, AddStockItem, AdjustStock, ConfirmInventory, RegistrationInventoryPreview,
    ReleaseEquipment, SaveMaterialList,
)


def _display(subunits):
    return format(Decimal(subunits) / 1000, 'f')


def _subunits(item, quantity):
    amount = int(quantity * 1000)
    if item['unit'] == 'each' and amount % 1000:
        raise StaleSetting(item['name'] + ' must be entered as a whole number.')
    return amount


def _payload_hash(kind, command, target=None):
    values = command.model_dump(mode='json', exclude={'request_id'})
    return hashlib.sha256(json.dumps([kind, target, values], sort_keys=True).encode()).hexdigest()


def _lookup(connection, statement, identifier, missing):
    row = connection.execute(text(statement), {'id': identifier}).mappings().first()
    if row is None:
        raise KeyError(missing)
    return dict(row)


def _stock(connection, identifier):
    return _lookup(connection, """
        SELECT s.id, s.name, s.unit,
               COALESCE((SELECT SUM(m.delta) FROM stock_movement m WHERE m.stock_id=s.id), 0) AS balance
        FROM stock_item s WHERE s.id=:id
    """, identifier, 'Consumable not found.')


def _equipment(connection, identifier):
    return _lookup(connection, """
        SELECT e.id, e.name, e.notes, a.id AS allocation_id, a.activity_id
        FROM equipment e LEFT JOIN equipment_allocation a
        ON a.equipment_id=e.id AND a.released_activity_id IS NULL
        WHERE e.id=:id
    """, identifier, 'Equipment not found.')


def add_stock(database, command):
    command = AddStockItem.model_validate(command)
    identifier = str(command.request_id)
    with database.write() as connection:
        connection.execute(text("""
            INSERT INTO stock_item(id, name, unit) VALUES (:id, :name, :unit) ON CONFLICT(id) DO NOTHING
        """), {'id': identifier, 'name': command.name, 'unit': command.unit})
        item = _stock(connection, identifier)
        if (item['name'], item['unit']) != (command.name, command.unit):
            raise StaleSetting('This consumable request already used different values.')
    return {'id': identifier}


def add_equipment(database, command):
    command = AddEquipment.model_validate(command)
    identifier = str(command.request_id)
    with database.write() as connection:
        connection.execute(text("""
            INSERT INTO equipment(id, name, notes) VALUES (:id, :name, :notes) ON CONFLICT(id) DO NOTHING
        """), {'id': identifier, 'name': command.name, 'notes': command.notes})
        item = _equipment(connection, identifier)
        if (item['name'], item['notes']) != (command.name, command.notes):
            raise StaleSetting('This equipment request already used different values.')
    return {'id': identifier}


def save_material_list(database, list_id, command):
    command = SaveMaterialList.model_validate(command)
    identifier = list_id or str(command.request_id)
    request_id = str(command.request_id)
    signature = _payload_hash('materials list', command, identifier)
    with database.write() as connection:
        receipt = connection.execute(text("""
            SELECT list_id, revision, payload_hash FROM material_list_revision WHERE request_id=:id
        """), {'id': request_id}).first()
        if receipt is not None:
            if receipt.list_id != identifier or receipt.payload_hash != signature:
                raise StaleSetting('This materials list request already used different values.')
            return {'id': identifier, 'revision': receipt.revision}
        current = connection.execute(text("""
            SELECT MAX(revision) FROM material_list_revision WHERE list_id=:id
        """), {'id': identifier}).scalar_one()
        if list_id is not None and current is None:
            raise KeyError('Materials list not found.')
        if (current or 0) != command.revision:
            raise StaleSetting('This materials list changed. Reload it before editing.')
        if current is None:
            connection.execute(text('INSERT INTO material_list(id) VALUES (:id)'), {'id': identifier})
        revision = command.revision + 1
        connection.execute(text("""
            INSERT INTO material_list_revision(list_id, revision, request_id, name, payload_hash, recorded_at)
            VALUES (:id, :revision, :request, :name, :hash, :now)
        """), {'id': identifier, 'revision': revision, 'request': request_id,
               'name': command.name, 'hash': signature, 'now': stamp()})
        for item in command.items:
            stock = _stock(connection, str(item.stock_id))
            connection.execute(text("""
                INSERT INTO material_list_component(list_id, revision, stock_id, subunits)
                VALUES (:id, :revision, :stock, :quantity)
            """), {'id': identifier, 'revision': revision, 'stock': stock['id'],
                   'quantity': _subunits(stock, item.quantity)})
        return {'id': identifier, 'revision': revision}


def read_inventory(database):
    with database.engine.connect() as connection:
        stock = [dict(row) for row in connection.execute(text("""
            SELECT s.id, s.name, s.unit, COALESCE(SUM(m.delta), 0) AS balance
            FROM stock_item s LEFT JOIN stock_movement m ON m.stock_id=s.id
            GROUP BY s.id ORDER BY s.name COLLATE NOCASE, s.id
        """)).mappings()]
        for item in stock:
            item['balance'] = _display(item['balance'])
        equipment = [dict(row) for row in connection.execute(text("""
            SELECT e.id, e.name, e.notes, a.id AS allocation_id, act.reason AS allocation_reason
            FROM equipment e LEFT JOIN equipment_allocation a
            ON a.equipment_id=e.id AND a.released_activity_id IS NULL
            LEFT JOIN inventory_activity act ON act.id=a.activity_id
            ORDER BY e.name COLLATE NOCASE, e.id
        """)).mappings()]
        lists = [dict(row, items=[]) for row in connection.execute(text("""
            SELECT list_id AS id, revision, name FROM material_list_revision r
            WHERE revision=(SELECT MAX(revision) FROM material_list_revision WHERE list_id=r.list_id)
            ORDER BY name COLLATE NOCASE, list_id
        """)).mappings()]
        current_lists = {item['id']: item for item in lists}
        for row in connection.execute(text("""
            SELECT c.list_id, c.stock_id, c.subunits FROM material_list_component c
            JOIN stock_item s ON s.id=c.stock_id
            WHERE c.revision=(SELECT MAX(revision) FROM material_list_revision WHERE list_id=c.list_id)
            ORDER BY s.name COLLATE NOCASE, s.id
        """)).mappings():
            current_lists[row['list_id']]['items'].append({
                'stock_id': row['stock_id'], 'quantity': _display(row['subunits']),
            })
        return {'stock': stock, 'equipment': equipment, 'lists': lists}


def _activity(connection, identifier):
    return connection.execute(text("""
        SELECT id, kind, payload_hash, registration_id FROM inventory_activity WHERE id=:id
    """), {'id': identifier}).mappings().first()


def _replay(connection, identifier, kind, signature):
    existing = _activity(connection, identifier)
    if existing is None:
        return False
    if existing['kind'] != kind or existing['payload_hash'] != signature:
        raise StaleSetting('This inventory request already used different values.')
    return True


def _insert_activity(connection, identifier, kind, reason, signature, *, registration=None, reverses=None, version=None):
    connection.execute(text("""
        INSERT INTO inventory_activity (id, kind, recorded_at, reason, payload_hash,
                                        registration_id, reverses_id, list_id, list_revision)
        VALUES (:id, :kind, :recorded, :reason, :hash, :registration, :reverses, :list, :revision)
    """), {'id': identifier, 'kind': kind, 'recorded': stamp(), 'reason': reason,
           'hash': signature, 'registration': registration, 'reverses': reverses,
           'list': str(version.id) if version else None, 'revision': version.revision if version else None})


def _allocate(connection, equipment_id, activity_id):
    connection.execute(text("""
        INSERT INTO equipment_allocation (id, equipment_id, activity_id) VALUES (:id, :equipment, :activity)
    """), {'id': str(uuid4()), 'equipment': equipment_id, 'activity': activity_id})


def allocate_equipment(database, equipment_id, command):
    command = ConfirmInventory.model_validate(command)
    identifier = str(command.request_id)
    signature = _payload_hash('allocation', command, equipment_id)
    with database.write() as connection:
        if not _replay(connection, identifier, 'allocation', signature):
            equipment = _equipment(connection, equipment_id)
            if equipment['allocation_id'] is not None:
                raise StaleSetting(equipment['name'] + ' is already allocated.')
            _insert_activity(connection, identifier, 'allocation', command.reason, signature)
            _allocate(connection, equipment_id, identifier)
    return {'id': identifier}


def release_equipment(database, equipment_id, command):
    command = ReleaseEquipment.model_validate(command)
    identifier = str(command.request_id)
    signature = _payload_hash('release', command, equipment_id)
    with database.write() as connection:
        if not _replay(connection, identifier, 'release', signature):
            equipment = _equipment(connection, equipment_id)
            if equipment['allocation_id'] != str(command.allocation_id):
                raise StaleSetting('This allocation changed. Reload equipment before releasing it.')
            _insert_activity(connection, identifier, 'release', command.reason, signature)
            connection.execute(text("""
                UPDATE equipment_allocation SET released_activity_id=:activity WHERE id=:id
            """), {'id': equipment['allocation_id'], 'activity': identifier})
    return {'id': identifier}


def read_history(database, offset=0):
    page_size = 50
    with database.engine.connect() as connection:
        rows = connection.execute(text("""
            SELECT a.id, a.kind, a.recorded_at, a.reason, a.reverses_id,
                   a.registration_id, a.list_revision, l.name AS list_name, c.id AS corrected_by
            FROM inventory_activity a
            LEFT JOIN inventory_activity c ON c.reverses_id=a.id
            LEFT JOIN material_list_revision l ON l.list_id=a.list_id AND l.revision=a.list_revision
            ORDER BY a.sequence DESC LIMIT :limit OFFSET :offset
        """), {'limit': page_size + 1, 'offset': offset}).mappings().all()
        activities = {row['id']: dict(row, movements=[], equipment=[], cultures=[]) for row in rows[:page_size]}
        if activities:
            args = {'ids': list(activities)}
            for row in connection.execute(text("""
                SELECT m.activity_id, s.name, s.unit, m.delta
                FROM stock_movement m JOIN stock_item s ON s.id=m.stock_id
                WHERE m.activity_id IN :ids ORDER BY s.name COLLATE NOCASE, s.id
            """).bindparams(bindparam('ids', expanding=True)), args).mappings():
                activities[row['activity_id']]['movements'].append({
                    'name': row['name'], 'unit': row['unit'], 'delta': _display(row['delta']),
                })
            for row in connection.execute(text("""
                SELECT e.name, a.activity_id, a.released_activity_id
                FROM equipment_allocation a JOIN equipment e ON e.id=a.equipment_id
                WHERE a.activity_id IN :ids OR a.released_activity_id IN :ids
                ORDER BY e.name COLLATE NOCASE, e.id
            """).bindparams(bindparam('ids', expanding=True)), args).mappings():
                if row['activity_id'] in activities:
                    activities[row['activity_id']]['equipment'].append({'name': row['name'], 'action': 'Allocated'})
                if row['released_activity_id'] in activities:
                    activities[row['released_activity_id']]['equipment'].append({'name': row['name'], 'action': 'Released'})
            for row in connection.execute(text("""
                SELECT a.id AS activity_id, r.id, r.code, c.culture_type, c.form
                FROM inventory_activity a JOIN culture c ON c.registration_id=a.registration_id
                JOIN record r ON r.id=c.record_id WHERE a.id IN :ids ORDER BY r.code
            """).bindparams(bindparam('ids', expanding=True)), args).mappings():
                activities[row['activity_id']]['cultures'].append({
                    key: row[key] for key in ('id', 'code', 'culture_type', 'form')
                })
        return {'items': list(activities.values()), 'next_offset': offset + page_size if len(rows) > page_size else None}


def _check_balance(item, delta):
    balance = item['balance'] + delta
    if balance < 0:
        raise StaleSetting('Insufficient stock for ' + item['name'] + '. Available: '
                           + _display(item['balance']) + ' ' + item['unit'] + '.')
    if balance > 999_999_999_999:
        raise StaleSetting('The resulting balance exceeds the supported limit for ' + item['name'] + '.')


def _move(connection, activity_id, stock_id, delta):
    connection.execute(text("""
        INSERT INTO stock_movement(activity_id, stock_id, delta) VALUES (:activity, :stock, :delta)
    """), {'activity': activity_id, 'stock': stock_id, 'delta': delta})


def adjust_stock(database, command):
    command = AdjustStock.model_validate(command)
    identifier = str(command.request_id)
    signature = _payload_hash('adjustment', command)
    with database.write() as connection:
        if not _replay(connection, identifier, 'adjustment', signature):
            item = _stock(connection, str(command.stock_id))
            amount = _subunits(item, command.quantity)
            delta = amount if command.direction == 'add' else -amount
            _check_balance(item, delta)
            _insert_activity(connection, identifier, 'adjustment', command.reason, signature)
            _move(connection, identifier, item['id'], delta)
    return {'id': identifier}


def _registration_plan(connection, effects):
    version = effects.material_list
    if version is not None and connection.execute(text("""
        SELECT 1 FROM material_list_revision WHERE list_id=:id AND revision=:revision
    """), {'id': str(version.id), 'revision': version.revision}).first() is None:
        raise KeyError('Materials list revision not found.')
    movements = []
    for item in effects.items:
        stock = _stock(connection, str(item.stock_id))
        amount = _subunits(stock, item.quantity)
        _check_balance(stock, -amount)
        movements.append((stock, amount))
    equipment = []
    for identifier in effects.equipment_ids:
        unit = _equipment(connection, str(identifier))
        if unit['allocation_id'] is not None:
            raise StaleSetting(unit['name'] + ' is already allocated.')
        equipment.append(unit)
    return movements, equipment


def preview_registration_inventory(database, command):
    command = RegistrationInventoryPreview.model_validate(command)
    identifier = str(command.request_id)
    effects = command.inventory
    signature = _payload_hash('registration', effects, identifier)
    with database.engine.connect() as connection:
        if _replay(connection, identifier, 'registration', signature):
            return {'already_recorded': True, 'stock': [], 'equipment': []}
        movements, equipment = _registration_plan(connection, effects)
        return {
            'already_recorded': False,
            'stock': [{'id': item['id'], 'name': item['name'], 'unit': item['unit'], 'quantity': _display(amount),
                       'balance': _display(item['balance']), 'remaining': _display(item['balance'] - amount)}
                      for item, amount in movements],
            'equipment': [item['name'] for item in equipment],
        }


def apply_registration_inventory(connection, registration_id, effects):
    signature = _payload_hash('registration', effects, registration_id)
    if _replay(connection, registration_id, 'registration', signature):
        raise StaleSetting('This inventory activity already belongs to a saved registration.')
    movements, equipment = _registration_plan(connection, effects)
    _insert_activity(connection, registration_id, 'registration', 'Culture registration', signature,
                     registration=registration_id, version=effects.material_list)
    for item, amount in movements:
        _move(connection, registration_id, item['id'], -amount)
    for unit in equipment:
        _allocate(connection, unit['id'], registration_id)


def _check_registration_dependencies(connection, registration_id):
    deleted = connection.exec_driver_sql('''
        SELECT had_material_deleted, had_deleted_dependents FROM culture_registration WHERE id=?
    ''', (registration_id,)).first()
    if deleted and deleted.had_material_deleted:
        raise StaleSetting('This registration included permanently deleted material. Its stock cannot be reversed automatically.')
    if deleted and deleted.had_deleted_dependents:
        raise StaleSetting('This registration supplied permanently deleted material. Its stock cannot be reversed automatically.')
    dependent = connection.execute(text("""
        SELECT r.code FROM culture c JOIN record r ON r.id=c.record_id
        WHERE c.registration_id=:id AND (
            EXISTS (SELECT 1 FROM material_lineage e WHERE e.source_id=c.record_id)
            OR EXISTS (SELECT 1 FROM culture_observation o WHERE o.culture_id=c.record_id)
            OR EXISTS (SELECT 1 FROM culture_photo p WHERE p.culture_id=c.record_id)
            OR EXISTS (SELECT 1 FROM culture_event h WHERE h.culture_id=c.record_id)
            OR EXISTS (SELECT 1 FROM liquid_draw d WHERE d.source_id=c.record_id)
            OR EXISTS (SELECT 1 FROM syringe_usage u WHERE u.culture_id=c.record_id)
        )
        ORDER BY r.code LIMIT 1
    """), {'id': registration_id}).scalar_one_or_none()
    if dependent is not None:
        raise StaleSetting(dependent + ' has later lineage, observations, photos, state history, or recorded liquid use. '
                           'Its registration stock cannot be reversed automatically.')


def correct_stock(database, target, command):
    command = ConfirmInventory.model_validate(command)
    identifier = str(command.request_id)
    signature = _payload_hash('correction', command, target)
    with database.write() as connection:
        if _replay(connection, identifier, 'correction', signature):
            return {'id': identifier}
        original = _activity(connection, target)
        if original is None:
            raise KeyError('Inventory activity not found.')
        if original['kind'] not in ('registration', 'adjustment'):
            raise StaleSetting('Only original stock movements can be reversed.')
        if connection.execute(text('SELECT 1 FROM inventory_activity WHERE reverses_id=:id'),
                              {'id': target}).first() is not None:
            raise StaleSetting('This stock activity already has a correction.')
        movements = connection.execute(text("""
            SELECT stock_id, delta FROM stock_movement WHERE activity_id=:id ORDER BY stock_id
        """), {'id': target}).all()
        if not movements:
            raise StaleSetting('This activity has no stock movements to reverse.')
        if original['registration_id'] is not None:
            _check_registration_dependencies(connection, original['registration_id'])
        for stock_id, delta in movements:
            _check_balance(_stock(connection, stock_id), -delta)
        _insert_activity(connection, identifier, 'correction', command.reason, signature, reverses=target)
        for stock_id, delta in movements:
            _move(connection, identifier, stock_id, -delta)
        return {'id': identifier}
