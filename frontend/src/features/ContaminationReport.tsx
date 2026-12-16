import { useEffect, useState } from 'react';
import { newRequestId } from '../browser';
import { message, request } from './client';
import { RecordAction, RecordDialog, RecordLink } from './RecordDetailLayout';
import { recordPhoto } from '../linkPhotos';

type Incident = { id: string; record_id: string; observed_on: string; stage_at_detection: string;
  assessment: 'suspected' | 'confirmed'; outcome: string; revision: number; note: string;
  evidence_photo_id: string | null; events: { action: string; recorded_at: string; details_json: string }[] };
type Related = { id: string; code: string; name: string; kind: string; culture_type: string | null; lifecycle: string | null };
type Data = { items: Incident[]; related: { sources: Related[]; descendants: Related[]; shared_source: Related[] } };
const localDate = () => {
  const now = new Date(); return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
};
const newId = newRequestId;

export function ContaminationReport({ id, code, photos }: {
  id: string; code: string; photos: { id: string; imported_at?: string }[];
}) {
  const [data, setData] = useState<Data | null>(null); const [attempt, setAttempt] = useState(0);
  const [open, setOpen] = useState(false); const [date, setDate] = useState(localDate());
  const [assessment, setAssessment] = useState<'suspected' | 'confirmed'>('suspected');
  const [note, setNote] = useState(''); const [photo, setPhoto] = useState('');
  const [error, setError] = useState(''); const [notice, setNotice] = useState(''); const [pending, setPending] = useState(false);
  const active = data?.items.find(item => item.outcome === 'still_monitoring');
  useEffect(() => { const abort = new AbortController(); void request<Data>('records/' + id + '/contamination', 'GET', undefined, abort.signal)
    .then(value => { if (!abort.signal.aborted) setData(value); }).catch(e => { if (!abort.signal.aborted) setError(message(e)); });
    return () => abort.abort(); }, [id, attempt]);
  async function submit(event: React.FormEvent) {
    event.preventDefault(); if (pending) return; setPending(true); setError(''); setNotice('');
    try {
      await request('records/' + id + '/contamination', 'POST', {
        request_id: newId(), incident_id: active?.id ?? null, revision: active?.revision ?? null,
        observed_on: date, assessment, note, evidence_photo_id: photo || null,
      });
      setNotice(active ? 'Contamination report updated.' : 'Contamination reported.'); setOpen(false); setAttempt(v => v + 1);
    } catch (e) { setError(message(e)); } finally { setPending(false); }
  }
  async function resolve(item: Incident) {
    setPending(true); setError('');
    try { await request('contamination/' + item.id + '/resolve', 'PUT', {
      request_id: newId(), revision: item.revision, outcome: 'cleared_after_review', note: 'Cleared after review',
    }); setNotice('Report cleared after review.'); setAttempt(v => v + 1); }
    catch (e) { setError(message(e)); } finally { setPending(false); }
  }
  const href = (item: Related) => item.kind === 'container' ? '#/grows?container=' + item.id : '#/cultures?record=' + item.id;
  return <section className="culture-action contamination-reports" aria-label="Contamination reports">
    <div className="panel-heading"><h3>Contamination</h3>
      <RecordAction label={active ? 'Update report' : 'Report contamination'} photo="attention" disabled={pending} onClick={() => { setOpen(true); setError(''); setDate(active?.observed_on ?? localDate());
        if (active) { setAssessment(active.assessment); setNote(active.note); setPhoto(active.evidence_photo_id ?? ''); }
      }} /></div>
    {error && <p className="notice error" role="alert">{error} <button className="secondary" onClick={() => setAttempt(v => v + 1)}>Reload</button></p>}
    {notice && <p className="notice" role="status">{notice}</p>}
    {open && <RecordDialog title={active ? "Update contamination report" : "Report contamination"} pending={pending} error={error} close={() => setOpen(false)}><form className="settings-content" onSubmit={submit}>
      <label>Observed on<input type="date" required value={date} disabled={pending} onChange={e => setDate(e.target.value)} /></label>
      <label>Assessment<select value={assessment} disabled={pending} onChange={e => setAssessment(e.target.value as typeof assessment)}>
        <option value="suspected">Suspected</option><option value="confirmed">Confirmed</option></select></label>
      {photos.length > 0 && <label>Evidence photo<select value={photo} disabled={pending} onChange={e => setPhoto(e.target.value)}>
        <option value="">No photo linked</option>{photos.map(item => <option key={item.id} value={item.id}>{item.imported_at?.slice(0, 10) ?? 'Photo'} · {item.id.slice(0, 8)}</option>)}
      </select></label>}
      <label>Notes<textarea value={note} maxLength={10000} disabled={pending} onChange={e => setNote(e.target.value)} /></label>
      <div className="feature-toolbar"><button disabled={pending}>{active ? 'Save report' : 'Submit report'}</button>
        <button className="secondary" type="button" disabled={pending} onClick={() => setOpen(false)}>Cancel</button></div>
    </form></RecordDialog>}
    {data?.items.map(item => <article className="incident-item" key={item.id}>
      <h4>{item.assessment === 'confirmed' ? 'Confirmed' : 'Suspected'} · Observed {item.observed_on}</h4>
      <p>Stage at detection: {item.stage_at_detection} · {item.outcome === 'still_monitoring' ? 'Still monitoring'
        : item.outcome === 'cleared_after_review' ? 'Cleared after review' : 'Discarded as contaminated'}</p>
      {item.note && <p>{item.note}</p>}
      {item.outcome === 'still_monitoring' && <button className="secondary" disabled={pending} onClick={() => void resolve(item)}>Clear after review</button>}
      {data.related && (['sources', 'descendants', 'shared_source'] as const).map(group => {
        const entries = data.related[group]; if (!entries.length) return null;
        const title = group === 'shared_source' ? 'Share a direct source (review lead)' : group === 'sources' ? 'Direct sources' : 'Direct descendants';
        return <div key={group}><h4>{title}</h4><ul>{entries.map(record => <li key={record.id}><RecordLink href={href(record)} label={record.code + ' · ' + record.name} photo={recordPhoto({ kind: record.kind, code: record.code })} /></li>)}</ul></div>;
      })}
      <details><summary>Incident history ({item.events.length})</summary><ol>{item.events.map(event => <li key={event.recorded_at + event.action}>{event.action} · {new Date(event.recorded_at).toLocaleString()}</li>)}</ol></details>
    </article>)}
    {!data?.items.length && <p className="panel-copy">No contamination reports recorded for {code}.</p>}
  </section>;
}
