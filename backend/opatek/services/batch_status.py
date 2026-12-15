"""Revalidate and apply a reviewed multi-record lifecycle change atomically."""
import hashlib, json
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import text
from opatek.persistence.database import StaleSetting
from opatek.services.collection import stamp
from opatek.services.cultures import _get, _next_states, _record_change
from opatek.services.grows import NEXT_STATES, _container_event, _touch_record, get_container_row


class Selection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: UUID
    revision: int = Field(strict=True, ge=1)

class BatchStatus(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID
    lifecycle: Literal['growing','ready','consumed','pinning','fruiting']
    items: list[Selection] = Field(min_length=2, max_length=100)
    confirmed: StrictBool


def commit(database, body):
    command = BatchStatus.model_validate(body)
    if not command.confirmed: raise ValueError('Review and confirm the selected records before saving.')
    ids = [str(item.id) for item in command.items]
    if len(set(ids)) != len(ids): raise ValueError('Select each record once.')
    payload = {'lifecycle': command.lifecycle, 'items': sorted((str(i.id),i.revision) for i in command.items)}
    signature = hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    with database.write() as connection:
        saved = connection.execute(text('SELECT payload_hash,result_json FROM batch_status_request WHERE request_id=:id'),
                                   {'id':str(command.request_id)}).first()
        if saved:
            if saved.payload_hash != signature: raise StaleSetting('This request ID belongs to a different batch.')
            return json.loads(saved.result_json)
        prepared=[]
        for selection in command.items:
            identifier=str(selection.id)
            row=connection.execute(text('SELECT 1 FROM culture WHERE record_id=:id'),{'id':identifier}).first()
            if row:
                record=_get(connection,identifier)
                if record['revision']!=selection.revision or record['archived_at'] or record['review_required']:
                    raise StaleSetting('A selected record changed or is unavailable. Reload and review the whole selection.')
                if command.lifecycle not in _next_states(record):
                    raise StaleSetting(record['code']+' cannot change to that status. No records were changed.')
                prepared.append(('culture',record))
            else:
                try: record=get_container_row(connection,identifier)
                except KeyError: raise StaleSetting('A selected record no longer exists. No records were changed.') from None
                if record['revision']!=selection.revision or record['archived_at'] or record['review_required']:
                    raise StaleSetting('A selected record changed or is unavailable. Reload and review the whole selection.')
                if command.lifecycle not in NEXT_STATES[record['lifecycle']]:
                    raise StaleSetting(record['code']+' cannot change to that status. No records were changed.')
                prepared.append(('container',record))
        now=stamp()
        for kind,record in prepared:
            if kind=='culture':
                connection.execute(text('UPDATE culture SET lifecycle=:state WHERE record_id=:id'),
                                   {'state':command.lifecycle,'id':record['id']})
                _record_change(connection,record['id'],record['revision'],now,'lifecycle',record['lifecycle'],command.lifecycle)
            else:
                connection.execute(text('UPDATE container SET lifecycle=:state WHERE record_id=:id'),
                                   {'state':command.lifecycle,'id':record['id']})
                _container_event(connection,record,'lifecycle',record['lifecycle'],command.lifecycle,'Batch status update',now)
                _touch_record(connection,record['id'],now,revise=True)
        result={'updated':[{'id':r['id'],'code':r['code'],'revision':r['revision']+1} for _,r in prepared],
                'lifecycle':command.lifecycle}
        connection.execute(text('INSERT INTO batch_status_request(request_id,payload_hash,result_json,recorded_at) VALUES(:id,:hash,:result,:now)'),
                           {'id':str(command.request_id),'hash':signature,'result':json.dumps(result),'now':now})
        return result
