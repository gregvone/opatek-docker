import { newRequestId } from '../browser';
import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { message, request } from './client';
import { lifecycleLabels, type Culture, type Lifecycle } from './cultureTypes';
import { printAfterSave } from './RecordLabels';

type MaterialPreview = {
  revision: number; preview: string;
  children: { id: string; code: string; name: string; lifecycle?: Lifecycle; certainty?: 'confirmed' | 'possible' }[];
};

function MaterialDialog({ title, close, busy, children }: {
  title: string; close: () => void; busy: boolean; children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const heading = useId();
  useEffect(() => { dialog.current?.showModal(); }, []);
  return <dialog ref={dialog} className="panel photo-delete-dialog" aria-labelledby={heading}
    onCancel={event => { event.preventDefault(); if (!busy) close(); }}>
    <h3 id={heading}>{title}</h3>
    {children}
  </dialog>;
}

export function MaterialDecision<T>({ record, mode, kind = 'culture', close, saved }: {
  record: Pick<Culture, 'id' | 'code'>; mode: 'discard' | 'delete'; kind?: 'culture' | 'container';
  close: () => void; saved: (value: T) => void;
}) {
  const [preview, setPreview] = useState<MaterialPreview | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [reason, setReason] = useState<'contaminated' | 'accidental_damage' | 'other'>('contaminated');
  const deleting = mode === 'delete';
  const base = (kind === 'container' ? 'containers/' : 'cultures/') + record.id;
  const today = new Date().toLocaleDateString('en-CA');
  useEffect(() => {
    const controller = new AbortController();
    request<MaterialPreview>(base + '/' + mode + '-preview', 'GET', undefined, controller.signal).then(value => {
      if (!controller.signal.aborted) setPreview(value);
    }).catch(error => { if (!controller.signal.aborted) setError(message(error)); });
    return () => controller.abort();
  }, [attempt, base, mode]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!preview || busy) return;
    const fields = new FormData(event.currentTarget);
    const selected = reason === 'contaminated' ? fields.getAll('child') : [];
    setBusy(true);
    setError('');
    try {
      saved(await request<T>(base + (deleting ? '' : '/discard'), deleting ? 'DELETE' : 'POST', {
        preview: preview.preview, revision: preview.revision, confirmed: true,
        ...(deleting ? {} : { children: selected, reason, note: fields.get('note'),
          observed_on: reason === 'contaminated' ? fields.get('observed_on') : null }),
      }));
    } catch (error) { setError(message(error)); }
    finally { setBusy(false); }
  }

  const reasonLabels = { contaminated: 'Contaminated', accidental_damage: 'Accidental damage', other: 'Other' };
  return <MaterialDialog title={deleting ? 'Permanently delete ' + record.code + '?' : 'Discard ' + record.code + '?'}
    close={close} busy={busy}>
    {deleting ? <p>Opa TEK will permanently remove this record, its photos, observations, and history from the live app. Earlier backups may still contain it.</p>
      : <p>A discard changes the record’s status and keeps its history. Contaminated discards create or resolve a contamination report and flag descendants for review. Damage and Other discards do not create contamination flags.</p>}
    <form onSubmit={event => void submit(event)}>
      {!deleting && <fieldset className="form-grid" disabled={busy}>
        <legend>Discard reason</legend>
        <label className="field">Reason<select value={reason} onChange={event => setReason(event.target.value as typeof reason)}>
          {Object.entries(reasonLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>
        {reason === 'contaminated' && <label className="field">Observed on<input type="date" name="observed_on" required defaultValue={today} /></label>}
        <label className="field">Note (optional)<textarea name="note" maxLength={10000} rows={2} /></label>
      </fieldset>}
      {preview && reason === 'contaminated' ? <fieldset disabled={busy}>
        <legend>{deleting ? 'Descendants that will be kept' : 'Direct descendants'}</legend>
        {preview.children.length ? <ul className="record-observation-list">
          {preview.children.map(child => <li key={child.id}>
            {deleting ? <span>{child.code} · {child.name} · Source deleted</span> : <label>
              <input type="checkbox" name="child" value={child.id} />{' '}
              {child.code} · {child.name} · {child.lifecycle && lifecycleLabels[child.lifecycle]}
              {child.certainty === 'possible' && ' · Possible source link'}
            </label>}
          </li>)}
        </ul> : <p>No direct descendants to review.</p>}
      </fieldset> : !preview && !error ? <p role="status">Loading affected records.</p>
        : !deleting && reason !== 'contaminated' && <p className="muted">Other linked records will remain unchanged and will not be flagged for contamination review.</p>}
      {error && <p className="notice error" role="alert">{error}</p>}
      <div className="form-actions">
        <button type="button" className="secondary" disabled={busy} onClick={close} autoFocus>Cancel</button>
        {error && <button type="button" className="secondary" disabled={busy} onClick={() => {
          setPreview(null); setError(''); setAttempt(value => value + 1);
        }}>Refresh preview</button>}
        <button disabled={busy || !preview} type="submit">{deleting ? 'Delete permanently' : 'Discard record'}</button>
      </div>
    </form>
  </MaterialDialog>;
}

export function StartCultureTest<T>({ jar, retest, close, saved }: {
  jar: Pick<Culture, 'id' | 'code' | 'revision'>; retest?: boolean;
  close: () => void; saved: (result: { source: T; items: Culture[] }) => void;
}) {
  const [requestId] = useState(() => newRequestId());
  const [labelRequestId] = useState(() => newRequestId());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const now = new Date();
  const today = [now.getFullYear(), String(now.getMonth() + 1).padStart(2, '0'), String(now.getDate()).padStart(2, '0')].join('-');

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setError('');
    try {
      const result = await request<{ source: T; items: Culture[] }>('cultures/' + jar.id + '/test', 'POST', {
        request_id: requestId, revision: jar.revision, acquired_on: fields.get('acquired_on'),
        plate_count: Number(fields.get('plate_count')),
      });
      void printAfterSave(result.items.map(item => item.id), labelRequestId);
      saved(result);
    } catch (error) { setError(message(error)); }
    finally { setBusy(false); }
  }

  return <MaterialDialog title={(retest ? 'Retest ' : 'Test ') + jar.code} close={close} busy={busy}>
    <p>This jar is on hold until all plates in the new test pass.</p>
    <form onSubmit={event => void submit(event)}>
      <fieldset disabled={busy} className="form-grid">
        <legend>Test details</legend>
        <label className="field">Agar plates<input name="plate_count" required type="number" min={1} max={100} defaultValue={1} autoFocus /></label>
        <label className="field">Date<input name="acquired_on" required type="date" defaultValue={today} /></label>
      </fieldset>
      {error && <p className="notice error" role="alert">{error}</p>}
      <div className="form-actions">
        <button type="button" className="secondary" disabled={busy} onClick={close}>Cancel</button>
        <button type="submit" disabled={busy}>Create test plates</button>
      </div>
    </form>
  </MaterialDialog>;
}
