"""Live workspace summaries and explicit in-app reminder decisions."""
import hashlib
import json
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import text

from opatek.persistence.database import StaleSetting
from opatek.services import storage_boxes
from opatek.services.cultures import LifecycleChange, apply_lifecycle
from opatek.services.contamination import review_items
from opatek.services.lineage import TERMINAL
from opatek.services.material_alerts import due_alerts
from opatek.services.reminder_preferences import Override, OverrideUpdate, Policy, PolicyUpdate

POLICY_KEY = 'observations'
ReminderKind = Literal['observation', 'confirmation']


class ReminderDecision(BaseModel):
    model_config = ConfigDict(extra='forbid')
    culture_id: UUID
    kind: ReminderKind
    cause: str = Field(pattern=r'^[0-9a-f]{64}$')
    due_on: date
    action: Literal['snooze', 'dismiss', 'keep_growing', 'mark_ready']
    confirmed: StrictBool


def _setting(connection, namespace, key, defaults):
    row = connection.execute(text("""
        SELECT value_json, revision FROM setting WHERE namespace=:ns AND key=:key
    """), {'ns': namespace, 'key': key}).first()
    return (json.loads(row.value_json), row.revision) if row else (defaults, 0)


def read_policy(database):
    value, revision = database.get_setting('reminders', POLICY_KEY, Policy().model_dump())
    return {**Policy.model_validate(value).model_dump(), 'revision': revision}


def update_policy(database, body):
    body = PolicyUpdate.model_validate(body)
    value = body.model_dump(exclude={'revision'})
    revision = database.set_setting('reminders', POLICY_KEY, value, body.revision)
    return {**value, 'revision': revision}


def _require_culture(database, identifier):
    with database.engine.connect() as connection:
        if connection.execute(text('SELECT 1 FROM culture WHERE record_id=:id'), {'id': identifier}).first() is None:
            raise KeyError('Culture not found.')


def read_override(database, identifier):
    _require_culture(database, identifier)
    value, revision = database.get_setting('reminder_override', identifier, Override().model_dump())
    return {**value, 'revision': revision}


def update_override(database, identifier, body):
    _require_culture(database, identifier)
    body = OverrideUpdate.model_validate(body)
    value = body.model_dump(exclude={'revision'})
    revision = database.set_setting('reminder_override', identifier, value, body.revision)
    return {**value, 'revision': revision}


CULTURES = """
    SELECT r.id, r.code, r.title AS name, r.created_at, r.revision, c.culture_type,
           CASE WHEN testing.jar_id IS NOT NULL THEN 'testing' ELSE c.lifecycle END AS lifecycle,
           strain.title AS strain_name, o.id AS observation_id, o.observed_on, o.observed_percent,
           strain.id AS strain_id, strain.revision AS strain_revision,
           EXISTS (SELECT 1 FROM strain_picture WHERE strain_id=strain.id) AS strain_has_picture,
           (SELECT id FROM culture_photo WHERE culture_id=r.id AND is_cover=1) AS cover_id,
           (c.culture_type='liquid' AND lower(c.form)='syringe') AS is_syringe, volume.remaining_ul,
           EXISTS (SELECT 1 FROM culture_test_batch WHERE syringe_id=r.id AND released_at IS NULL) AS test_locked,
           o.recorded_at AS observation_recorded_at,
           CASE WHEN testing.jar_id IS NOT NULL THEN NULL ELSE COALESCE(e.recorded_at,r.created_at) END AS lifecycle_recorded_at,
           settings.value_json AS reminder_override
    FROM culture c JOIN record r ON r.id=c.record_id JOIN record strain ON strain.id=c.strain_id
    LEFT JOIN culture_jar_testing testing ON testing.jar_id=r.id
    LEFT JOIN culture_observation o ON o.id=(
        SELECT id FROM culture_observation WHERE culture_id=r.id AND observed_on<=:today
        ORDER BY observed_on DESC, recorded_at DESC, rowid DESC LIMIT 1
    )
    LEFT JOIN culture_event e ON e.culture_id=r.id AND e.revision=(
        SELECT MAX(revision) FROM culture_event WHERE culture_id=r.id AND action='lifecycle'
    )
    LEFT JOIN setting settings ON settings.namespace='reminder_override' AND settings.key=r.id
    LEFT JOIN liquid_volume volume ON volume.culture_id=r.id
    WHERE r.archived_at IS NULL
"""


def _day(timestamp):
    return datetime.fromisoformat(timestamp).astimezone().date()


def _cause(*parts):
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _candidates(culture, policy):
    if culture.is_syringe:
        return
    override = Override.model_validate_json(culture.reminder_override) if culture.reminder_override else Override()
    interval = policy.get(culture.culture_type) if override.mode == 'inherit' else override.days
    if interval is not None and culture.lifecycle not in TERMINAL:
        anchor = date.fromisoformat(culture.observed_on) if culture.observed_on else _day(culture.created_at)
        yield ('observation', _cause(culture.observation_id, anchor.isoformat(), interval),
               anchor + timedelta(days=interval), interval)
    entered_growing_at = culture.lifecycle_recorded_at or culture.created_at
    if (culture.lifecycle == 'growing' and culture.observed_percent == 100
            and culture.observation_recorded_at >= entered_growing_at
            and date.fromisoformat(culture.observed_on) >= _day(entered_growing_at)):
        yield ('confirmation', _cause(culture.observation_id, entered_growing_at),
               date.fromisoformat(culture.observed_on), None)


def _attention(cultures, policy, decisions, today):
    items = []
    for culture in cultures:
        for kind, cause, due, interval in _candidates(culture, policy):
            saved = decisions.get((culture.id, kind, cause))
            if saved:
                if saved.action == 'keep_growing' or (saved.until_on and today.isoformat() < saved.until_on):
                    continue
                due = date.fromisoformat(saved.due_on)
            if due <= today:
                items.append({'culture_id': culture.id, 'code': culture.code, 'name': culture.name,
                              'kind': kind, 'cause': cause, 'due_on': due.isoformat(), 'interval': interval,
                              'culture_type': culture.culture_type, 'is_syringe': culture.is_syringe})
    return sorted(items, key=lambda item: (item['kind'] != 'confirmation', item['due_on'], item['code']))


def _decisions(connection, identifier=None):
    query = 'SELECT * FROM reminder_state' + (' WHERE culture_id=:id' if identifier else '')
    return {(row.culture_id, row.kind, row.cause): row
            for row in connection.execute(text(query), {'id': identifier})}


def decide(database, body, *, today=None):
    body = ReminderDecision.model_validate(body)
    today = today or date.today()
    identifier = str(body.culture_id)
    if not body.confirmed:
        raise StaleSetting('Confirm the reminder action before saving.')
    with database.write() as connection:
        policy, _ = _setting(connection, 'reminders', POLICY_KEY, Policy().model_dump())
        cultures = connection.execute(text(CULTURES + ' AND r.id=:id'),
                                      {'id': identifier, 'today': today.isoformat()}).all()
        items = _attention(cultures, policy, _decisions(connection, identifier), today)
        item = next((entry for entry in items if (entry['kind'], entry['cause'], entry['due_on'])
                     == (body.kind, body.cause, body.due_on.isoformat())), None)
        if item is None:
            raise StaleSetting('This reminder changed. Refresh the Command Center.')
        if body.action == 'mark_ready' and body.kind == 'confirmation':
            apply_lifecycle(connection, identifier, LifecycleChange(
                revision=cultures[0].revision, lifecycle='ready', confirmed=True,
            ))
            return {'saved': True}
        due, until = body.due_on, None
        if body.action == 'snooze':
            until = today + timedelta(days=1)
        elif body.action == 'dismiss' and item['interval'] is not None:
            interval = item['interval']
            due += timedelta(days=((today - due).days // interval + 1) * interval)
            until = due
        elif body.action != 'keep_growing' or body.kind != 'confirmation':
            raise StaleSetting('Choose an action available for this reminder.')
        connection.execute(text("""
            INSERT INTO reminder_state (culture_id, kind, cause, action, due_on, until_on)
            VALUES (:id, :kind, :cause, :action, :due, :until)
            ON CONFLICT(culture_id, kind, cause) DO UPDATE SET
                action=excluded.action, due_on=excluded.due_on, until_on=excluded.until_on
        """), {'id': identifier, 'kind': body.kind, 'cause': body.cause, 'action': body.action,
               'due': due.isoformat(), 'until': until.isoformat() if until else None})
        return {'saved': True}


ACTIVITY = """
    SELECT recent.*, culture.culture_type, culture.form FROM (
    SELECT r.created_at AS occurred_at, r.kind, r.id AS target_id, COALESCE(c.container_code, r.code) AS code, r.title AS name,
           'registered' AS action, NULL AS value, 0 AS sequence, r.id AS event_id
    FROM record r LEFT JOIN container c ON c.record_id=r.id WHERE r.kind != 'grow_batch'
    UNION ALL
    SELECT e.recorded_at, 'culture', r.id, r.code, r.title, e.action, e.new_value, e.revision, r.id
    FROM culture_event e JOIN record r ON r.id=e.culture_id
    UNION ALL
    SELECT e.recorded_at, 'container', r.id, COALESCE(c.container_code, r.code), r.title, e.action, e.new_value, e.revision, r.id
    FROM container_event e JOIN record r ON r.id=e.container_id JOIN container c ON c.record_id=r.id
    UNION ALL
    SELECT o.recorded_at, r.kind, r.id, COALESCE(c.container_code, r.code), r.title, 'observation', NULL, o.rowid, o.id
    FROM culture_observation o JOIN record r ON r.id=o.culture_id LEFT JOIN container c ON c.record_id=r.id
    UNION ALL
    SELECT h.recorded_at, 'container', r.id, COALESCE(c.container_code, r.code), r.title,
           CASE WHEN h.correction_of IS NULL THEN 'harvest' ELSE 'harvest_correction' END, NULL, h.rowid, h.id
    FROM harvest h JOIN flush f ON f.id=h.flush_id JOIN record r ON r.id=f.container_id
    JOIN container c ON c.record_id=r.id
    UNION ALL
    SELECT a.recorded_at, 'inventory', NULL, NULL, a.reason, a.kind, NULL, a.sequence, a.id
    FROM inventory_activity a
    ) recent LEFT JOIN culture ON culture.record_id=recent.target_id
    ORDER BY occurred_at DESC, sequence DESC, event_id DESC LIMIT 12
"""


def read_dashboard(database, *, today=None):
    today = today or date.today()
    with database.engine.connect() as connection:
        policy, _ = _setting(connection, 'reminders', POLICY_KEY, Policy().model_dump())
        cultures = connection.execute(text(CULTURES + ' ORDER BY r.updated_at DESC, r.code'),
                                      {'today': today.isoformat()}).all()
        growing = [row for row in cultures if row.lifecycle == 'growing' and row.culture_type != 'spores']
        active = [{key: row._mapping[key] for key in (
            'id', 'code', 'name', 'culture_type', 'strain_name', 'lifecycle', 'observed_on', 'is_syringe',
            'strain_id', 'strain_revision', 'strain_has_picture', 'cover_id', 'lifecycle_recorded_at',
        )} for row in growing]
        ready = [row for row in cultures if row.lifecycle == 'ready' and not row.test_locked
                 and (not row.is_syringe or row.remaining_ul != 0)]
        culture_counts = {
            'growing': Counter('syringes' if row.is_syringe else row.culture_type for row in growing),
            'ready': Counter('syringes' if row.is_syringe else row.culture_type for row in ready),
        }
        attention = _attention(cultures, policy, _decisions(connection), today)
        container_stages = {stage: count for stage, count in connection.execute(text("""
            SELECT c.lifecycle, COUNT(*) FROM container c JOIN record r ON r.id=c.record_id
            WHERE r.archived_at IS NULL AND c.lifecycle NOT IN ('completed', 'discarded')
            GROUP BY c.lifecycle
        """))}
        stock = connection.execute(text("""
            SELECT COUNT(*), COUNT(*) FILTER (WHERE balance=0) FROM (
                SELECT COALESCE(SUM(m.delta),0) AS balance FROM stock_item s
                LEFT JOIN stock_movement m ON m.stock_id=s.id GROUP BY s.id
            )
        """)).one()
        equipment = connection.execute(text("""
            SELECT COUNT(*), COUNT(*) FILTER (WHERE a.id IS NOT NULL) FROM equipment e
            LEFT JOIN equipment_allocation a ON a.equipment_id=e.id AND a.released_activity_id IS NULL
        """)).one()
        activity = [dict(row) for row in connection.execute(text(ACTIVITY)).mappings()]
        thresholds, _ = _setting(connection, 'material_alerts', 'defaults', {})
        overrides = {row.key: json.loads(row.value_json) for row in connection.execute(text(
            "SELECT key,value_json FROM setting WHERE namespace='material_alert_override'"
        ))}
        failed_jar_tests = [dict(row) for row in connection.exec_driver_sql('''
            SELECT r.id, r.code, r.title AS name, r.revision,b.plate_count AS current_plate_count,
                   (SELECT COUNT(*) FROM culture_test_plate p WHERE p.batch_id=b.id AND p.result='fail') AS current_failed_plate_count,
                   (SELECT COUNT(*) FROM jar_contamination_test t WHERE t.jar_id=r.id AND t.failed_at IS NOT NULL) AS failed_attempt_count,
                   (SELECT COALESCE(SUM((SELECT COUNT(*) FROM culture_test_plate p WHERE p.batch_id=t.batch_id AND p.result='fail')),0)
                    FROM jar_contamination_test t WHERE t.jar_id=r.id AND t.failed_at IS NOT NULL) AS failed_plate_count,
                   (SELECT MAX(t.failed_at) FROM jar_contamination_test t WHERE t.jar_id=r.id) AS last_failed_at,
                   NOT EXISTS (SELECT 1 FROM culture_review WHERE culture_id=r.id) AS can_retest
            FROM culture_jar_testing testing JOIN record r ON r.id=testing.jar_id
            JOIN culture_test_batch b ON b.id=testing.batch_id
            WHERE testing.needs_retest AND r.archived_at IS NULL ORDER BY r.code
        ''').mappings()]
        return {'stage_alerts': due_alerts(connection, thresholds, overrides, today), 'today': today.isoformat(), 'active': active, 'attention': attention,
                'failed_jar_tests': failed_jar_tests,
                'culture_reviews': review_items(connection),
                'ready_count': len(ready), 'culture_counts': culture_counts, 'rooms': storage_boxes.overview(connection),
                'open_containers': sum(container_stages.values()),
                'container_stages': container_stages,
                'inventory': {'consumables': stock[0], 'empty': stock[1], 'equipment': equipment[0],
                              'allocated': equipment[1]}, 'activity': activity}
