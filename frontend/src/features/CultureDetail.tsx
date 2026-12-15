import { newRequestId } from '../browser';
import { CultureReminder, MaterialAlerts } from './ReminderSettings';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { recipeCategories, recipeLink } from './Recipes';
import { cultureRoute, cultureTypes, liquidRoute, lifecycleLabels, materialLabel, type Culture, type Lifecycle } from './cultureTypes';
import { message, request } from './client';
import { LineagePanel } from './Lineage';
import { eligibleCreationSource } from './LineageSources';
import { IconLink, PhotoArtwork } from '../IconLink';
import { recordPhoto } from '../linkPhotos';
import { StatusChoices } from './StatusChoices';

type Measurement = { metric: string; amount: string; unit: string };
type Observation = { id: string; observed_on: string; note: string; observed_percent: number | null; measurements: Measurement[] };
import { RecordLabels } from './RecordLabels';
import { PhotoComparison } from './PhotoComparison';
import { DeletePhoto } from './DeletePhoto';
import { MaterialDecision, StartCultureTest } from './MaterialDialogs';
import { ContaminationReport } from './ContaminationReport';

type Photo = { id: string; observation_id: string | null; imported_at: string; captured_at?: string; caption?: string; width: number; height: number };
type CultureEvent = {
  revision: number; action: 'lifecycle' | 'archive' | 'restore'; previous_value: string | null;
  new_value: string | null; reason: string; recorded_at: string;
  discard_reason: 'contaminated' | 'accidental_damage' | 'other' | 'used_for_transfer' | null;
};
type TestPlate = { id: string; code: string; result: 'pass' | 'fail' | null; lifecycle: Lifecycle; review_required: number;
  transfer_discarded: number };

function testPlateStatus(plate: TestPlate) {
  const result = plate.result === 'pass' ? 'Pass' : plate.result === 'fail' ? 'Fail' : 'Pending';
  if (plate.transfer_discarded) return result + ' · Used for transfer';
  if (plate.lifecycle === 'discarded') return 'Discarded';
  return plate.review_required ? 'Needs review' : result;
}
const jarTestOutcomes = { passed: 'Passed', retested: 'Replaced by retest', discarded: 'Jar discarded' };
type Detail = Culture & {
  observations: Observation[];
  photos: Photo[];
  history: CultureEvent[];
  next_states: Lifecycle[];
  draws: { per_item_ml: number; quantity: number; recorded_at: string }[];
  syringe_usage: { id: string; used_ml: number; recorded_at: string }[];
  can_discard: boolean;
  test_result: 'pass' | 'fail' | null;
  test_source_jar_id?: string | null;
  test_result_editable: boolean;
  test_syringes?: { id: string; code: string; released_at: string | null }[];
  jar_tests?: { id: string; plate_count: number; outcome: keyof typeof jarTestOutcomes | null;
    recorded_at: string; failed_at: string | null; failed_attempt_count: number;
    failed_plate_count: number; plates: TestPlate[] }[];
  test_batch: {
    plate_count: number; released_at: string | null; can_release: boolean;
    plates: TestPlate[];
  } | null;
};
const views = ['Overview', 'Observations', 'Photos', 'Lineage', 'History', 'Reminders'] as const;
const photoPath = (id: string) => '/api/v1/culture-photos/' + id;

export function PhotoThumbnail({ id, alt, originalLabel }: { id: string; alt: string; originalLabel?: string }) {
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const original = photoPath(id);
  if (failed) return <div className="photo-placeholder">
    <span>Thumbnail unavailable</span><button className="secondary" onClick={() => {
      setAttempt(value => value + 1); setFailed(false);
    }}>Retry thumbnail</button>
    {originalLabel && <IconLink href={original} target="_blank" rel="noreferrer" label={originalLabel} photo="camera" />}
  </div>;

  const photo = <img className="culture-thumbnail" src={original + '?thumbnail=true&attempt=' + attempt}
    onError={() => setFailed(true)} alt={alt} loading="lazy" />;
  return originalLabel ? <a className="reference-image-link" href={original} target="_blank" rel="noreferrer"
    aria-label={originalLabel} title={originalLabel}>{photo}</a> : photo;
}

export function CultureDetail({ id, cultures, logObservation, onClose, onChanged, onCreate, onDeleted, onRefreshList }: {
  id: string;
  cultures: Culture[];
  logObservation?: boolean;
  onClose: () => void;
  onChanged: (record: Culture) => void;
  onCreate: (record: Culture) => void;
  onDeleted: (id: string, cleanupPending: boolean) => void;
  onRefreshList: () => void;
}) {
  const [detail, setDetail] = useState<Detail | null>(null);
  const [view, setView] = useState<typeof views[number]>(logObservation ? 'Observations' : 'Overview');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [pending, setPending] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [observationId, setObservationId] = useState(() => newRequestId());
  const [photoId, setPhotoId] = useState(() => newRequestId());
  const [usageId, setUsageId] = useState(() => newRequestId());
  const [materialAction, setMaterialAction] = useState<'test' | 'discard' | 'delete' | null>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const observationDate = useRef<HTMLInputElement>(null);
  const focusObservation = useRef(false);
  const base = 'cultures/' + id;

  useEffect(() => { title.current?.focus(); }, []);
  const canLogObservation = Boolean(detail && !detail.archived_at);
  useEffect(() => {
    if (view === 'Observations' && canLogObservation && (logObservation || focusObservation.current)) {
      observationDate.current?.focus();
      focusObservation.current = false;
    }
  }, [logObservation, canLogObservation, view]);
  useEffect(() => {
    const controller = new AbortController();
    setError('');
    request<Detail>(base, 'GET', undefined, controller.signal).then(value => {
      if (!controller.signal.aborted) setDetail(value);
    }).catch(error => {
      if (!controller.signal.aborted) setError(message(error));
    });
    return () => controller.abort();
  }, [base, attempt]);

  async function mutate(path: string, method: string, success: string, body?: unknown) {
    if (pending) return false;
    setPending(true);
    setError('');
    setNotice('');
    try {
      const saved = await request<Detail>(base + path, method, body);
      setDetail(saved);
      onChanged(saved);
      setNotice(success);
      return true;
    } catch (error) {
      setError(message(error));
      return false;
    } finally {
      setPending(false);
    }
  }

  async function saveObservation(event: FormEvent<HTMLFormElement>) {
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
    if (await mutate('/observations', 'POST', 'Observation saved.', {
      request_id: observationId, observed_on: fields.get('observed_on'), note: fields.get('note'),
      observed_percent: percent === '' ? null : Number(percent),
      measurements: metric ? [{ metric, amount, unit }] : [],
    })) {
      form.reset();
      setObservationId(newRequestId());
    }
  }

  async function attachPhoto(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const file = fields.get('photo');
    const observation = fields.get('observation');
    if (!(file instanceof File) || file.size === 0 || file.size > 20 * 1024 * 1024) {
      setError('Choose a photo up to 20 MiB.');
      return;
    }
    if (await mutate('/photos/' + photoId + (observation ? '?observation_id=' + observation : ''),
      'PUT', 'Original photo saved.', file)) {
      form.reset();
      setPhotoId(newRequestId());
    }
  }

  const destinations = detail ? [
    { key: 'agar', label: 'Agar', photo: 'plate', route: cultureRoute('agar'), eligible: eligibleCreationSource(detail, 'agar') },
    { key: 'jar', label: 'Liquid culture jar', photo: 'liquid', route: liquidRoute('jar'), eligible: eligibleCreationSource(detail, 'liquid', 'jar') },
    { key: 'syringe', label: 'Liquid culture syringe', photo: 'syringes', route: liquidRoute('syringe'), eligible: eligibleCreationSource(detail, 'liquid', 'syringe') },
    { key: 'slant', label: 'Culture slant', photo: 'slant', route: cultureRoute('slant'), eligible: eligibleCreationSource(detail, 'slant') },
    { key: 'spawn', label: 'Spawn bag', photo: 'grain', route: cultureRoute('spawn'), eligible: eligibleCreationSource(detail, 'spawn') },
    { key: 'container', label: 'Fruiting container', photo: 'fruiting', route: '#/grows', eligible: eligibleCreationSource(detail, 'container') },
  ] as const : [];
  const eligibleDestinations = detail?.is_test_plate ? [] : destinations.filter(option => option.eligible);
  const canTest = detail?.culture_type === 'liquid' && detail.form.toLowerCase() === 'jar'
    && (detail.lifecycle === 'growing' || detail.lifecycle === 'ready' || !!detail.needs_retest)
    && !detail.archived_at && !detail.review_required;
  const canDelete = detail?.culture_type === 'agar' || (detail?.culture_type === 'liquid'
    && ['jar', 'syringe'].includes(detail.form.toLowerCase()));
  const cover = detail?.photos.find(photo => photo.id === detail.cover_id) ?? detail?.photos[0];
  const photoDate = (photo: Photo) => detail?.observations.find(item => item.id === photo.observation_id)?.observed_on
    ?? photo.imported_at.slice(0, 10);

  return <section className="panel culture-overview-panel">
    <div className="panel-heading record-hero">
      <div>
        <h2 ref={title} tabIndex={-1}>{detail ? detail.strain_name || detail.name : 'Culture details'}</h2>
        {detail && <p className="record-hero-meta">
          <span>{detail.code} · {detail.name}</span>
          <span className="dashboard-state">{detail.test_locked && detail.lifecycle === 'ready'
            ? 'Test syringe · Awaiting release' : lifecycleLabels[detail.lifecycle]}</span>
        </p>}
      </div>
      <div className="record-hero-actions">
        {canTest && <button disabled={pending} onClick={() => setMaterialAction('test')}>{detail.needs_retest ? 'Retest' : 'Test'}</button>}
        {canLogObservation && <button disabled={pending} onClick={() => {
          if (view === 'Observations') observationDate.current?.focus();
          else { focusObservation.current = true; setView('Observations'); }
        }}>Log observation</button>}
        {canLogObservation && <button className="secondary" disabled={pending} onClick={() => setView('Photos')}>Add photo</button>}
        <button className="secondary" disabled={pending} onClick={onClose}>Close details</button>
      </div>
    </div>
    {error && <div className="notice error" role="alert"><p>{error}</p>
      <button className="secondary" disabled={pending} onClick={() => setAttempt(value => value + 1)}>Reload culture details</button>
    </div>}
    {notice && <p className="notice" role="status">{notice}</p>}
    {!detail && !error && <p className="feature-message" role="status">Loading details…</p>}
    {detail && <>
      <ContaminationReport id={detail.id} code={detail.code} photos={detail.photos} />
      {materialAction === 'test' && <StartCultureTest<Detail> jar={detail} retest={!!detail.needs_retest} close={() => setMaterialAction(null)} saved={result => {
        setDetail(result.source); onChanged(result.source); onRefreshList(); setMaterialAction(null);
        setView('Overview');
        setNotice(`Created ${result.items.length} agar test plate(s).`);
      }} />}
      {materialAction === 'discard' && <MaterialDecision<Detail> record={detail} mode="discard" close={() => setMaterialAction(null)} saved={record => {
        setDetail(record); onChanged(record); onRefreshList(); setMaterialAction(null);
        const reason = record.history.find(event => event.action === 'lifecycle' && event.new_value === 'discarded')?.discard_reason;
        const labels = { contaminated: 'Contaminated', accidental_damage: 'Accidental damage', other: 'Other',
          used_for_transfer: 'Used for transfer' };
        setNotice('Discarded' + (reason ? ' · ' + labels[reason] : '') + (reason === 'contaminated'
          ? '. Check Needs Attention for affected records.' : '.'));
      }} />}
      {materialAction === 'delete' && <MaterialDecision<{ media_cleanup_pending: boolean }> record={detail} mode="delete"
        close={() => setMaterialAction(null)} saved={result => onDeleted(detail.id, result.media_cleanup_pending)} />}
      {!!detail.review_required && <p className="notice" role="status">Source discarded. Review this item in Needs Attention before use.</p>}
      {!!detail.deleted_source_count && <p className="muted">{detail.deleted_source_count === 1 ? 'Source deleted.' : `${detail.deleted_source_count} sources deleted.`}</p>}
      <RecordLabels ids={[detail.id]} />
      {(detail.archived_at || (detail.syringe_content && detail.remaining_ml === 0) || !!eligibleDestinations.length) && <div className="feature-toolbar record-secondary-actions">
        {detail.archived_at && <span className="badge neutral">Archived</span>}
        {detail.syringe_content && detail.remaining_ml === 0 && <span className="badge neutral">Empty</span>}
        {!!eligibleDestinations.length && <details>
          <summary>Create From This</summary>
          <ul className="form-actions creation-destinations">
            {eligibleDestinations.map(option => <li key={option.key}><IconLink
              href={option.route + '?create=' + (option.key === 'container' ? 'container' : 'from')
                + '&source=' + encodeURIComponent(detail.id)} label={option.label} photo={option.photo} /></li>)}
            {detail.culture_type === 'agar' && eligibleCreationSource(detail, 'agar') && <li>
              <button className="secondary" disabled={pending} onClick={() => onCreate(detail)}>Register with multiple sources</button>
            </li>}
          </ul>
        </details>}
      </div>}
      <div className="tabs" aria-label="Culture details views">{views.filter(value => value !== 'Reminders' || !detail.syringe_content).map(value =>
        <button key={value} className={view === value ? 'selected' : ''} aria-pressed={view === value}
          disabled={pending} onClick={() => setView(value)}>{value}</button>)}</div>
      <div className="settings-content record-content">
        {view === 'Overview' && <>
          {!!detail.jar_tests?.length && <div className="culture-action">
            <h3>Agar contamination tests</h3>
            {detail.jar_tests.map(test => <details key={test.id} open={test.outcome == null}>
              <summary>{new Date(test.recorded_at).toLocaleString()}
                {test.failed_at ? ` · ${test.failed_plate_count} of ${test.plate_count} plates failed` : ''}
                {' · '}{test.outcome ? jarTestOutcomes[test.outcome]
                  : detail.needs_retest ? 'Needs retest' : 'In progress'}</summary>
              <ul>{test.plates.map(plate => <li key={plate.id}>
                <a href={'#/cultures?record=' + plate.id}>{plate.code} · Test plate</a>
                {' · '}{testPlateStatus(plate)}
              </li>)}</ul>
              {test.plates.length < test.plate_count && <p>A test plate was deleted.</p>}
            </details>)}
          </div>}
          {!!detail.test_syringes?.length && <div className="culture-action">
            <h3>Contamination tests</h3>
            <ul>{detail.test_syringes.map(syringe => <li key={syringe.id}>
              <a href={'#/cultures?record=' + syringe.id}>{syringe.code} · Test syringe</a>
              {' · '}{syringe.released_at ? 'Released' : 'Awaiting release'}
            </li>)}</ul>
          </div>}
          {!!detail.is_test_plate && <div className="culture-action">
            <h3>Contamination test plate</h3>
            <p>Result: {detail.test_result === 'pass' ? 'Pass' : detail.test_result === 'fail' ? 'Fail' : 'Pending'}</p>
            {detail.test_source_jar_id && <p><a href={'#/cultures?record=' + detail.test_source_jar_id}>Open source jar</a></p>}
            <div className="form-actions">
              {detail.test_result_editable && (['pass', 'fail'] as const).map(result => <button key={result} className="secondary"
                disabled={pending || detail.test_result === result} onClick={() => void mutate('/test-result', 'PUT', 'Test result saved.', {
                  revision: detail.revision, confirmed: true, result,
                }).then(changed => { if (changed) onRefreshList(); })}>{result === 'pass' ? 'Mark Pass' : 'Mark Fail'}</button>)}
              {eligibleCreationSource(detail, 'agar') && <IconLink
                href={cultureRoute('agar') + '?create=from&source=' + detail.id}
                label="Create normal agar plate" photo="plate" caption />}
            </div>
          </div>}
          {detail.test_batch && <div className="culture-action">
            <h3>Test syringe</h3>
            <p>{detail.test_batch.released_at ? 'Released for use.' : 'All test plates must pass before you can release this syringe.'}</p>
            <ul>{detail.test_batch.plates.map(plate => <li key={plate.id}>
              <a href={'#/cultures?record=' + plate.id}>{plate.code} · Test plate</a>{' · '}
              {testPlateStatus(plate)}
            </li>)}</ul>
            {detail.test_batch.plates.length < detail.test_batch.plate_count && <p>A test plate was deleted.</p>}
            {!detail.test_batch.released_at && <button disabled={pending || !detail.test_batch.can_release}
              onClick={() => void mutate('/release-test-syringe', 'POST', 'Syringe released for use.', {
                revision: detail.revision, confirmed: true,
              })}>Release for use</button>}
          </div>}
          <div className="record-overview-grid">
            <div className="record-overview-photos">
              {cover ? <>
                <PhotoThumbnail key={cover.id} id={cover.id} alt={'Lab cover photo of ' + detail.code}
                  originalLabel="Open original cover photo" />
                {detail.photos.length > 1 && <ul className="record-photo-strip" aria-label="Recent record photos">
                  {detail.photos.slice(0, 4).map(photo => <li key={photo.id}>
                    <PhotoThumbnail id={photo.id} alt={'Lab photo of ' + detail.code + ' from ' + photoDate(photo)}
                      originalLabel={'Open original photo from ' + photoDate(photo)} />
                    <time dateTime={photoDate(photo)}>{photoDate(photo)}</time>
                  </li>)}
                </ul>}
              </> : <div className="record-cover-empty">
                <PhotoArtwork photo={recordPhoto(detail)} className="record-photo-fallback" />
                <p>No lab photos attached.</p>
                <button className="secondary" onClick={() => setView('Photos')}>Open photos</button>
              </div>}
            </div>
            <div className="record-overview-summary">
              <h3>Record details</h3>
              <dl className="culture-details">
                <dt>Record name</dt><dd>{detail.name}</dd>
                <dt>Last observation</dt><dd>{detail.observations[0]?.observed_on ?? 'None recorded'}</dd>
                <dt>Type</dt><dd>{cultureTypes[detail.culture_type]}</dd>
              </dl>
              <h3>Recent observations</h3>
              {detail.observations.length ? <ul className="record-observation-list">
                {detail.observations.slice(0, 3).map(observation =>
                  <li key={observation.id}><time dateTime={observation.observed_on}>{observation.observed_on}</time>
                    {observation.note && <span>{observation.note}</span>}</li>)}
              </ul> : <p>No observations recorded yet.</p>}
            </div>
          </div>
          <dl className="culture-details">
            <dt>Strain</dt><dd><IconLink href={'#/collection?strain=' + detail.strain_id} label={detail.strain_name} photo="reference-book" caption /></dd>
            <dt>Type and form</dt><dd>{detail.syringe_content ? materialLabel(detail) : cultureTypes[detail.culture_type] + ' · ' + detail.form}</dd>
            <dt>Acquired on</dt><dd>{detail.acquired_on}</dd>
            {detail.recipe_id && (detail.culture_type === 'agar' || detail.culture_type === 'liquid' || detail.culture_type === 'spawn') &&
              <><dt>{recipeCategories[detail.culture_type]}</dt><dd><IconLink
                href={recipeLink(detail.culture_type, detail.recipe_id)} label={detail.recipe_name ?? 'Open recipe'} photo="recipe-book" caption /></dd></>}
            {detail.flush_container_id && <><dt>Collected from</dt><dd><IconLink
              href={'#/grows?container=' + detail.flush_container_id} label={(detail.flush_container_code) + " · Flush " + (detail.flush_sequence)} photo="fruiting" caption /></dd></>}
            {detail.culture_type === 'liquid' && <><dt>Remaining liquid</dt><dd>
              {detail.remaining_ml === null ? 'Unmeasured' : detail.remaining_ml + ' mL'}
            </dd>{detail.form.toLowerCase() === 'jar' && <><dt>Jar capacity</dt><dd>
              {detail.capacity_ml === null ? 'Unmeasured' : detail.capacity_ml + ' mL'}
            </dd></>}</>}
            <dt>Origin</dt><dd>{detail.origin}</dd>
            <dt>Supplier</dt><dd>{detail.supplier || 'Unspecified'}</dd>
            <dt>Location</dt><dd>{detail.location || 'Unspecified'}</dd>
            {detail.inventory_activity_id && <><dt>Inventory effects</dt><dd>
              <IconLink href="#/inventory?history=1" label="View inventory movement history" photo="inventory" />
              {detail.inventory_correction_id && <p>Stock effects corrected.</p>}
            </dd></>}
            <dt>Registration notes</dt><dd className="preserve-text">{detail.notes || 'None recorded'}</dd>
          </dl>
          {detail.culture_type === 'liquid' && !detail.archived_at
            && (!detail.syringe_content || (detail.lifecycle === 'ready' && detail.remaining_ml === null))
            && <form className="culture-action" key={'volume-' + detail.revision}
            onSubmit={event => {
              event.preventDefault();
              const fields = new FormData(event.currentTarget);
              void mutate('/volume', 'PUT', 'Volume saved.', {
                revision: detail.revision, remaining_ml: fields.get('remaining_ml'), capacity_ml: fields.get('capacity_ml'),
              });
            }}>
            <fieldset disabled={pending}><legend>Record measured volume</legend>
              {detail.form.toLowerCase() === 'jar' && <label className="field">Jar capacity (mL)
                <input name="capacity_ml" required type="number" min="0.001" max={100000} step="0.001" defaultValue={detail.capacity_ml ?? ''} />
              </label>}
              <label className="field">Remaining liquid (mL)
                <input name="remaining_ml" required type="number" min={0} max={100000} step="0.001" defaultValue={detail.remaining_ml ?? ''} />
              </label>
              <button type="submit">Save measured volume</button>
            </fieldset>
          </form>}
          {detail.syringe_content && !detail.archived_at && detail.lifecycle === 'ready'
            && !detail.test_locked && !detail.review_required && detail.remaining_ml !== null && detail.remaining_ml > 0 &&
            <form className="culture-action" key={'usage-' + detail.revision} onSubmit={async event => {
              event.preventDefault();
              const amount = new FormData(event.currentTarget).get('used_ml');
              if (await mutate('/syringe-usage', 'POST', 'Usage saved.', {
                request_id: usageId, revision: detail.revision, used_ml: amount,
              })) setUsageId(newRequestId());
            }}>
              <fieldset disabled={pending}><legend>Record syringe usage</legend>
                <label className="field">Amount used (mL)
                  <input type="number" name="used_ml" required min="0.001" max={detail.remaining_ml} step="0.001" />
                </label>
                <button type="submit">Save usage</button>
              </fieldset>
            </form>}
          {detail.syringe_content && !!detail.syringe_usage.length && <details><summary>Usage history</summary><ul>
            {detail.syringe_usage.map(entry => <li key={entry.id}>
              {entry.recorded_at.slice(0, 10)} · {entry.used_ml} mL used
            </li>)}
          </ul></details>}
          {!!detail.draws.length && <details><summary>Draw history</summary><ul>
            {detail.draws.map((draw, index) => <li key={draw.recorded_at + index}>
              {draw.recorded_at.slice(0, 10)} · {draw.quantity} × {draw.per_item_ml} mL
            </li>)}
          </ul></details>}
          {!!detail.next_states.length && <form className="culture-action" onSubmit={event => {
            event.preventDefault();
            const selected = new FormData(event.currentTarget).get('lifecycle');
            const next = detail.next_states.find(state => state === selected);
            if (next === 'discarded') setMaterialAction('discard');
            else if (next && window.confirm('Change this culture to ' + lifecycleLabels[next] + '?')) {
              void mutate('/lifecycle', 'PUT', 'Lifecycle updated.', { lifecycle: next, revision: detail.revision, confirmed: true });
            }
          }}>
            <fieldset disabled={pending}><legend>Change lifecycle</legend>
              <StatusChoices key={detail.revision} label="New status" name="lifecycle"
                options={detail.next_states} labels={lifecycleLabels} />
              <button type="submit">Confirm status change</button>
            </fieldset>
          </form>}
          <div className="form-actions">
            {detail.can_discard && !detail.next_states.includes('discarded') && <button className="secondary" disabled={pending}
              onClick={() => setMaterialAction('discard')}>Discard</button>}
            {canDelete && <button className="secondary" disabled={pending} onClick={() => setMaterialAction('delete')}>Delete permanently</button>}
          </div>
          <form className="culture-action" onSubmit={async event => {
            event.preventDefault();
            const form = event.currentTarget;
            const archived = !detail.archived_at;
            const reason = new FormData(form).get('reason');
            if (!window.confirm(archived ? 'Archive this culture and keep its history and photos?'
              : 'Restore this culture to the current view with its existing status?')) return;
            if (await mutate('/archive', 'PUT', archived ? 'Culture archived.' : 'Culture returned to the current view.',
              { archived, reason, revision: detail.revision, confirmed: true })) form.reset();
          }}>
            <fieldset disabled={pending}><legend>{detail.archived_at ? 'Restore visibility' : 'Manual archive'}</legend>
              <label className="field">Reason<input name="reason" required maxLength={500} /></label>
              <button type="submit" className="secondary">{detail.archived_at ? 'Restore visibility' : 'Archive culture'}</button>
            </fieldset>
          </form>
        </>}
        {view === 'Observations' && <>
          {detail.observations.length ? <ol className="culture-history">{detail.observations.map(observation =>
            <li key={observation.id}>
              <h3>{observation.observed_on}</h3>
              <p>Observed progress {observation.observed_percent === null ? 'unknown' : observation.observed_percent + '%'}</p>
              {observation.note && <p className="preserve-text">{observation.note}</p>}
              {observation.measurements.map((item, index) => <p key={index}>{item.metric} · {item.amount} {item.unit}</p>)}
              {detail.photos.filter(photo => photo.observation_id === observation.id).map(photo =>
                <IconLink key={photo.id} href={photoPath(photo.id)} target="_blank" rel="noreferrer" label="Open observation photo" photo="camera" />)}
            </li>)}</ol> : <p>No observations recorded yet.</p>}
          {!detail.archived_at && <form className="culture-action" onSubmit={event => void saveObservation(event)}>
            <fieldset disabled={pending}><legend>Add an observation</legend>
              <div className="form-grid">
                <label className="field">Observed on<input ref={observationDate} type="date" name="observed_on" required /></label>
                <label className="field">Observed percent (optional)<input type="number" name="observed_percent" min={0} max={100} /></label>
              </div>
              <div className="field"><label htmlFor="culture-observation-note">Observation note</label>
                <textarea name="note" id="culture-observation-note" rows={3} maxLength={10000} /></div>
              <div className="form-grid">
                <label className="field">Measurement name<input name="metric" maxLength={80} /></label>
                <label className="field">Amount<input name="amount" type="number" step="0.0001" /></label>
                <label className="field">Unit<input name="unit" maxLength={40} /></label>
              </div>
              <p className="muted">An observed percentage leaves the lifecycle status as it is.</p>
              <button type="submit">Save observation</button>
            </fieldset>
          </form>}
        </>}
        {view === 'Photos' && <>
          <PhotoComparison photos={detail.photos} />
          <h3>Lab photos</h3>
          {detail.photos.length ? <div className="culture-photo-grid">{detail.photos.map((photo, index) =>
            <article className="reference-card" key={photo.id}>
              <PhotoThumbnail id={photo.id} alt={'Photo ' + (index + 1) + ' of ' + detail.code} originalLabel="Open original photo" />
              <h3>{photo.id === detail.cover_id ? 'Cover photo' : 'Culture photo'}</h3>
              <p>{new Date(photo.imported_at).toLocaleString()} · {photo.width} × {photo.height}</p>
              {photo.caption && <p>{photo.caption}</p>}
              {photo.captured_at && <p>Captured {new Date(photo.captured_at).toLocaleString()}</p>}
              {photo.observation_id && <p>Observation · {detail.observations.find(item => item.id === photo.observation_id)?.observed_on}</p>}
              {!detail.archived_at && photo.id !== detail.cover_id &&
                <button className="secondary" disabled={pending} onClick={() =>
                  void mutate('/cover/' + photo.id, 'PUT', 'Cover photo updated.')}>Use as cover</button>}
              {!detail.archived_at && <DeletePhoto src={photoPath(photo.id) + '?thumbnail=true'}
                alt={'Photo ' + (index + 1) + ' of ' + detail.code} disabled={pending}
                onDelete={() => void mutate('/photos/' + photo.id, 'DELETE', 'Photo deleted.')} />}
            </article>)}</div> : <p>No lab photos attached.</p>}
          {!detail.archived_at && <form className="culture-action" onSubmit={event => void attachPhoto(event)}>
            <fieldset disabled={pending}><legend>Attach a photo</legend>
            <label className="field">Photo file<input name="photo" type="file" accept="image/jpeg,image/png,image/webp,image/heic,image/heif"
                onChange={() => setPhotoId(newRequestId())} required /></label>
              <div className="field"><label htmlFor="culture-attach-to">Attach to</label><select id="culture-attach-to" name="observation" onChange={() => setPhotoId(newRequestId())}>
                <option value="">Culture</option>
                {detail.observations.map(observation => <option key={observation.id} value={observation.id}>
                  {observation.observed_on + (observation.note ? ' · ' + observation.note.slice(0, 50) : '')}
                </option>)}
              </select></div>
              <p className="muted">JPEG, PNG or WebP, up to 20 MiB. Original bytes are preserved.</p>
              <button type="submit">Save photo</button>
            </fieldset>
          </form>}
        </>}
        {view === 'Lineage' && <LineagePanel culture={detail} cultures={cultures} />}
        {view === 'Reminders' && <><CultureReminder identifier={id} /><MaterialAlerts identifier={id} /></>}
        {view === 'History' && <ol className="culture-history">
          {detail.history.map(event => <li key={event.revision}>
            <h3>{event.action === 'lifecycle' ? lifecycleLabels[event.previous_value as Lifecycle] + ' → ' + lifecycleLabels[event.new_value as Lifecycle]
              : event.action === 'archive' ? 'Archived' : 'Visibility restored'}</h3>
            <p>{new Date(event.recorded_at).toLocaleString()}</p>
            {event.reason && <p className="preserve-text">{event.reason}</p>}
          </li>)}
          <li><h3>Registered</h3><p>Acquired {detail.acquired_on} · {detail.origin}</p></li>
        </ol>}
      </div>
    </>}
  </section>;
}
