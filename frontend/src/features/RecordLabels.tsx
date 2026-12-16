import { newRequestId } from '../browser';
import { useEffect, useRef, useState } from 'react';
import { message, request } from './client';
import { PhotoArtwork } from '../IconLink';

type Intent = { record_ids: string[]; copies: number; purpose: 'initial' | 'extra' | 'replacement' | 'direct'; reason: string; previous_job: string | null };
type Stock = { width: number; height: number; orientation: 'portrait' | 'landscape'; margin: number; offset_x: number; offset_y: number };
type Settings = { address: string | null; ready: boolean; stock: Stock; revision: number; profiles: Stock[] };
type Job = { state: string; message: string | null; spool_job_id: number | null; queue_status?: string | null };
type PrintAttempt = { id: string; body: { record_ids: string[] } & Partial<Intent> & { preview_hash?: string } };

const needsRecovery = (job: Job) => job.state !== 'queued' && job.state !== 'failed' && job.state !== 'stock_mismatch';
const pendingPrefix = 'opatek-print-attempt:';
const memoryAttempts = new Map<string, PrintAttempt>();

function findAttempt(ids: string[]) {
  const overlaps = (attempt: PrintAttempt) => attempt.body.record_ids.some(id => ids.includes(id));
  try {
    for (const key of Object.keys(localStorage)) {
      if (!key.startsWith(pendingPrefix)) continue;
      const value = localStorage.getItem(key);
      if (!value) continue;
      try {
        const attempt = JSON.parse(value) as PrintAttempt;
        if (attempt?.id && Array.isArray(attempt.body?.record_ids) && overlaps(attempt)) return attempt;
      } catch { /* Ignore a damaged entry and check the other attempts. */ }
    }
  } catch { /* In-page recovery is available when persistent storage is disabled. */ }
  return [...memoryAttempts.values()].find(overlaps);
}

function rememberAttempt(attempt: PrintAttempt) {
  try { localStorage.setItem(pendingPrefix + attempt.id, JSON.stringify(attempt)); }
  catch { memoryAttempts.set(attempt.id, attempt); }
}

function forgetAttempt(attempt: PrintAttempt) {
  memoryAttempts.delete(attempt.id);
  try { localStorage.removeItem(pendingPrefix + attempt.id); }
  catch { /* The in-page fallback is already cleared. */ }
}

const submitAttempt = (attempt: PrintAttempt) =>
  request<Job>(`labels/jobs/${attempt.id}`, 'PUT', attempt.body, undefined, 30000);

const jobState = (job: Job) => job.state === 'queued' ? 'Queued in CUPS'
  : job.state === 'stock_mismatch' ? 'Paused for stock'
  : job.state === 'failed' ? 'Failed' : job.state === 'submitting' ? 'Submission pending' : 'Outcome unknown';

function printNotice(job: Job) {
  return `${jobState(job)}${job.spool_job_id ? ` · CUPS job ${job.spool_job_id}` : ''}${job.queue_status ? ` · ${job.queue_status}` : ''}. ${job.message ??
    'Check the printer and queue before starting a new print.'}`;
}

export async function printAfterSave(ids: string[], operation: string) {
  if (!ids.length) return;
  let notice: string;
  const pending = findAttempt(ids);
  const attempt = pending ?? { id: operation, body: { record_ids: ids } };
  try {
    if (pending && pending.id !== operation) {
      notice = 'An earlier label print needs review. Check its status on the record.';
    } else {
      rememberAttempt(attempt);
      const job = await submitAttempt(attempt);
      if (!needsRecovery(job)) forgetAttempt(attempt);
      notice = printNotice(job);
    }
  } catch (err) {
    notice = message(err);
  }
  try { for (const id of ids) sessionStorage.setItem(`opatek-label-${id}`, notice); }
  catch { /* Saved records and server-side job history remain available. */ }
}

export function RecordLabels({ ids, graphic = false }: { ids: string[]; graphic?: boolean }) {
  return ids.length ? <LabelPrintControl key={ids.join(',')} ids={ids} graphic={graphic} /> : null;
}

function LabelPrintControl({ ids, graphic }: { ids: string[]; graphic: boolean }) {
  const [pending, setPending] = useState(() => findAttempt(ids));
  const [receipt, setReceipt] = useState<Job | null>();
  const [notice, setNotice] = useState(() => {
    try { return sessionStorage.getItem(`opatek-label-${ids[0]}`) ?? ''; }
    catch { return ''; }
  });
  const [busy, setBusy] = useState(false);
  const active = useRef(false);

  function clearAttempt(attempt: PrintAttempt) {
    forgetAttempt(attempt);
    try { for (const id of attempt.body.record_ids) sessionStorage.removeItem(`opatek-label-${id}`); }
    catch { /* The print request is already cleared. */ }
    setPending(undefined);
  }

  function showReceipt(attempt: PrintAttempt, job: Job | null) {
    setReceipt(job);
    setNotice(job ? printNotice(job) : 'No queue receipt yet. Retry the same print request to avoid a duplicate.');
    if (job && !needsRecovery(job)) clearAttempt(attempt);
  }

  async function checkStatus(attempt: PrintAttempt) {
    if (active.current) return;
    active.current = true;
    setBusy(true);
    try {
      const { job } = await request<{ job: Job | null }>(`labels/jobs/${attempt.id}`);
      showReceipt(attempt, job);
    } catch (err) { setNotice(message(err)); }
    finally { active.current = false; setBusy(false); }
  }

  async function send(attempt?: PrintAttempt) {
    if (active.current) return;
    if (!attempt) {
      const current = findAttempt(ids);
      if (current) {
        setPending(current);
        setReceipt(undefined);
        await checkStatus(current);
        return;
      }
      attempt = { id: newRequestId(), body: { record_ids: ids, purpose: 'direct' } };
      rememberAttempt(attempt);
    }
    active.current = true;
    setPending(attempt);
    setReceipt(undefined);
    setBusy(true);
    setNotice('Sending labels to M100.');
    try { showReceipt(attempt, await submitAttempt(attempt)); }
    catch (err) {
      setReceipt(null);
      setNotice(message(err) + ' Check the request status or retry the same print.');
    }
    finally { active.current = false; setBusy(false); }
  }

  function finishAttempt(attempt: PrintAttempt) {
    if (!window.confirm('Have you checked the M100 and its queue? Starting a new print could produce a duplicate.')) return;
    clearAttempt(attempt);
    setNotice('');
  }

  return <section className="culture-action" aria-label="Record labels">
    <button type="button" className={graphic ? "secondary record-action-button" : "secondary"} disabled={busy || Boolean(pending)} onClick={() => void send()}>
      {graphic && <PhotoArtwork photo="records" className="record-action-art" />}Print labels
    </button>
    {notice && <p role="status">{notice}</p>}
    {pending && <div className="form-actions">
      <button type="button" className="secondary" disabled={busy} onClick={() => void checkStatus(pending)}>Check print status</button>
      {receipt === null && <button type="button" disabled={busy} onClick={() => void send(pending)}>Retry same print</button>}
      {receipt !== undefined && <button type="button" className="secondary" disabled={busy} onClick={() => finishAttempt(pending)}>
        Continue after checking printer
      </button>}
    </div>}
  </section>;
}

const stockFields = [['width', 'Width'], ['height', 'Height'], ['margin', 'Margin'], ['offset_x', 'Horizontal offset'], ['offset_y', 'Vertical offset']] as const;
const stockName = (stock: Stock) => `${stock.width} × ${stock.height} mm · ${stock.orientation}`;

export function LabelSettings() {
  const [settings, setSettings] = useState<Settings>();
  const [notice, setNotice] = useState('');
  useEffect(() => { request<Settings>('labels/settings').then(setSettings).catch(err => setNotice(message(err))); }, []);
  async function save() {
    if (!settings) return;
    try {
      await request<{ revision: number }>('labels/settings', 'PUT', { stock: settings.stock, revision: settings.revision });
      setSettings(await request<Settings>('labels/settings'));
      setNotice('Stock saved. Load matching stock and select its size in the CUPS M100 queue.');
    } catch (err) { setNotice(message(err)); }
  }
  async function confirm() {
    if (!settings || !window.confirm('Is this the permanent URL you use to open Opa TEK on your LAN or VPN?')) return;
    try {
      await request('labels/confirm-address', 'POST');
      setSettings({ ...settings, ready: true });
      setNotice('Permanent label URL confirmed.');
    } catch (err) { setNotice(message(err)); }
  }
  return <section aria-label="M100 label settings"><h3>M100 labels</h3>
    {settings && <>
      <label>Saved stock <select value={settings.profiles.findIndex(stock => stockName(stock) === stockName(settings.stock))}
        onChange={event => { const stock = settings.profiles[Number(event.target.value)]; if (stock) setSettings({ ...settings, stock }); }}>
        <option value={-1} disabled>Custom size</option>{settings.profiles.map((stock, index) =>
          <option key={stockName(stock)} value={index}>{stockName(stock)}</option>)}
      </select></label>
      {stockFields.map(([field, label]) => <label key={field}>{label} (mm) <input type="number" step="0.1" value={settings.stock[field]}
        onChange={event => setSettings({ ...settings, stock: { ...settings.stock, [field]: Number(event.target.value) } })}/></label>)}
      <label>Orientation <select value={settings.stock.orientation} onChange={event => setSettings({ ...settings, stock: { ...settings.stock, orientation: event.target.value as Stock['orientation'] } })}>
        <option value="portrait">Portrait</option><option value="landscape">Landscape</option>
      </select></label>
      <button type="button" onClick={() => void save()}>Save active stock</button>
      {settings.address && !settings.ready && <button type="button" onClick={() => void confirm()}>Confirm {settings.address}</button>}
      {settings.ready && <p>Permanent label URL confirmed.</p>}
    </>}
    {notice && <p role="status">{notice}</p>}
  </section>;
}
