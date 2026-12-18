import { newRequestId } from '../browser';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { message, request } from './client';
import { ContainerConditions } from './BoomRoom';
import { MaterialAlerts } from './ReminderSettings';
import { lifecycleLabels } from './cultureTypes';
import { PhotoThumbnail } from './CultureDetail';
import { printAfterSave, RecordLabels } from './RecordLabels';
import { PhotoComparison } from './PhotoComparison';
import { DeletePhoto } from './DeletePhoto';
import { recipeLink } from './Recipes';
import { LineagePanel } from './Lineage';
import { IconLink } from '../IconLink';
import { RecordAction, RecordLink, RecordDialog, RecordMetrics, RecordCover, RelatedRecords, LatestObservation, recordAge, type Metric } from './RecordDetailLayout';
import { StatusChoices } from './StatusChoices';
import { MaterialDecision } from './MaterialDialogs';
import { ContaminationReport } from './ContaminationReport';

export type ContainerState = 'registered' | 'growing' | 'ready' | 'pinning' | 'fruiting' | 'completed' | 'discarded';
export const openContainerStages = ['registered', 'growing', 'ready', 'pinning', 'fruiting'] as const satisfies readonly ContainerState[];
export type OpenContainerStage = typeof openContainerStages[number];
type Harvest = {
  id: string; occurred_on: string; fresh_g: string | null; dry_g: string | null;
  correction_of: string | null; photo_id: string | null; note: string; superseded: boolean;
  harvest_number: number | null; deleted_at: string | null;
  recorded_at: string; photos: EventPhoto[];
};
type Flush = {
  id: string; sequence: number; started_on: string; note: string; harvests: Harvest[];
  photos: EventPhoto[];
  prints: { id: string; code: string; name: string; archived_at: string | null }[];
};
type Observation = {
  id: string; observed_on: string; note: string; observed_percent: number | null;
  measurements: { metric: string; amount: string; unit: string }[];
};
type Photo = { id: string; observation_id: string | null; imported_at: string; captured_at?: string; caption?: string; width: number; height: number; event_label?: string | null };
type EventPhoto = { id: string; imported_at: string; caption?: string | null; captured_at?: string | null };
export type Container = {
  kind: 'container';
  created_at?: string;
  id: string; code: string; name: string; revision: number; strain_id: string;
  recipe_id: string | null; recipe_name: string | null; ratio: string | null;
  strain_name: string; location: string; lifecycle: ContainerState; archived_at: string | null;
  reference_id: string | null; reference_name: string | null; cover_id: string | null;
  released_at: string | null; review_required: number;
  next_states: ContainerState[]; observations: Observation[]; photos: Photo[]; flushes: Flush[];
  harvest_statistics: { total_fresh_g: string; harvest_count: number; average_fresh_g: string | null };
  timeline: { id: string; event_date: string; kind: string; description: string; values?: string; note?: string; measurements?: string; tab?: string }[];
  history: { revision: number; action: string; previous_value: ContainerState | null;
    new_value: ContainerState | null; reason: string; recorded_at: string }[];
};
export const containerLabels = { ...lifecycleLabels, ready: 'Ready to fruit' };
const tabs = ['Overview', 'Timeline', 'Harvests', 'Environment', 'Observations', 'Photos', 'Lineage', 'History', 'Alerts', 'Contamination'] as const;
const photoPath = (id: string) => '/api/v1/culture-photos/' + id;
export const grams = (amount: string | null) => amount === null ? 'No measurement' : amount + ' g';

export function ContainerDetail({ id, initialTab }: { id: string; initialTab?: string | null }) {
  const [item, setItem] = useState<Container | null>(null);
  const initialView = initialTab === 'Flushes & harvests' ? 'Harvests' : initialTab;
  const [tab, setTab] = useState<typeof tabs[number]>(tabs.includes(initialView as typeof tabs[number]) ? initialView as typeof tabs[number] : 'Overview');
  const [action, setAction] = useState<'observation' | 'photo' | 'status' | 'archive' | null>(null);
  const [harvesting, setHarvesting] = useState(false);
  const [discarding, setDiscarding] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [attempt, setAttempt] = useState(0);
  const requests = useRef(new Map<string, string>());
  const [photoId, setPhotoId] = useState(() => newRequestId());
  const base = 'containers/' + id;

  useEffect(() => {
    const controller = new AbortController();
    request<Container>(base, 'GET', undefined, controller.signal).then(result => {
      if (!controller.signal.aborted) setItem(result);
    }).catch(error => { if (!controller.signal.aborted) setError(message(error)); });
    return () => controller.abort();
  }, [base, attempt]);

  useEffect(() => {
    const view = initialTab === 'Flushes & harvests' ? 'Harvests' : initialTab;
    if (tabs.includes(view as typeof tabs[number])) setTab(view as typeof tabs[number]);
  }, [initialTab, id]);

  async function mutate(path: string, method: string, body: unknown, success: string) {
    if (pending) return false;
    setPending(true);
    setError('');
    setNotice('');
    try {
      setItem(await request<Container>(base + path, method, body));
      setNotice(success);
      setAction(null);
      return true;
    } catch (error) {
      setError(message(error));
      return false;
    } finally { setPending(false); }
  }

  async function save(path: string, fields: Record<string, unknown>, success: string) {
    const id = requests.current.get(path) ?? newRequestId();
    requests.current.set(path, id);
    const saved = await mutate(path, 'POST', { ...fields, request_id: id }, success);
    if (saved) requests.current.delete(path);
    return saved;
  }

  async function observe(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const metric = String(fields.get('metric')).trim();
    const amount = String(fields.get('amount')).trim();
    const unit = String(fields.get('unit')).trim();
    if ((metric || amount || unit) && !(metric && amount && unit)) {
      setError('Enter a measurement name, amount, and unit together.');
      return;
    }
    const percent = fields.get('observed_percent');
    if (await save('/observations', {
      observed_on: fields.get('observed_on'), note: fields.get('note'),
      observed_percent: percent === '' ? null : Number(percent),
      measurements: metric ? [{ metric, amount, unit }] : [],
    }, 'Observation saved.')) form.reset();
  }

  async function attach(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const file = fields.get('photo');
    const observation = fields.get('observation');
    if (!(file instanceof File) || !file.size || file.size > 20 * 1024 * 1024) {
      setError('Choose a photo up to 20 MiB.');
      return;
    }
    if (await mutate('/photos/' + photoId + (observation ? '?observation_id=' + observation : ''),
      'PUT', file, 'Original photo saved.')) {
      form.reset();
      setPhotoId(newRequestId());
    }
  }

  const openAction = (value: typeof action) => { setError(''); setAction(value); };
  const registrationDate = item?.created_at?.slice(0, 10) ?? item?.timeline.find(event => ['registration','registered','created'].includes(event.kind))?.event_date;
  const measurements = item?.flushes.flatMap(f => f.harvests.filter(h => !h.superseded && !h.deleted_at)) ?? [];
  const total = (field: 'fresh_g' | 'dry_g') => {
    const values = measurements.map(h => h[field]).filter((v): v is string => v !== null);
    return values.length ? Number(values.reduce((sum, v) => sum + Number(v), 0).toFixed(3)) + ' g' : 'Not measured';
  };
  const metrics: Metric[] = item ? [
    { label: 'Age', value: recordAge(registrationDate), photo:'records' },
    { label: 'Total harvested', value: grams(item.harvest_statistics.total_fresh_g), photo:'fruiting' },
    { label: 'Harvests', value: item.harvest_statistics.harvest_count, photo:'fruiting' },
    { label: 'Average harvest', value: item.harvest_statistics.average_fresh_g ? grams(item.harvest_statistics.average_fresh_g) : '—', photo:'fruiting' },
    { label: 'Last observation', value: item.observations[0]?.observed_on ?? 'Not recorded', photo:'observation' }
  ] : [];
  return <section className="panel record-detail">
    <div className="panel-heading record-header">
      <RecordLink href="#/grows" label="Back to containers" photo="fruiting" />
      <h2>{item ? item.strain_name + ' · ' + item.code : 'Container details'}</h2>
      {item && <div className="record-status"><span className="badge" data-state={item.lifecycle}>{containerLabels[item.lifecycle]}</span>
        {item.archived_at && <span className="badge neutral">Archived</span>}
        {item.released_at && <span className="badge neutral">Container ID released</span>}</div>}
    </div>
      {error && !action && !harvesting && <div className="notice error" role="alert"><p>{error}</p>
        <button className="secondary" disabled={pending} onClick={() => { setError(''); setAttempt(n => n + 1); }}>Reload container</button></div>}
      {notice && <p className="notice" role="status">{notice}</p>}
      {!item && !error && <p role="status">Loading container…</p>}

      {item && <>
        {discarding && <MaterialDecision<Container> record={item} mode="discard" kind="container"
          close={() => setDiscarding(false)} saved={saved => {
            setItem(saved);
            setDiscarding(false);
            setNotice('Container discarded.');
          }} />}
        {!!item.review_required && <p className="notice" role="status">Source discarded. Review this container in Needs Attention before recording a spore print.</p>}

        <div className="record-action-bar" aria-label="Record actions">
          {!item.archived_at && <><RecordAction label="Log observation" photo="observation" primary disabled={pending} onClick={() => openAction('observation')} />
            <RecordAction label="Add photo" photo="camera" disabled={pending} onClick={() => openAction('photo')} />
          </>}
          {item.lifecycle === 'fruiting' && !item.archived_at && <RecordAction label="Harvest" photo="fruiting" disabled={pending} onClick={() => { setError(''); setHarvesting(true); }} />}
          {!!item.next_states.length && <RecordAction label="Change status" photo="mark-ready" disabled={pending} onClick={() => openAction('status')} />}
          <RecordLabels ids={[item.id]} graphic />
          <RecordAction label="Contamination" photo="attention" disabled={pending} onClick={() => setTab('Contamination')} />
          <details className="record-more"><summary>More actions</summary><div>
            <RecordAction label={item.archived_at ? 'Restore visibility' : 'Archive record'} photo="records" disabled={pending} onClick={() => openAction('archive')} />
          </div></details>
        </div>
        <div className="tabs" aria-label="Container details views">{tabs.map(view =>
          <button key={view} className={view === tab ? 'selected' : ''} aria-pressed={view === tab}
            disabled={pending || harvesting} onClick={() => setTab(view)}>{view}</button>)}</div>

        <div className="settings-content record-content">
          {tab === 'Overview' && <>
            <div className="record-overview">
              <RecordCover photos={item.photos} coverId={item.cover_id} code={item.code} fallback="fruiting" onPhotos={() => setTab('Photos')} />
              <div className="record-detail-facts"><RecordMetrics metrics={metrics} />
                <dl className="culture-details">
                  <dt>Record name</dt><dd>{item.name}</dd>
                  <dt>Strain</dt><dd>{item.strain_name}</dd>
                  {registrationDate && <><dt>Registered</dt><dd>{registrationDate}</dd></>}
                  {item.recipe_id && <><dt>Substrate ratio</dt><dd>{item.ratio || 'Unspecified'}</dd></>}
                  <dt>Location</dt><dd>{item.location || 'Unspecified'}</dd>
                  <dt>Dry harvest total</dt><dd>{total('dry_g')}</dd>
                </dl>
              </div>
            </div>
            <div className="record-overview-bottom">
              <RelatedRecords id={item.id} revision={item.revision}>
                <RecordLink href={'#/collection?strain=' + item.strain_id} label={item.strain_name} photo="reference-book" />
                {item.recipe_id && <RecordLink href={recipeLink('substrate', item.recipe_id)} label={item.recipe_name ?? 'Substrate recipe'} photo="recipe-book" />}
              </RelatedRecords>
              <LatestObservation observation={item.observations[0]} onView={() => setTab('Observations')} />
            </div>
          </>}
        {tab === 'Environment' && <ContainerConditions id={item.id} flushes={item.flushes} />}
        {tab === 'Alerts' && <MaterialAlerts identifier={item.id} />}
        {tab === 'Timeline' && <ContainerTimeline item={item} />}
        {tab === 'Harvests' && <Harvests item={item} pending={pending} mutate={mutate}
          onPhotoSaved={saved => setItem(saved)} />}
        {tab === 'Observations' && <>
          {item.observations.length ? <ol className="culture-history">{item.observations.map(observation =>
            <li key={observation.id}><h3>{observation.observed_on}</h3>
              {observation.observed_percent !== null && <p>Observed progress {observation.observed_percent}%</p>}
              <p className="preserve-text">{observation.note}</p>
              {observation.measurements.map((value, index) =>
                <p key={index}>{value.metric} · {value.amount} {value.unit}</p>)}
              {item.photos.filter(photo => photo.observation_id === observation.id).map(photo =>
                <IconLink key={photo.id} href={photoPath(photo.id)} target="_blank" rel="noreferrer" label="Open observation photo" photo="camera" />)}
            </li>)}</ol> : <p>No observations recorded yet.</p>}
          {!item.archived_at && <RecordAction label="Log observation" photo="observation" disabled={pending} onClick={() => openAction('observation')} />}
        </>}
        {tab === 'Photos' && <>
          <PhotoComparison photos={item.photos} />
          <h3>Lab photos</h3>
          {item.photos.length ? <div className="culture-photo-grid">{item.photos.map((photo, index) =>
            <article className="reference-card" key={photo.id}>
              <PhotoThumbnail id={photo.id} alt={'Lab photo ' + (index + 1) + ' of ' + item.code} originalLabel="Open original photo" />
              <h3>{photo.id === item.cover_id ? 'Cover photo' : 'Container photo'}</h3>
              {photo.event_label && <p>{photo.event_label}</p>}
              <p>{new Date(photo.imported_at).toLocaleString()} · {photo.width} × {photo.height}</p>
              {photo.caption && <p>{photo.caption}</p>}
              {photo.captured_at && <p>Captured {new Date(photo.captured_at).toLocaleString()}</p>}
              {!item.archived_at && photo.id !== item.cover_id && <button className="secondary" disabled={pending} onClick={() =>
                void mutate('/cover/' + photo.id, 'PUT', undefined, 'Cover photo updated.')}>Use as cover</button>}
              {!item.archived_at && <DeletePhoto src={photoPath(photo.id) + '?thumbnail=true'}
                alt={'Lab photo ' + (index + 1) + ' of ' + item.code} disabled={pending}
                onDelete={() => void mutate('/photos/' + photo.id, 'DELETE', undefined, 'Photo deleted.')} />}
            </article>)}</div> : <p>No lab photos attached.</p>}
          {!item.archived_at && <RecordAction label="Add photo" photo="camera" disabled={pending} onClick={() => openAction('photo')} />}
        </>}
        {tab === 'Contamination' && <ContaminationReport id={item.id} code={item.code} photos={item.photos} />}
        {tab === 'Lineage' && <LineagePanel culture={item} cultures={[]} />}
        {tab === 'History' && <ol className="culture-history">
          {item.history.map(event => <li key={event.revision}>
            <h3>{event.action === 'lifecycle' && event.previous_value && event.new_value
              ? containerLabels[event.previous_value] + ' → ' + containerLabels[event.new_value]
              : event.action === 'archive' ? 'Archived' : 'Visibility restored'}</h3>
            <p>{new Date(event.recorded_at).toLocaleString()}</p>
            {event.reason && <p className="preserve-text">{event.reason}</p>}
          </li>)}
          <li><h3>Registered</h3></li>
        </ol>}

        </div>
        {harvesting && <RecordDialog title="Harvest container" close={() => setHarvesting(false)} pending={pending} error={error}><FinishHarvestForm item={item} pending={pending}
          cancel={() => setHarvesting(false)}
          submit={async (query, photos, requestId, moreFlushes) => {
            const saved = await mutate('/harvest?' + query, 'POST', photos[0],
              moreFlushes ? 'Harvest saved. Container is Ready to fruit.' : 'Harvest saved. Container completed.');
            if (saved) {
              for (const file of photos.slice(1)) {
                const photoRequest = newRequestId();
                try {
                  setItem(await request<Container>(`containers/${id}/photos/${photoRequest}?harvest_id=${requestId}`,
                    'PUT', file, undefined, 120000));
                } catch (failure) {
                  setError('Harvest saved, but one or more photos could not be uploaded: ' + message(failure));
                  break;
                }
              }
              setHarvesting(false);
              setTab('Harvests');
            }
          }} /></RecordDialog>}

        {action && <RecordDialog title={{observation:'Log observation',photo:'Add photo',status:'Change status',archive:item.archived_at ? 'Restore visibility' : 'Archive record'}[action]}
          pending={pending} error={error} close={() => setAction(null)}>
          {action === 'observation' && !item.archived_at && <form className="culture-action" onSubmit={event => void observe(event)}>
            <fieldset disabled={pending}><legend>Add an observation</legend>
              <div className="form-grid">
                <label className="field">Observed on<input name="observed_on" type="date" required /></label>
                <label className="field">Observed percent (optional)<input name="observed_percent" type="number" min={0} max={100} /></label>
              </div>
              <div className="field"><label htmlFor="container-observation">Observation note</label>
                <textarea id="container-observation" name="note" maxLength={10000} rows={3} /></div>
              <div className="form-grid">
                <label className="field">Measurement name<input name="metric" maxLength={80} /></label>
                <label className="field">Amount<input name="amount" type="number" step="0.0001" /></label>
                <label className="field">Unit<input name="unit" maxLength={40} /></label>
              </div>
              <p className="muted">Observations leave the container status as it is.</p>
              <button type="submit">Save observation</button>
            </fieldset>
          </form>}
          {action === 'photo' && !item.archived_at && <form className="culture-action" onSubmit={event => void attach(event)}>
            <fieldset disabled={pending}><legend>Attach a lab photo</legend>
              <label className="field">Photo file<input name="photo" type="file" required accept="image/jpeg,image/png,image/webp,image/heic,image/heif"
                onChange={() => setPhotoId(newRequestId())} /></label>
              <div className="field"><label htmlFor="container-photo-observation">Attach to</label>
                <select id="container-photo-observation" name="observation" onChange={() => setPhotoId(newRequestId())}>
                  <option value="">Container</option>
                  {item.observations.map(observation => <option value={observation.id} key={observation.id}>
                    {observation.observed_on} · {observation.note.slice(0, 50)}</option>)}
                </select></div>
              <p className="muted">JPEG, PNG or WebP, up to 20 MiB. Original bytes are preserved.</p>
              <button type="submit">Save photo</button>
            </fieldset>
          </form>}
          {action === 'status' && !!item.next_states.length && <form className="culture-action" onSubmit={event => {
            event.preventDefault();
            const selected = new FormData(event.currentTarget).get('lifecycle');
            const lifecycle = item.next_states.find(state => state === selected);
            if (lifecycle === 'discarded') { setAction(null); setDiscarding(true); }
            else if (lifecycle && window.confirm('Change this container to ' + containerLabels[lifecycle] + '?')) {
              void mutate('/lifecycle', 'PUT', { lifecycle, confirmed: true, revision: item.revision }, 'Container status updated.');
            }
          }}>
            <fieldset disabled={pending}><legend>Change container status</legend>
              <StatusChoices key={item.revision} label="New status" name="lifecycle"
                options={item.next_states} labels={containerLabels} />
              <button type="submit">Confirm status change</button>
            </fieldset>
          </form>}
          {action === 'archive' && <form className="culture-action" onSubmit={async event => {
            event.preventDefault();
            const form = event.currentTarget;
            const archived = !item.archived_at;
            if (!window.confirm(archived ? 'Archive this container and retain its records?' : 'Restore this container to view?')) return;
            const reason = new FormData(form).get('reason');
            if (await mutate('/archive', 'PUT', { archived, reason, confirmed: true, revision: item.revision },
              archived ? 'Container archived.' : 'Container returned to view.')) form.reset();
          }}>
            <fieldset disabled={pending}><legend>{item.archived_at ? 'Restore visibility' : 'Manual archive'}</legend>
              <label className="field">Reason<input name="reason" maxLength={500} required /></label>
              <button className="secondary" type="submit">{item.archived_at ? 'Restore visibility' : 'Archive container'}</button>
            </fieldset>
          </form>}
        </RecordDialog>}
      </>}
  </section>;
}

type Save = (path: string, fields: Record<string, unknown>, success: string) => Promise<boolean>;

function ContainerTimeline({ item }: { item: Container }) {
  return item.timeline.length ? <ol className="culture-history container-timeline">
    {item.timeline.map(event => {
      const tab = event.tab ?? (event.kind === 'status' ? 'History' : 'Overview');
      const link = '#/grows?container=' + encodeURIComponent(item.id) + '&tab=' + encodeURIComponent(tab);
      return <li key={event.id}>
        <time dateTime={event.event_date}>{event.event_date}</time>
        <h3>{event.description}</h3>
        {event.values && <p>{event.values}</p>}
        {event.measurements && <p>{event.measurements}</p>}
        {event.note && <p className="preserve-text">{event.note}</p>}
        <IconLink href={link} label={'Open ' + tab} photo="fruiting" caption />
      </li>;
    })}
  </ol> : <p>No timeline events recorded for this container yet.</p>;
}

function FinishHarvestForm({ item, pending, cancel, submit }: {
  item: Container; pending: boolean; cancel: () => void;
  submit: (query: URLSearchParams, photos: File[], requestId: string, moreFlushes: boolean) => Promise<void>;
}) {
  const [requestId] = useState(() => newRequestId());
  const [revision] = useState(item.revision);
  const [error, setError] = useState('');
  const [moreFlushes, setMoreFlushes] = useState(true);
  const [date] = useState(() => {
    const now = new Date();
    return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  });

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError('');
    const fields = new FormData(event.currentTarget);
    const wet = String(fields.get('fresh_g'));
    const photos = fields.getAll('photos').filter((file): file is File => file instanceof File && !!file.name);
    if (photos.some(photo => !photo.size || photo.size > 20 * 1024 * 1024)) {
      setError('Choose photos up to 20 MiB each.');
      return;
    }
    const query = new URLSearchParams({
      request_id: requestId, revision: String(revision),
      occurred_on: String(fields.get('occurred_on')), more_flushes: String(moreFlushes),
    });
    query.set('fresh_g', wet);
    const note = fields.get('note');
    if (note) query.set('note', String(note));
    await submit(query, photos, requestId, moreFlushes);
  }

  return <form className="culture-action" onSubmit={event => void save(event)}>
    <fieldset disabled={pending}><legend>Harvest details</legend>
      {error && <p className="notice error" role="alert">{error}</p>}
      <div className="form-grid">
        <label className="field">Harvest date<input name="occurred_on" type="date" defaultValue={date} required /></label>
        <label className="field">Fresh weight (g)<input autoFocus name="fresh_g" type="number" min={0} max={999999999.999} step={0.001} required /></label>
      </div>
      <label className="field">Photos (optional)<input name="photos" type="file" multiple
        accept="image/jpeg,image/png,image/webp,image/heic,image/heif" /></label>
      <label className="field">Notes (optional)<textarea name="note" maxLength={10000} rows={3} /></label>
      <label><input type="checkbox" checked={moreFlushes}
        onChange={event => setMoreFlushes(event.target.checked)} /> Expect another flush</label>
      <p className="muted">{moreFlushes ? 'After saving, the container will return to Ready to fruit.' : 'After saving, the container will be Completed and its physical ID released.'}</p>
      <div className="form-actions">
        <button type="submit">{pending ? 'Saving…' : 'Save harvest'}</button>
        <button className="secondary" type="button" onClick={cancel}>Cancel</button>
      </div>
    </fieldset>
  </form>;
}

function Harvests({ item, pending, mutate, onPhotoSaved }: {
  item: Container; pending: boolean;
  mutate: (path: string, method: string, body: unknown, success: string) => Promise<boolean>;
  onPhotoSaved: (item: Container) => void;
}) {
  const [printFlush, setPrintFlush] = useState<string | null>(null);
  const [editor, setEditor] = useState<{ flush: Flush; original?: Harvest } | null>(null);
  const [photoEvent, setPhotoEvent] = useState<string | null>(null);
  const [photoError, setPhotoError] = useState('');
  const canRecordPrint = !item.review_required && item.lifecycle !== 'discarded';

  return <>
    {item.flushes.length ? <ol className="culture-history">{item.flushes.map(flush =>
      <li key={flush.id}>
        <h3>Flush {flush.sequence} · {flush.started_on}</h3>
        {!item.archived_at && <button className="secondary" disabled={pending}
          onClick={() => setPhotoEvent(photoEvent === 'flush:' + flush.id ? null : 'flush:' + flush.id)}>Attach photos to flush</button>}
        {photoEvent === 'flush:' + flush.id && <EventPhotoAttachments container={item} eventKind="flush"
          eventId={flush.id} photos={flush.photos} onSaved={onPhotoSaved} />}
        {flush.photos.map(photo => <div className="grow-event-photo" key={photo.id}>
          <PhotoThumbnail id={photo.id} alt={'Photo attached to flush ' + flush.sequence} originalLabel="Open original photo" />
          {photo.caption && <span>{photo.caption}</span>}
        </div>)}
        {!!flush.prints.length && <ul>{flush.prints.map(print => <li key={print.id}><IconLink
          href={'#/spore-prints?record=' + print.id} photo="spore-print" label={(print.code) + " · " + (print.name) + (print.archived_at ? ' · Archived' : '')} caption /></li>)}</ul>}
        {canRecordPrint && (printFlush === flush.id ? <PrintForm key={flush.id} flush={flush} cancel={() => setPrintFlush(null)} /> :
          <button className="secondary" disabled={pending || !!printFlush} onClick={() => setPrintFlush(flush.id)}>
            Record spore print
          </button>)}
        {flush.note && <p className="preserve-text">{flush.note}</p>}
        {flush.harvests.length ? <div className="harvest-history-list">
          {flush.harvests.map(harvest => harvest.deleted_at ? null : <article className="harvest-history-item" key={harvest.id}>
            <h4>Harvest #{harvest.harvest_number ?? '—'} · {harvest.occurred_on}</h4>
            <p>Fresh {grams(harvest.fresh_g)}{harvest.dry_g !== null ? ' · Dry ' + grams(harvest.dry_g) : ''}</p>
            {harvest.note && <p className="preserve-text">{harvest.note}</p>}
            {harvest.superseded && <p className="muted">Superseded measurement retained in history.</p>}
            <div className="grow-event-photos">{harvest.photos.map(photo => <div className="grow-event-photo" key={photo.id}>
              <PhotoThumbnail id={photo.id} alt={'Harvest photo ' + harvest.occurred_on} originalLabel="Open original photo" />
              {photo.caption && <span>{photo.caption}</span>}
              {!item.archived_at && <label className="field photo-replace">Replace photo<input type="file"
                accept="image/jpeg,image/png,image/webp,image/heic,image/heif" disabled={pending} onChange={async event => {
                  const file = event.target.files?.[0];
                  event.target.value = '';
                  if (!file) return;
                  if (!file.size || file.size > 20 * 1024 * 1024) { setPhotoError('Choose a photo up to 20 MiB.'); return; }
                  setPhotoError('');
                  const replacementId = newRequestId();
                  try {
                    await request<Container>(`containers/${item.id}/photos/${replacementId}?harvest_id=${harvest.id}`,
                      'PUT', file, undefined, 120000);
                    const updated = await request<Container>(`containers/${item.id}/photos/${photo.id}`, 'DELETE');
                    onPhotoSaved(updated);
                  } catch (failure) { setPhotoError(message(failure)); }
                }} /></label>}
              {!item.archived_at && <button className="secondary" disabled={pending} onClick={async () => {
                if (!window.confirm('Remove this harvest photo?')) return;
                await mutate('/photos/' + photo.id, 'DELETE', undefined, 'Harvest photo removed.');
              }}>Remove photo</button>}
            </div>)}</div>
            {photoError && <p className="notice error" role="alert">{photoError}</p>}
            {!item.archived_at && <>
              <button className="secondary" type="button" disabled={pending}
                onClick={() => setPhotoEvent(photoEvent === 'harvest:' + harvest.id ? null : 'harvest:' + harvest.id)}>Add photos</button>
              {!harvest.superseded && <>
                <button className="secondary" disabled={pending || !!editor} onClick={() => setEditor({ flush, original: harvest })}>Edit harvest</button>
                <button className="secondary" disabled={pending || !!editor} onClick={async () => {
                  if (!window.confirm('Delete harvest #' + harvest.harvest_number + '? This will not change the container status.')) return;
                  const saved = await mutate('/harvests/' + harvest.id, 'DELETE', undefined, 'Harvest deleted.');
                  if (saved) setEditor(null);
                }}>Delete harvest</button>
              </>}
            </>}
            {photoEvent === 'harvest:' + harvest.id && <EventPhotoAttachments container={item} eventKind="harvest"
              eventId={harvest.id} photos={harvest.photos} onSaved={onPhotoSaved} />}
            {editor?.original?.id === harvest.id && <HarvestEditForm key={harvest.id} harvest={harvest} pending={pending}
              onSave={async fields => { if (await mutate('/harvests/' + harvest.id, 'PUT', fields, 'Harvest updated.')) setEditor(null); }}
              onClose={() => setEditor(null)} />}
          </article>)}
        </div> : <p>No measurements for this flush yet.</p>}
      </li>)}</ol> : <p>No flushes recorded yet.</p>}
  </>;
}

type QueuedPhoto = { file: File; id: string; caption: string; captured: string;
  status: 'ready' | 'uploading' | 'saved' | 'failed'; error?: string };

function EventPhotoAttachments({ container, eventKind, eventId, photos, onSaved }: {
  container: Container; eventKind: 'flush' | 'harvest'; eventId: string; photos: EventPhoto[];
  onSaved: (item: Container) => void;
}) {
  const [queue, setQueue] = useState<QueuedPhoto[]>([]);
  const [busy, setBusy] = useState(false);
  const label = eventKind === 'flush' ? 'flush' : 'harvest';

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const pending = queue.filter(photo => photo.status === 'ready' || photo.status === 'failed');
    if (!pending.length) return;
    setBusy(true);
    for (const photo of pending) {
      if (!photo.file.size || photo.file.size > 20 * 1024 * 1024) {
        setQueue(current => current.map(row => row.id === photo.id
          ? { ...row, status: 'failed', error: 'Choose a photo up to 20 MiB.' } : row));
        continue;
      }
      setQueue(current => current.map(row => row.id === photo.id ? { ...row, status: 'uploading', error: undefined } : row));
      const params = new URLSearchParams({ [eventKind + '_id']: eventId });
      if (photo.caption.trim()) params.set('caption', photo.caption.trim());
      if (photo.captured) params.set('captured_at', new Date(photo.captured).toISOString());
      try {
        const saved = await request<Container>(`containers/${container.id}/photos/${photo.id}?${params}`,
          'PUT', photo.file, undefined, 120000);
        onSaved(saved);
        setQueue(current => current.map(row => row.id === photo.id ? { ...row, status: 'saved', error: undefined } : row));
      } catch (failure) {
        setQueue(current => current.map(row => row.id === photo.id
          ? { ...row, status: 'failed', error: message(failure) } : row));
      }
    }
    setBusy(false);
  }

  return <section className="culture-action event-photo-attachments">
    <h4>Photos for this {label}</h4>
    {photos.map(photo => <div className="grow-event-photo" key={photo.id}>
      <PhotoThumbnail id={photo.id} alt={'Photo attached to ' + label} originalLabel="Open original photo" />
      <span>{photo.caption || 'No caption'}</span>
      {photo.captured_at && <time>Captured {new Date(photo.captured_at).toLocaleString()}</time>}
    </div>)}
    <form onSubmit={event => void submit(event)}>
      <fieldset disabled={busy}><legend>Choose photos</legend>
        <label className="field">Photo files<input type="file" multiple
          accept="image/jpeg,image/png,image/webp,image/heic,image/heif" onChange={event => {
            const files = Array.from(event.target.files ?? []);
            setQueue(files.map(file => ({ file, id: newRequestId(), caption: '', captured: '', status: 'ready' })));
          }} /></label>
        <p className="muted">JPEG, PNG, WebP, HEIC, or HEIF; each file up to 20 MiB and 30 megapixels. Original files are preserved.</p>
        {queue.map(photo => <div className="event-photo-queue" key={photo.id}>
          <strong>{photo.file.name}</strong> · <span>{photo.status === 'saved' ? 'Uploaded' : photo.status === 'failed' ? 'Failed' : photo.status === 'uploading' ? 'Uploading…' : 'Ready'}</span>
          {photo.status !== 'saved' && <>
            <label className="field">Caption<input maxLength={500} value={photo.caption}
              onChange={event => setQueue(current => current.map(row => row.id === photo.id ? { ...row, caption: event.target.value } : row))} /></label>
            <label className="field">Captured at<input type="datetime-local" value={photo.captured}
              onChange={event => setQueue(current => current.map(row => row.id === photo.id ? { ...row, captured: event.target.value } : row))} /></label>
          </>}
          {photo.error && <p className="notice error" role="alert">{photo.error}</p>}
        </div>)}
        <button type="submit" disabled={busy || !queue.some(photo => photo.status === 'ready' || photo.status === 'failed')}>
          {queue.some(photo => photo.status === 'failed') ? 'Retry failed files' : 'Attach photos'}
        </button>
      </fieldset>
    </form>
  </section>;
}

function PrintForm({ flush, cancel }: { flush: Flush; cancel: () => void }) {
  const [requestId] = useState(() => newRequestId());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const fields = Object.fromEntries(new FormData(event.currentTarget));
    const printLabels = Boolean(fields.print_labels);
    delete fields.print_labels;
    setBusy(true);
    setError('');
    try {
      const result = await request<{ items: { id: string }[] }>('cultures', 'POST', {
        ...fields, request_id: requestId, culture_type: 'spores', form: 'Print', origin: 'Collected from flush',
        flush_id: flush.id,
      });
      if (printLabels) await printAfterSave(result.items.map(item => item.id), requestId);
      window.location.hash = '/spore-prints?record=' + result.items[0].id;
    } catch (error) { setError(message(error)); }
    finally { setBusy(false); }
  }
  return <form className="culture-action" onSubmit={event => void submit(event)}>
    <fieldset disabled={busy}><legend>Spore print from flush {flush.sequence}</legend>
      {error && <p role="alert" className="notice error">{error}</p>}
      <label className="field">Print name<input name="name" maxLength={160} required /></label>
      <label className="field">Collected on<input name="acquired_on" type="date" min={flush.started_on} required /></label>
      <label className="field">Notes (optional)<textarea name="notes" maxLength={10000} /></label>
      <label className="check-field"><input type="checkbox" name="print_labels" />Print labels after saving</label>
      <div className="form-actions"><button type="submit">Save spore print</button>
        <button type="button" className="secondary" onClick={cancel}>Cancel</button></div>
    </fieldset>
  </form>;
}

function HarvestEditForm({ harvest, pending, onSave, onClose }: {
  harvest: Harvest; pending: boolean; onSave: (fields: Record<string, unknown>) => Promise<void>; onClose: () => void;
}) {
  return <form className="culture-action" onSubmit={event => {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    void onSave({ occurred_on: fields.get('occurred_on'), fresh_g: fields.get('fresh_g') || null,
      dry_g: fields.get('dry_g') || null, note: fields.get('note') });
  }}><fieldset disabled={pending}><legend>Edit harvest #{harvest.harvest_number}</legend>
    <div className="form-grid">
      <label className="field">Harvest date<input name="occurred_on" type="date" defaultValue={harvest.occurred_on} required /></label>
      <label className="field">Fresh weight (g)<input name="fresh_g" type="number" min="0" max="999999999.999" step="0.001"
        defaultValue={harvest.fresh_g ?? ''} required /></label>
      <label className="field">Dry weight (g)<input name="dry_g" type="number" min="0" max="999999999.999" step="0.001"
        defaultValue={harvest.dry_g ?? ''} /></label>
    </div>
    <label className="field">Notes<textarea name="note" maxLength={10000} defaultValue={harvest.note} rows={3} /></label>
    <div className="form-actions"><button type="submit">Save changes</button>
      <button className="secondary" type="button" onClick={onClose}>Cancel</button></div>
  </fieldset></form>;
}
