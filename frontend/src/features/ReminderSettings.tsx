import { useEffect, useState, type FormEvent } from 'react';
import { message, request } from './client';
import { cultureTypes, type CultureType } from './cultureTypes';

type Policy = Record<CultureType, number | null> & { revision: number };
type Override = { mode: 'inherit' | 'off' | 'custom'; days: number | null; revision: number };

function useReminderSetting<T>(path: string) {
  const [value, setValue] = useState<T | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    request<T>(path, 'GET', undefined, controller.signal).then(result => {
      if (!controller.signal.aborted) setValue(result);
    }).catch(error => { if (!controller.signal.aborted) setError(message(error)); });
    return () => controller.abort();
  }, [attempt, path]);

  async function save(next: T, body: unknown = next) {
    if (pending) return;
    setPending(true);
    setError('');
    setSaved(false);
    try {
      setValue(await request<T>(path, 'PUT', body));
      setSaved(true);
    } catch (error) { setError(message(error)); }
    finally { setPending(false); }
  }

  return { value, setValue, pending, save, saved, error, reload: () => {
    if (value && !window.confirm('Reload saved settings and discard any unsaved changes?')) return;
    setError(''); setSaved(false); setAttempt(count => count + 1);
  } };
}

function SettingStatus({ saved, error, reload }: { saved: boolean; error: string; reload: () => void }) {
  return <>
    {saved && <p role="status" className="notice">Reminder settings saved.</p>}
    {error && <div className="notice error" role="alert"><p>{error}</p>
      <button className="secondary" onClick={reload}>Reload reminder settings</button></div>}
  </>;
}

export function ReminderPolicy() {
  const settings = useReminderSetting<Policy>('preferences/reminders');
  const { value, setValue, pending, save } = settings;
  return <>
    <h3>Observation intervals</h3>
    <p>Set the number of calendar days after the latest observation or registration. Leave a type blank to turn off its recurring reminders. Culture records can override these settings.</p>
    <SettingStatus {...settings} />
    {value && <form className="culture-action" onSubmit={event => { event.preventDefault(); void save(value); }}>
      <fieldset disabled={pending}><legend>Days between observations</legend>
        <div className="form-grid">{(Object.keys(cultureTypes) as CultureType[]).map(type =>
          <label className="field" key={type}>{cultureTypes[type]} interval (days)
            <input type="number" min={1} max={3650} step={1} value={value[type] ?? ''}
              onChange={event => setValue({ ...value, [type]: event.target.value ? event.target.valueAsNumber : null })} />
          </label>)}</div>
        <button type="submit">Save reminder settings</button>
      </fieldset>
    </form>}
    {!value && !settings.error && <p role="status">Loading reminder settings…</p>}
  </>;
}

export function CultureReminder({ identifier }: { identifier: string }) {
  const settings = useReminderSetting<Override>('cultures/' + identifier + '/reminders');
  const { value, setValue, pending, save } = settings;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (value) void save({ ...value, days: value.mode === 'custom' ? value.days : null });
  }

  return <>
    <h3>Observation reminder</h3>
    <p>Use the workspace interval, turn recurring reminders off for this culture, or set a custom interval.</p>
    <SettingStatus {...settings} />
    {value && <form className="culture-action" onSubmit={submit}>
      <fieldset disabled={pending}><legend>Reminder schedule</legend>
        <div className="field"><label htmlFor="culture-reminder-mode">Observation schedule</label>
          <select id="culture-reminder-mode" value={value.mode}
            onChange={event => setValue({ ...value, mode: event.target.value as Override['mode'] })}>
            <option value="inherit">Use the culture type interval</option>
            <option value="off">Turn off recurring reminders</option>
            <option value="custom">Use a custom interval</option>
          </select>
        </div>
        {value.mode === 'custom' && <label className="field">Custom interval (days)
          <input type="number" min={1} max={3650} step={1} required value={value.days ?? ''}
            onChange={event => setValue({ ...value, days: event.target.value ? event.target.valueAsNumber : null })} />
        </label>}
        <button type="submit">Save culture reminder</button>
      </fieldset>
    </form>}
    {!value && !settings.error && <p role="status">Loading reminder settings…</p>}
  </>;
}


type AlertSetting = {
  revision: number;
  rules: Record<string, { label: string; unit: 'days' | 'mL' }>;
  thresholds: Record<string, number | null>;
};

export function MaterialAlerts({ identifier }: { identifier?: string }) {
  const path = identifier ? 'records/' + identifier + '/material-alerts' : 'preferences/material-alerts';
  const settings = useReminderSetting<AlertSetting>(path);
  const { value, setValue, pending, save } = settings;
  if (value && !Object.keys(value.rules).length) return null;

  function change(key: string, threshold: number | null | undefined) {
    if (!value) return;
    const thresholds = { ...value.thresholds };
    if (threshold === undefined) delete thresholds[key];
    else thresholds[key] = threshold;
    setValue({ ...value, thresholds });
  }

  return <>
    <h3>Lifecycle alerts</h3>
    <p>{identifier ? 'Use defaults, turn individual alerts off, or set a threshold for this record.'
      : 'Leave an alert blank to turn it off. Choose age and stage thresholds in days, or a low jar volume in mL.'}</p>
    <SettingStatus {...settings} />
    {value ? <form className="culture-action" onSubmit={event => {
      event.preventDefault();
      void save(value, { revision: value.revision, thresholds: value.thresholds });
    }}>
      <fieldset disabled={pending}><legend>Alert thresholds</legend>
        <div className="form-grid">{Object.entries(value.rules).map(([key, rule]) => {
          const threshold = value.thresholds[key];
          return <div key={key}>
            {identifier && <div className="field">
              <label htmlFor={'alert-mode-' + key}>{rule.label} setting</label>
              <select id={'alert-mode-' + key} value={threshold === undefined ? 'default' : threshold === null ? 'off' : 'custom'}
                onChange={event => change(key, event.target.value === 'default' ? undefined
                  : event.target.value === 'off' ? null : rule.unit === 'days' ? 1 : 0)}>
                <option value="default">Use default</option><option value="off">Off</option>
                <option value="custom">Custom</option>
              </select>
            </div>}
            {(!identifier || typeof threshold === 'number') && <label className="field">{rule.label} ({rule.unit})
              <input type="number" min={rule.unit === 'days' ? 1 : 0} max={rule.unit === 'days' ? 3650 : 100000}
                step={rule.unit === 'days' ? 1 : '0.001'} required={!!identifier}
                value={typeof threshold === 'number' && Number.isFinite(threshold) ? threshold : ''}
                onChange={event => change(key, event.target.value ? event.target.valueAsNumber : identifier ? NaN : undefined)} />
            </label>}
          </div>;
        })}</div>
        <button type="submit">Save lifecycle alerts</button>
      </fieldset>
    </form> : !settings.error && <p role="status">Loading lifecycle alerts…</p>}
  </>;
}
