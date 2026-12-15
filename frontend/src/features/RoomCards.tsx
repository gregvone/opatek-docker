import { useMemo, useState } from 'react';
import { newRequestId } from '../browser';
import { message, request } from './client';
import { PhotoArtwork, type LinkPhoto } from '../IconLink';
import { cultureRoute, liquidRoute, syringeLabels, type CultureType } from './cultureTypes';

export type RoomItem = {
  id: string; code: string; strain_id: string; strain_name: string; cover_id: string | null;
  culture_type: CultureType | 'container'; form: string; syringe_content: keyof typeof syringeLabels | null;
  test_locked?: number; revision: number; lifecycle: string; status_since: string | null;
  last_observed_on: string | null; review_required?: number; archived_at?: string | null;
};

const material = {
  agar: ['Agar plate', 'plate'], liquid: ['Liquid culture jar', 'liquid'], spawn: ['Spawn bag', 'grain'],
  container: ['Fruiting container', 'fruiting'], slant: ['Culture slant', 'slant'], spores: ['Spore print', 'spore-print'],
} as const satisfies Record<RoomItem['culture_type'], readonly [string, LinkPhoto]>;

function itemLabel(item: RoomItem) {
  if (item.syringe_content) return syringeLabels[item.syringe_content];
  if (item.culture_type === 'spawn' && item.form.toLowerCase() === 'jar') return 'Spawn jar';
  return material[item.culture_type][0];
}

function itemLink(item: RoomItem) {
  if (item.culture_type === 'container') return '#/grows?container=' + encodeURIComponent(item.id);
  const route = item.culture_type === 'liquid'
    ? liquidRoute(item.syringe_content ? 'syringe' : 'jar') : cultureRoute(item.culture_type);
  return route + '?record=' + encodeURIComponent(item.id);
}

const transitions: Record<string, string[]> = {
  registered: ['growing'], growing: ['ready'], ready: ['consumed','pinning','fruiting'],
  pinning: ['fruiting'], fruiting: ['completed'], stored: ['growing','ready'],
};
const statusLabel: Record<string,string> = { registered:'Registered', growing:'Growing', ready:'Ready', consumed:'Consumed', pinning:'Pinning', fruiting:'Fruiting' };

export function RoomCards({ items, viewKey = 'room', onChanged }: { items: RoomItem[]; viewKey?: string; onChanged?: () => void }) {
  const prefKey = 'opatek-room-display:' + viewKey;
  const [view,setView] = useState<'cards'|'list'>(() => localStorage.getItem(prefKey) === 'list' ? 'list' : 'cards');
  const [selected,setSelected] = useState<string[]>([]); const [target,setTarget] = useState('');
  const [batchRequestId,setBatchRequestId] = useState<string|null>(null);
  const [review,setReview] = useState(false); const [pending,setPending] = useState(false);
  const [error,setError] = useState(''); const [notice,setNotice] = useState('');
  const groups = useMemo(() => {
  const groups = new Map<string, RoomItem[]>();
  for (const item of items) {
    const key = item.strain_id + ':' + itemLabel(item) + ':' + Boolean(item.test_locked);
    const group = groups.get(key);
    if (group) group.push(item);
    else groups.set(key, [item]);
  }

  return groups;
  },[items]);
  const picked = items.filter(item => selected.includes(item.id));
  const eligible = picked.filter(item => !item.archived_at && !item.review_required && !item.test_locked
    && (transitions[item.lifecycle] ?? []).includes(target));
  const excluded = picked.filter(item => !eligible.includes(item));
  const apply = async () => {
    if (!target || eligible.length < 2) return; setPending(true); setError('');
    const requestId=batchRequestId ?? newRequestId(); if(!batchRequestId)setBatchRequestId(requestId);
    try { await request('records/batch-status','POST',{request_id:requestId,lifecycle:target,confirmed:true,
      items:eligible.map(item=>({id:item.id,revision:item.revision}))});
      setNotice(`${eligible.length} records changed to ${statusLabel[target]}.`);setSelected([]);setReview(false);setBatchRequestId(null);onChanged?.();
    } catch(e){setError(message(e));} finally {setPending(false);}
  };
  if (!groups.size) return <p className="room-empty">Empty</p>;
  return <>
    <div className="room-view-tools"><div role="group" aria-label="Record display">
      <button type="button" className={view==='cards'?'selected':'secondary'} aria-pressed={view==='cards'} onClick={()=>{setView('cards');localStorage.setItem(prefKey,'cards')}}>Photo cards</button>
      <button type="button" className={view==='list'?'selected':'secondary'} aria-pressed={view==='list'} onClick={()=>{setView('list');localStorage.setItem(prefKey,'list')}}>List</button>
    </div>{view==='list'&&<span>{items.length} records</span>}</div>
    {error&&<p className="notice error" role="alert">{error}<button className="secondary" onClick={()=>{setReview(false);setBatchRequestId(null);setSelected([]);onChanged?.()}}>Reload records</button></p>}{notice&&<p className="notice" role="status">{notice}</p>}
    {view==='list' && <div className="batch-toolbar"><label>Select record status<select value={target} disabled={review} onChange={e=>setTarget(e.target.value)}>
      <option value="">Choose action</option>{['growing','ready','consumed','pinning','fruiting'].map(x=><option key={x} value={x}>{statusLabel[x]}</option>)}</select></label>
      <span>{selected.length} selected · {eligible.length} eligible{excluded.length?` · ${excluded.length} unavailable`:''}</span>
      <button className="secondary" disabled={pending||review||eligible.length<2||!target} onClick={()=>{setBatchRequestId(newRequestId());setError('');setReview(true)}}>Review batch</button>
      {selected.length>0&&<button className="secondary" disabled={review} onClick={()=>setSelected([])}>Clear selection</button>}
    </div>}
    {review&&<section className="batch-review" aria-label="Review batch update">
      <h3>Review status update</h3><p>Change {eligible.length} selected records to {statusLabel[target]} as one operation. If any record changed, none will be updated.</p>
      <ul>{eligible.map(item=><li key={item.id}>{item.code} · {item.strain_name} · {statusLabel[item.lifecycle]}</li>)}</ul>
      {!!excluded.length&&<><h4>Not included</h4><ul>{excluded.map(item=><li key={item.id}>{item.code} · {item.strain_name} · unavailable for {statusLabel[target]}</li>)}</ul></>}
      <button disabled={pending} onClick={()=>void apply()}>Apply to {eligible.length} records</button>
      <button className="secondary" disabled={pending} onClick={()=>{setReview(false);setBatchRequestId(null);setError('')}}>Cancel</button>
    </section>}
    {view==='list' ? <div className="room-list">{[...groups].map(([key,group])=><details className="room-list-group" key={key}>
      <summary><strong>{group[0].strain_name} · {itemLabel(group[0])}</strong><span>{group.length} records</span></summary>
      <ul>{group.map(record=>{const day=record.status_since?Math.max(0,Math.floor((Date.now()-new Date(record.status_since).getTime())/86400000)):null;
        return <li key={record.id}><label className="room-select"><input type="checkbox" checked={selected.includes(record.id)}
          disabled={review} onChange={e=>setSelected(previous=>e.target.checked?[...previous,record.id]:previous.filter(id=>id!==record.id))}/><span className="sr-only">Select {record.code}</span></label>
          <a href={itemLink(record)}><strong>{record.strain_name}</strong><span>{record.code} · {itemLabel(record)}</span></a>
          <span>{statusLabel[record.lifecycle] ?? record.lifecycle}{day===null?' · days unavailable':` · ${day} day(s)`}</span>
          <span>Last observation {record.last_observed_on ?? 'unavailable'}</span>
        </li>})}</ul></details>)}</div>
      : <div className="room-cards">
    {[...groups].map(([key, group]) => {
      const item = group[0];
      const releaseStatus = item.test_locked ? 'Awaiting test release' : '';
      const cover = group.find(record => record.cover_id)?.cover_id;
      const count = group.length;
      const contents = <>
        <span className="room-card-image">
          {cover ? <img src={'/api/v1/culture-photos/' + cover + '?thumbnail=true'} alt="" loading="lazy" />
            : <PhotoArtwork photo={item.syringe_content ? 'syringes' : material[item.culture_type][1]} className="room-card-art" />}
          {count > 1 && <span className="room-card-count">×{count}</span>}
        </span>
        <strong>{item.strain_name}</strong>
        <small>{itemLabel(item)}</small>
        {releaseStatus && <small>{releaseStatus}</small>}
      </>;
      return <article className="room-card" key={key}>
        {count === 1
          ? <a className="room-card-summary" href={itemLink(item)}
            aria-label={[item.strain_name, itemLabel(item), item.code, releaseStatus].filter(Boolean).join(' ')}>{contents}</a>
          : <details>
            <summary className="room-card-summary">{contents}</summary>
            <ul className="room-card-records">
              {group.map(record => <li key={record.id}><a href={itemLink(record)}>{record.code}</a></li>)}
            </ul>
          </details>}
      </article>;
    })}
    </div>}
  </>;
}
