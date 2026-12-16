import { useEffect, useRef, useState, type ReactNode } from 'react';
import { PhotoArtwork, type LinkPhoto } from '../IconLink';
import { recordPhoto } from '../linkPhotos';
import { recordLink, recordLabel, type LineageGraph } from './LineageDiagram';
import { request } from './client';
import './record-detail.css';

export function RecordAction({ label, photo, onClick, disabled, primary }: {
  label: string; photo: LinkPhoto; onClick: () => void; disabled?: boolean; primary?: boolean;
}) {
  return <button type="button" className={'record-action-button' + (primary ? '' : ' secondary')} disabled={disabled} onClick={onClick}>
    <PhotoArtwork photo={photo} className="record-action-art" />{label}</button>;
}
export function RecordLink({ href, label, photo, image, target, rel }: {
  href: string; label: string; photo: LinkPhoto; image?: string | null; target?: string; rel?: string;
}) {
  const [failed, setFailed] = useState(false);
  return <a className="record-graphic-link" href={href} target={target} rel={rel}>
    {image && !failed ? <img alt="" src={image} loading="lazy" onError={() => setFailed(true)} />
      : <PhotoArtwork photo={photo} className="record-action-art" />}
    <span>{label}</span><span aria-hidden="true" className="record-link-arrow">›</span>
  </a>;
}
export function RecordDialog({ title, close, children, pending, error }: {
  title: string; close: () => void; children: ReactNode; pending?: boolean; error?: string;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => { if (dialog?.open) dialog.close(); };
  }, []);
  return <dialog ref={ref} className="record-dialog" aria-label={title} onCancel={event => {
    event.preventDefault(); if (!pending) close();
  }}>
    <header><h2>{title}</h2><button type="button" className="secondary" disabled={pending} onClick={close}>Close</button></header>
    {error && <p role="alert" className="notice error">{error}</p>}
    {children}
  </dialog>;
}
export type Metric = { label: string; value: ReactNode; photo: LinkPhoto; progress?: number };
export function RecordMetrics({ metrics }: { metrics: Metric[] }) {
  return <div className="record-metrics">{metrics.map(metric => <div className="record-metric" key={metric.label}>
    <PhotoArtwork photo={metric.photo} className="record-metric-art" />
    <div><span>{metric.label}</span><strong>{metric.value}</strong>
      {metric.progress != null && <progress max={100} value={Math.max(0, Math.min(100, metric.progress))} aria-label={metric.label} />}</div>
  </div>)}</div>;
}
export function recordAge(date?: string | null) {
  if (!date) return 'Not recorded';
  const start = Date.parse(date.slice(0, 10) + 'T00:00:00Z');
  const now = new Date(); const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  return Number.isFinite(start) && start <= today ? Math.floor((today - start) / 86400000) + ' days' : 'Not recorded';
}
type RecordPhoto = { id: string; imported_at: string };
const photoUrl = (id: string) => '/api/v1/culture-photos/' + id;
export function RecordCover({ photos, coverId, code, fallback, onPhotos }: {
  photos: RecordPhoto[]; coverId: string | null; code: string; fallback: LinkPhoto; onPhotos: () => void;
}) {
  const cover = photos.find(photo => photo.id === coverId) ?? photos[0];
  const [selected, setSelected] = useState<string | null>(null);
  const [failedId, setFailedId] = useState<string | null>(null);
  const shown = photos.find(photo => photo.id === selected) ?? cover;
  return <div className="record-cover">
    {shown && failedId !== shown.id ? <a href={photoUrl(shown.id)} target="_blank" rel="noreferrer" className="record-cover-image" aria-label="Open original record photo">
      <img src={photoUrl(shown.id) + '?thumbnail=true'} alt={'Lab photo of ' + code} onError={() => setFailedId(shown.id)} />
    </a> : <div className="record-cover-image"><PhotoArtwork photo={fallback} className="record-cover-art" />
      <span className="record-cover-note">{shown ? 'Photo unavailable' : 'No lab photos attached · representative image'}</span></div>}
    <div className="record-cover-tools">
      {photos.slice(0, 4).map(photo => <button type="button" className="record-thumb" key={photo.id} aria-pressed={shown?.id === photo.id}
        aria-label={'View photo from ' + photo.imported_at.slice(0, 10)} onClick={() => { setSelected(photo.id); setFailedId(null); }}>
        <img alt="" src={photoUrl(photo.id) + '?thumbnail=true'} loading="lazy" /></button>)}
      <RecordAction label="Open photos" photo="camera" onClick={onPhotos} />
    </div>
  </div>;
}
export function RelatedRecords({ id, children, revision }: { id: string; children?: ReactNode; revision: number }) {
  const [graph, setGraph] = useState<LineageGraph | null>(null);
  const [error, setError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const abort = new AbortController(); setGraph(null); setError(false);
    request<LineageGraph>('lineage/' + id + '?ancestors=1&descendants=1', 'GET', undefined, abort.signal)
      .then(result => { if (!abort.signal.aborted) setGraph(result); }).catch(() => { if (!abort.signal.aborted) setError(true); });
    return () => abort.abort();
  }, [id, revision, attempt]);
  return <section className="record-block"><h3>Related records</h3><div className="record-related">
    {children}
    {graph?.edges.filter(edge => edge.child_id === id || edge.source_id === id).map(edge => {
      const source = edge.child_id === id;
      const node = graph.nodes.find(node => node.id === (source ? edge.source_id : edge.child_id));
      return node && <RecordLink key={edge.id} href={recordLink(node)} photo={recordPhoto(node)}
        image={node.photo_id ? photoUrl(node.photo_id) + '?thumbnail=true' : null}
        label={(edge.certainty === 'possible' ? 'Possible ' : '') + (source ? 'Source: ' : 'Derived: ') + recordLabel(node)} />;
    })}
  </div>{error ? <p className="muted">Related records unavailable. <button className="secondary" onClick={() => setAttempt(n => n + 1)}>Retry</button></p>
    : !graph ? <p role="status" className="muted">Loading related records…</p>
    : !graph.edges.some(edge => edge.child_id === id || edge.source_id === id) ? <p className="muted">No linked source or derived records.</p> : null}
  </section>;
}
export function LatestObservation({ observation, onView }: {
  observation?: { observed_on: string; note: string; observed_percent: number | null; measurements: { metric: string; amount: string; unit: string }[] };
  onView: () => void;
}) {
  return <section className="record-block"><div className="record-block-heading"><h3>Latest observation</h3>
    <RecordAction label="View observations" photo="observation" onClick={onView} /></div>
    {observation ? <><p className="muted">{observation.observed_on}{observation.observed_percent != null ? ' · ' + observation.observed_percent + '% observed' : ''}</p>
      {observation.note && <p className="preserve-text">{observation.note}</p>}
      {observation.measurements.map((m, i) => <p key={i}>{m.metric} · {m.amount} {m.unit}</p>)}</> : <p className="muted">No observations recorded.</p>}
  </section>;
}
