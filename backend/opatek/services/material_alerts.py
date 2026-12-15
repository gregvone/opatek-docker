"""Configurable in-app alerts based on recorded dates, stages and jar volume."""
from datetime import date, datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text


STAGES = {
    'agar': ('Agar', {'growing': 'Growing', 'ready': 'Ready'}),
    'jar': ('Liquid culture jar', {'growing': 'Growing', 'ready': 'Ready'}),
    'spawn': ('Spawn bag', {'growing': 'Colonizing', 'ready': 'Ready'}),
    'container': ('Fruiting container', {'growing': 'Preparing substrate', 'ready': 'Ready to fruit', 'pinning': 'Pinning', 'fruiting': 'Fruiting'}),
}
RULES = {
    f'{group}_{state}': {'label': f'{name} · {label}', 'unit': 'days', 'group': group, 'state': state}
    for group, (name, states) in STAGES.items() for state, label in states.items()
}
RULES.update({
    'jar_age': {'label': 'Liquid culture jar age', 'unit': 'days', 'group': 'jar'},
    'jar_low': {'label': 'Low liquid culture jar volume', 'unit': 'mL', 'group': 'jar'},
})


class AlertUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    revision: int = Field(strict=True, ge=0)
    thresholds: dict[str, int | float | None]


def validate_thresholds(thresholds):
    for key, value in thresholds.items():
        if key not in RULES:
            raise ValueError('Choose a supported alert.')
        if value is None:
            continue
        if RULES[key]['unit'] == 'days':
            if type(value) is not int or not 1 <= value <= 3650:
                raise ValueError('Enter a whole number of days from 1 to 3650.')
        elif not 0 <= value <= 100000:
            raise ValueError('Enter a threshold from 0 to 100000 mL.')
    return thresholds


RECORDS = """
    SELECT r.id, r.code, r.title, r.archived_at, r.created_at, c.acquired_on,
           CASE WHEN c.culture_type='liquid' THEN lower(c.form) ELSE c.culture_type END AS material,
           CASE WHEN testing.jar_id IS NOT NULL THEN 'testing' ELSE c.lifecycle END AS lifecycle, v.remaining_ul,
           (SELECT recorded_at FROM culture_event e WHERE e.culture_id=r.id AND e.action='lifecycle'
            ORDER BY e.revision DESC LIMIT 1) AS stage_at
    FROM culture c JOIN record r ON r.id=c.record_id
    LEFT JOIN culture_jar_testing testing ON testing.jar_id=r.id
    LEFT JOIN liquid_volume v ON v.culture_id=r.id
    UNION ALL
    SELECT r.id, COALESCE(c.container_code, r.code) AS code, r.title, r.archived_at, r.created_at, NULL, 'container',
           c.lifecycle, NULL,
           (SELECT recorded_at FROM container_event e WHERE e.container_id=r.id AND e.action='lifecycle'
            ORDER BY e.revision DESC LIMIT 1)
    FROM container c JOIN record r ON r.id=c.record_id
"""


def _rules_for(database, identifier):
    if identifier is None:
        return RULES
    with database.engine.connect() as connection:
        material = connection.execute(text(
            f'SELECT material FROM ({RECORDS}) WHERE id=:id'
        ), {'id': identifier}).scalar_one_or_none()
    if material is None:
        raise KeyError('Material record not found.')
    return {key: rule for key, rule in RULES.items() if rule['group'] == material}


def read_settings(database, identifier=None):
    rules = _rules_for(database, identifier)
    namespace, key = ('material_alerts', 'defaults') if identifier is None else ('material_alert_override', identifier)
    thresholds, revision = database.get_setting(namespace, key, {})
    return {'thresholds': {key: thresholds[key] for key in rules if key in thresholds},
            'revision': revision, 'rules': rules}


def update_settings(database, body, identifier=None):
    body = AlertUpdate.model_validate(body)
    rules = _rules_for(database, identifier)
    if not body.thresholds.keys() <= rules.keys():
        raise ValueError('Choose an alert that applies to this record.')
    validate_thresholds(body.thresholds)
    namespace, key = ('material_alerts', 'defaults') if identifier is None else ('material_alert_override', identifier)
    revision = database.set_setting(namespace, key, body.thresholds, body.revision)
    return {'thresholds': body.thresholds, 'revision': revision, 'rules': rules}


def due_alerts(connection, defaults, overrides, today):
    alerts = []
    for item in connection.execute(text(f'''
        SELECT * FROM ({RECORDS}) WHERE archived_at IS NULL AND lifecycle IN ('growing','ready','pinning','fruiting')
    ''')):
        recorded = date.fromisoformat(item.acquired_on) if item.acquired_on else _local_date(item.created_at)
        stage_date = _local_date(item.stage_at) if item.stage_at else recorded
        thresholds = {**defaults, **overrides.get(item.id, {})}
        if item.material == 'syringe' and item.lifecycle == 'ready' and item.remaining_ul == 0:
            alerts.append({'id': item.id, 'code': item.code, 'name': item.title, 'key': 'syringe_empty',
                           'label': 'Empty syringe', 'detail': '0 mL remaining',
                           'due_on': today.isoformat(), 'kind': 'culture', 'material': item.material})
        for key, threshold in thresholds.items():
            rule = RULES.get(key)
            if rule is None or threshold is None or rule['group'] != item.material:
                continue
            if key == 'jar_low':
                if item.remaining_ul is None or item.remaining_ul / 1000 > threshold:
                    continue
                detail = f'{item.remaining_ul / 1000:g} mL remaining (alert at {threshold:g} mL)'
                due = today
            else:
                if rule.get('state') and rule['state'] != item.lifecycle:
                    continue
                anchor = recorded if key == 'jar_age' else stage_date
                due = anchor + timedelta(days=threshold)
                if due > today:
                    continue
                detail = f'{threshold} days reached on {due.isoformat()}'
            alerts.append({'id': item.id, 'code': item.code, 'name': item.title, 'key': key,
                           'label': rule['label'], 'detail': detail, 'due_on': due.isoformat(),
                           'kind': 'container' if item.material == 'container' else 'culture', 'material': item.material})
    return sorted(alerts, key=lambda item: (item['due_on'], item['code'], item['key']))


def _local_date(timestamp):
    return datetime.fromisoformat(timestamp).astimezone().date()
