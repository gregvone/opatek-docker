from datetime import datetime
from uuid import uuid4

import pytest
from PIL import Image
from io import BytesIO

from opatek.persistence.database import StaleSetting
from opatek.services import batch_status, contamination_incidents, cultures, grows, lineage, material_workflow, storage_boxes
from opatek.services.culture_photos import save_photo
from opatek.services.contamination_incidents import ReportCommand, ResolveCommand
from test_grows import db, ready_spawn
from test_inventory import registration


def agar(db, *, status='growing', sources=None, strain_id=None):
    [item] = cultures.register_cultures(db, registration(
        db, strain_id=strain_id, culture_type='agar', form='Plate',
    ))
    if status != item['lifecycle']:
        item = cultures.change_lifecycle(db, item['id'], {
            'revision': item['revision'], 'confirmed': True, 'lifecycle': status,
        })
    for source in sources or []:
        lineage.record_source(db, item['id'], {'request_id': uuid4(), **source})
    return item


def report(record, **fields):
    values = {'request_id': uuid4(), 'observed_on': '2026-12-11', 'assessment': 'suspected'}
    values.update(fields)
    return ReportCommand(**values)


def discard(db, record, reason, *, children=(), note=''):
    with db.engine.connect() as connection:
        preview = material_workflow.discard_preview(connection, record['id'])
    return material_workflow.discard(db, record['id'], {
        'revision': preview['revision'], 'confirmed': True, 'preview': preview['preview'],
        'reason': reason, 'observed_on': '2026-12-11' if reason == 'contaminated' else None,
        'children': list(children), 'note': note,
    })


def test_suspected_report_preserves_stage_and_records_assessment_resolution_and_new_incident(db):
    item = agar(db)
    before = cultures.get_culture(db, item['id'])
    first = contamination_incidents.report(db, item['id'], report(item))
    assert (first['assessment'], first['outcome'], first['stage_at_detection']) == (
        'suspected', 'still_monitoring', 'growing',
    )
    after = cultures.get_culture(db, item['id'])
    assert after['lifecycle'] == before['lifecycle'] and after['revision'] == before['revision']
    assert contamination_incidents.report(db, item['id'], report(item, incident_id=first['id'],
        revision=first['revision'], assessment='confirmed'))['assessment'] == 'confirmed'
    resolved = contamination_incidents.resolve(db, first['id'], ResolveCommand(
        request_id=uuid4(), revision=2, outcome='cleared_after_review', note='Reviewed plates',
    ))
    assert resolved['outcome'] == 'cleared_after_review' and resolved['resolved_at']
    second = contamination_incidents.report(db, item['id'], report(item, assessment='suspected'))
    assert second['id'] != first['id'] and second['outcome'] == 'still_monitoring'
    current = next(value for value in contamination_incidents.get_record_incidents(db, item['id'])['items']
                   if value['id'] == first['id'])
    assert [entry['action'] for entry in current['events']] == ['reported', 'assessment_changed', 'resolved']


def test_report_links_existing_record_photo_and_rejects_foreign_photo(db):
    item = agar(db)
    encoded = BytesIO()
    Image.new('RGB', (3, 2), 'purple').save(encoded, 'PNG')
    photo_id = str(uuid4())
    saved = save_photo(db, item['id'], photo_id, None, encoded.getvalue())
    attached = contamination_incidents.report(db, item['id'], report(item, evidence_photo_id=photo_id))
    assert attached['evidence_photo_id'] == photo_id and attached['events'][0]['action'] == 'reported'
    other = agar(db)
    with pytest.raises(StaleSetting, match='attached to this record'):
        contamination_incidents.report(db, other['id'], report(other, evidence_photo_id=photo_id))
    assert any(photo['id'] == photo_id for photo in cultures.get_culture(db, item['id'])['photos'])


def test_contaminated_discard_confirms_open_incident_and_flags_descendants(db):
    source = agar(db, status='ready')
    child = agar(db, sources=[{'source_id': source['id'], 'certainty': 'confirmed'}],
                 strain_id=source['strain_id'])
    child = cultures.change_lifecycle(db, child['id'], {
        'revision': child['revision'], 'confirmed': True, 'lifecycle': 'ready',
    })
    grandchild = agar(db, sources=[{'source_id': child['id'], 'certainty': 'confirmed'}],
                      strain_id=source['strain_id'])
    incident = contamination_incidents.report(db, source['id'], report(source))
    discarded = discard(db, source, 'contaminated', children=[child['id']], note='Visible growth')
    assert discarded['lifecycle'] == 'discarded'
    saved_incident = contamination_incidents.get_record_incidents(db, source['id'])['items'][0]
    assert saved_incident['id'] == incident['id']
    assert (saved_incident['assessment'], saved_incident['outcome'], saved_incident['resolved_at']) == (
        'confirmed', 'discarded', saved_incident['resolved_at'],
    )
    assert cultures.get_culture(db, child['id'])['lifecycle'] == 'discarded'
    assert cultures.get_culture(db, grandchild['id'])['review_required']
    with db.engine.connect() as connection:
        assert connection.exec_driver_sql("SELECT discard_reason FROM culture_event WHERE culture_id=? AND new_value='discarded'",
                                          (source['id'],)).scalar_one() == 'contaminated'


@pytest.mark.parametrize('reason', ['accidental_damage', 'other'])
def test_noncontamination_discard_does_not_create_incident_or_flag_descendants(db, reason):
    source = agar(db, status='ready')
    child = agar(db, sources=[{'source_id': source['id'], 'certainty': 'confirmed'}],
                 strain_id=source['strain_id'])
    discard(db, source, reason, note='Physical damage')
    assert cultures.get_culture(db, source['id'])['lifecycle'] == 'discarded'
    assert not cultures.get_culture(db, child['id'])['review_required']
    assert contamination_incidents.get_record_incidents(db, source['id'])['items'] == []
    with db.engine.connect() as connection:
        event = connection.exec_driver_sql("SELECT discard_reason, reason FROM culture_event WHERE culture_id=? AND new_value='discarded'",
                                           (source['id'],)).one()
        assert tuple(event) == (reason, 'Physical damage')


def test_noncontamination_discard_keeps_existing_incident_open_and_status_api_cannot_bypass_reason(db):
    item = agar(db, status='ready')
    incident = contamination_incidents.report(db, item['id'], report(item))
    discard(db, item, 'accidental_damage', note='Dropped')
    current = contamination_incidents.get_record_incidents(db, item['id'])['items'][0]
    assert current['id'] == incident['id'] and current['resolved_at'] is None
    with pytest.raises(StaleSetting, match='reasoned discard'):
        cultures.change_lifecycle(db, item['id'], {
            'revision': cultures.get_culture(db, item['id'])['revision'], 'confirmed': True, 'lifecycle': 'discarded',
        })


def test_related_review_groups_sources_descendants_and_shared_source(db):
    source = agar(db, status='ready')
    first = agar(db, sources=[{'source_id': source['id'], 'certainty': 'confirmed'}], strain_id=source['strain_id'])
    second = agar(db, sources=[{'source_id': source['id'], 'certainty': 'confirmed'}], strain_id=source['strain_id'])
    related = contamination_incidents.get_record_incidents(db, first['id'])['related']
    assert [row['id'] for row in related['sources']] == [source['id']]
    assert [row['id'] for row in related['shared_source']] == [second['id']]
    assert related['descendants'] == []


def test_history_rate_uses_unique_records_with_transition_or_observation_events(db):
    item = agar(db, status='ready')
    incident = contamination_incidents.report(db, item['id'], report(item, assessment='confirmed'))
    assert incident['confirmed_at']
    period = datetime.fromisoformat(incident['confirmed_at']).astimezone().date().isoformat()
    cultures.add_observation(db, item['id'], {
        'request_id': uuid4(), 'observed_on': period, 'note': 'Count this physical record once',
    })
    result = contamination_incidents.history(db, period, period)
    assert result['rate']['denominator'] == 1
    assert result['rate']['numerator'] == 1
    assert result['totals']['confirmed_incidents'] == 1
    assert result['items'][0]['record_id'] == item['id']
    filtered = contamination_incidents.history(db, period, period, record_type='agar', stage='ready')
    assert filtered['rate']['denominator'] == filtered['rate']['numerator'] == 1


def test_batch_status_revalidates_atomically_and_replays_request(db):
    first, second = agar(db), agar(db)
    command = {'request_id': str(uuid4()), 'lifecycle': 'ready', 'confirmed': True,
        'items': [{'id': first['id'], 'revision': first['revision']},
                  {'id': second['id'], 'revision': second['revision']}]}
    saved = batch_status.commit(db, command)
    assert len(saved['updated']) == 2
    assert cultures.get_culture(db, first['id'])['lifecycle'] == 'ready'
    assert batch_status.commit(db, command) == saved

    third, fourth = agar(db), agar(db)
    stale = {'request_id': str(uuid4()), 'lifecycle': 'ready', 'confirmed': True,
        'items': [{'id': third['id'], 'revision': third['revision']},
                  {'id': fourth['id'], 'revision': fourth['revision']}]}
    cultures.change_lifecycle(db, third['id'], {'revision': third['revision'], 'confirmed': True, 'lifecycle': 'ready'})
    with pytest.raises(StaleSetting, match='changed or is unavailable'):
        batch_status.commit(db, stale)
    assert cultures.get_culture(db, fourth['id'])['lifecycle'] == 'growing'


def test_room_snapshot_includes_real_status_and_observation_dates(db):
    item = agar(db, status='ready')
    with db.engine.connect() as connection:
        rows = storage_boxes.members(connection, 'chill-box')
    match = next(row for row in rows if row['id'] == item['id'])
    assert match['lifecycle'] == 'ready' and match['status_since']
    assert match['last_observed_on'] is None


def test_legacy_discard_without_reason_stays_unknown_and_does_not_create_incident(db):
    item = agar(db, status='ready')
    discard(db, item, 'accidental_damage', note='A pre-migration note')
    with db.engine.begin() as connection:
        connection.exec_driver_sql("UPDATE culture_event SET discard_reason=NULL WHERE culture_id=? AND new_value='discarded'", (item['id'],))
        recorded_at = connection.exec_driver_sql("SELECT recorded_at FROM culture_event WHERE culture_id=? AND new_value='discarded'", (item['id'],)).scalar_one()
        occurred = datetime.fromisoformat(recorded_at).astimezone().date().isoformat()
    result = contamination_incidents.history(db, occurred, occurred)
    [row] = [value for value in result['items'] if value['record_id'] == item['id']]
    assert row['event_type'] == 'discard' and row['discard_reason'] is None
    assert contamination_incidents.get_record_incidents(db, item['id'])['items'] == []
