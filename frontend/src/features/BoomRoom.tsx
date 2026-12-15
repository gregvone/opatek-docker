import { useEffect, useState, type FormEvent } from 'react';
import { IconLink } from '../IconLink';
import { RoomCards, type RoomItem } from './RoomCards';
import './storage-box.css';
import { message, request } from './client';
import './boom-room.css';

type Connection = {
  status: 'disconnected' | 'waiting' | 'connected' | 'unavailable';
  message: string | null;
  controller: { id: string; name: string } | null;
  interval: number;
  ports: { port: number; name: string }[];
  fan_port: number | null;
  humidifier_port: number | null;
};
type Placement = { id: number; container_id: string; code: string; rack: number | null; entered_at: number; left_at: number | null };
type Role = 'fan' | 'humidifier';
type Metric = 'temperature_c' | 'humidity' | 'controller_vpd_kpa' | 'air_vpd_kpa';
type Reading = {
  recorded_at: number; controller_id: string; temperature_c: number; humidity: number; gap_before: boolean;
  controller_vpd_kpa: number | null; controller_vpd_gap?: boolean; air_vpd_kpa: number;
  fan_port: number | null; fan_level: number | null; fan_running: number | null; fan_online: number | null; fan_gap?: boolean;
  humidifier_port: number | null; humidifier_level: number | null; humidifier_running: number | null;
  humidifier_online: number | null; humidifier_gap?: boolean;
};
type RoomEvent = {
  date_at: number; event_date: string; kind: 'flush' | 'harvest'; sequence: number;
  grow_id: string; container_code: string; wet_mg: number | null; dry_mg: number | null;
};
type RoomSummary = {
  samples: number; placed_ms: number; covered_ms: number;
  metrics: Record<Metric, { count: number; minimum: number; maximum: number; average: number } | null>;
  equipment: Record<Role, { covered_ms: number; running_ms: number }>;
  weights: { wet_mg: number | null; dry_mg: number | null };
};
type RoomData = {
  items: RoomItem[]; history: Placement[];
  readings: Reading[]; start: number; end: number; last: Reading | null; connection: Connection;
  events: RoomEvent[]; summary: RoomSummary;
};

const displayTime = (time: number) => new Date(time).toLocaleString();
const containerLink = (id: string) => '#/grows?container=' + encodeURIComponent(id);
const configLink = '#/settings?tab=integrations';
export const fahrenheit = (celsius: number) => celsius * 9 / 5 + 32;
const equipmentRoles = ['fan', 'humidifier'] as const;
const equipmentLabels = { fan: 'Fan', humidifier: 'Humidifier' };

function ConnectionStatus({ connection, last, compact }: { connection: Connection; last?: Reading | null; compact?: boolean }) {
  const status = {
    disconnected: 'AC Infinity is disconnected.',
    waiting: 'Waiting for an AC Infinity reading.',
    connected: 'AC Infinity connected.',
    unavailable: connection.message ?? 'AC Infinity connection unavailable.',
  }[connection.status];
  return <div role="status" className={'notice' + (connection.status === 'unavailable' ? ' error' : '')}>
    <p>{status}{last && <> Last reading <time dateTime={new Date(last.recorded_at).toISOString()}>
      {displayTime(last.recorded_at)}</time>.</>}</p>
    {last && !compact && <p>{fahrenheit(last.temperature_c).toFixed(1)} °F · {last.humidity.toFixed(1)}% RH</p>}
  </div>;
}

function useRoom(query: string) {
  const [snapshot, setSnapshot] = useState<{ query: string; data: RoomData } | null>(null);
  const [error, setError] = useState('');
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let busy = false;
    const load = async () => {
      if (busy) return;
      busy = true;
      try {
        const result = await request<RoomData>('boom-room' + query, 'GET', undefined, controller.signal);
        if (!controller.signal.aborted) {
          setSnapshot({ query, data: result });
          setError('');
        }
      } catch (error) {
        if (!controller.signal.aborted) setError(message(error));
      } finally { busy = false; }
    };
    void load();
    const timer = window.setInterval(() => void load(), 10000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [query, refresh]);
  return { data: snapshot?.query === query ? snapshot.data : null, error, reload: () => setRefresh(i => i + 1) };
}

export function BoomRoom() {
  const [days, setDays] = useState(1);
  const { data, error } = useRoom('?days=' + days);
  const [view, setView] = useState<'Room' | 'Trends'>('Room');

  return <section className="panel boom-room-view">
    <div className="panel-heading room-heading">
      <h2>Fruiting space</h2>
      <div className="room-heading-meta">
        {data && <ConnectionStatus connection={data.connection} last={data.last} compact />}
        <IconLink href={configLink} label="AC Infinity settings" photo="settings" />
      </div>
    </div>
    <div className="settings-content room-content">
      {error && <p className="notice error" role="alert">{error}</p>}
      {!data && !error && <p role="status">Loading Boom Room.</p>}
      {data && <>
        <RoomConditions data={data} />
        <div className="tabs room-tabs" aria-label="Boom Room views">
          {(['Room', 'Trends'] as const).map(tab => <button key={tab} type="button"
            className={view === tab ? 'selected' : ''} aria-pressed={view === tab}
            onClick={() => setView(tab)}>{tab}</button>)}
        </div>
        {view === 'Room' ? <>
          <div className="room-interior boom-room">
            <section className="room-section" aria-labelledby="room-fruiting">
              <h2 id="room-fruiting">Fruiting containers</h2>
              <RoomCards items={data.items} />
            </section>
          </div>
          <PlacementHistory history={data.history} />
        </> : <>
          <div className="field"><label htmlFor="room-period">Reading period</label>
            <select id="room-period" value={days} onChange={event => setDays(Number(event.target.value))}>
              <option value={1}>Last 24 hours</option><option value={7}>Last 7 days</option><option value={30}>Last 30 days</option>
            </select>
          </div>
          <Analysis data={data} />
        </>}
      </>}
    </div>
  </section>;
}

function RoomConditions({ data }: { data: RoomData }) {
  const reading = data.last;
  return <dl className="room-metrics">
    <div><dt>Temperature</dt><dd>{reading ? fahrenheit(reading.temperature_c).toFixed(1) + ' °F' : '—'}</dd></div>
    <div><dt>Humidity</dt><dd>{reading ? reading.humidity.toFixed(1) + '% RH' : '—'}</dd></div>
    <div><dt>{reading?.controller_vpd_kpa != null ? 'VPD' : 'Calculated air VPD'}</dt>
      <dd>{reading ? (reading.controller_vpd_kpa ?? reading.air_vpd_kpa).toFixed(2) + ' kPa' : '—'}</dd></div>
    {equipmentRoles.map(role => {
      const mapped = data.connection[`${role}_port`];
      const matches = mapped != null && !!reading && reading.controller_id === data.connection.controller?.id &&
        reading[`${role}_port`] === mapped;
      const level = matches ? reading[`${role}_level`] : null;
      const running = matches ? reading[`${role}_running`] : null;
      const online = matches ? reading[`${role}_online`] : null;
      return <div key={role}><dt>{equipmentLabels[role]}</dt>
        <dd>{level == null ? '—' : 'Level ' + level}</dd>
        <small>{mapped === null ? 'Port not mapped' : online === 0 ? 'Disconnected'
          : running == null ? 'State unknown' : running ? 'On' : 'Off'}</small></div>;
    })}
  </dl>;
}

function PlacementHistory({ history }: { history: Placement[] }) {
  return <section>
    <h3>Room history</h3>
    {!history.length ? <p>No room entries yet.</p> :
      <div className="table-scroll" tabIndex={0} role="region" aria-label="Room history">
        <table><thead><tr><th scope="col">Container</th><th scope="col">Location</th><th scope="col">Entered</th>
          <th scope="col">Left</th></tr></thead>
          <tbody>{history.map(item => <tr key={item.id}>
            <th scope="row"><IconLink href={containerLink(item.container_id)} label={item.code} photo="fruiting" caption /></th>
            <td>{item.rack === null ? 'Boom Room' : 'Rack ' + item.rack}</td><td>{displayTime(item.entered_at)}</td>
            <td>{item.left_at === null ? 'Still in Boom Room' : displayTime(item.left_at)}</td>
          </tr>)}</tbody>
        </table>
      </div>}
  </section>;
}

function Charts({ data }: { data: RoomData }) {
  if (!data.readings.length) return <p>No readings for this period.</p>;
  return <div className="room-charts">
    <ConditionChart title="Temperature" unit="°F" data={data} measure={reading => fahrenheit(reading.temperature_c)} />
    <ConditionChart title="Relative humidity" unit="%" data={data} measure={reading => reading.humidity} />
    <ConditionChart title="Calculated air VPD" unit="kPa" data={data} measure={reading => reading.air_vpd_kpa} />
    {data.summary.metrics.controller_vpd_kpa &&
      <ConditionChart title="Controller-reported VPD" unit="kPa" data={data}
        seriesGap={reading => !!reading.controller_vpd_gap} measure={reading => reading.controller_vpd_kpa} />}
    {equipmentRoles.filter(role => data.readings.some(reading => reading[`${role}_port`] != null)).map(role =>
      <ConditionChart key={role} title={equipmentLabels[role] + ' output'} unit="/ 10" data={data} role={role}
        measure={reading => reading[`${role}_level`]} />)}
  </div>;
}

function ConditionChart({ title, unit, data, measure, role, seriesGap }: {
  title: string; unit: string; data: RoomData; measure: (value: Reading) => number | null; role?: Role;
  seriesGap?: (reading: Reading) => boolean;
}) {
  const values = data.readings.map(measure);
  const known = values.filter(value => value !== null);
  const min = role ? 0 : known.length ? Math.min(...known) : 0;
  const max = role ? 10 : known.length ? Math.max(...known) : 0;
  const duration = data.end - data.start || 1;
  const x = (at: number) => ((at - data.start) / duration * 600).toFixed(2);
  const isGap = (reading: Reading, previous?: Reading) => !previous || reading.gap_before ||
    seriesGap?.(reading) ||
    !!(role && (reading[`${role}_gap`] || previous[`${role}_port`] !== reading[`${role}_port`]));
  const path = values.map((value, index) => {
    if (value === null) return '';
    const reading = data.readings[index];
    const at = x(reading.recorded_at);
    const y = max === min ? '60' : (108 - (value - min) / (max - min) * 96).toFixed(2);
    if (isGap(reading, data.readings[index - 1]) || values[index - 1] === null) return 'M' + at + ' ' + y + 'h.1';
    return role ? 'H' + at + 'V' + y : 'L' + at + ' ' + y;
  }).join(' ');
  const states = role ? data.readings.map(reading => reading[`${role}_running`]) : [];
  const statePath = states.map((value, index) => {
    const reading = data.readings[index];
    const next = data.readings[index + 1];
    if (value === null || !next || states[index + 1] == null || isGap(next, reading)) return '';
    return 'M' + x(reading.recorded_at) + ' ' + (value ? 4 : 14) + 'H' + x(next.recorded_at);
  }).join(' ');
  return <figure>
    <figcaption>{title}{known.length ? ' · ' + Math.min(...known).toFixed(role ? 0 : 2) + ' to ' +
      Math.max(...known).toFixed(role ? 0 : 2) + ' ' + unit : ' · No samples'}</figcaption>
    <svg viewBox="0 0 600 120" preserveAspectRatio="none" aria-hidden="true">
      {data.events.map((event, index) => <line key={index} x1={x(event.date_at)} x2={x(event.date_at)} y1="0" y2="120"
        stroke="#c8a376" strokeWidth="1" strokeDasharray="3 4" vectorEffect="non-scaling-stroke" />)}
      <path d={path} fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
    </svg>
    {role && <><div className="muted">On (top) / off (bottom)</div>
      <svg className="room-state-chart" viewBox="0 0 600 18" preserveAspectRatio="none" aria-hidden="true">
        <path d={statePath} fill="none" stroke="currentColor" strokeWidth="2" vectorEffect="non-scaling-stroke" />
      </svg></>}
    <p className="muted">{displayTime(data.start)} – {displayTime(data.end)}</p>
  </figure>;
}

function formatRuntime(duration: number) {
  if (duration > 0 && duration < 60_000) return Math.round(duration / 1000) + ' s';
  const minutes = Math.round(duration / 60_000);
  return minutes >= 60 ? Math.floor(minutes / 60) + ' h ' + minutes % 60 + ' min' : minutes + ' min';
}
const formatWeight = (mg: number | null) => mg === null ? '—' : (mg / 1000).toFixed(3) + ' g';

function Analysis({ data, containerId, flushId }: { data: RoomData; containerId?: string; flushId?: string }) {
  const filters = new URLSearchParams({ start: String(data.start), end: String(data.end) });
  if (containerId) filters.set('container_id', containerId);
  if (flushId) filters.set('flush_id', flushId);
  const { summary, events } = data;
  const coverage = summary.placed_ms ? (summary.covered_ms / summary.placed_ms * 100).toFixed(0) + '%' : '—';
  const metrics = [
    ['temperature_c', 'Temperature (°F)', fahrenheit],
    ['humidity', 'Relative humidity (%)', (value: number) => value],
    ['air_vpd_kpa', 'Calculated air VPD (kPa)', (value: number) => value],
    ['controller_vpd_kpa', 'Controller-reported VPD (kPa)', (value: number) => value],
  ] as const;
  return <>
    <div className="form-actions">
      <IconLink href={'/api/v1/boom-room/export?' + filters} label="Export conditions CSV" photo="export" caption />
    </div>
    <Charts data={data} />
    <h3>{flushId ? 'Flush summary' : 'Period summary'}</h3>
    <p>{summary.samples} readings · {coverage} observed coverage{containerId && ' while placed'}</p>
    <div className="table-scroll" tabIndex={0} role="region" aria-label="Condition summary">
      <table><thead><tr>{['Condition', 'Min', 'Average', 'Max'].map(label =>
        <th scope="col" key={label}>{label}</th>)}</tr></thead>
        <tbody>{metrics.map(([key, label, display]) => {
          const row = summary.metrics[key];
          return <tr key={key}><th scope="row">{label}</th>
            {[row?.minimum, row?.average, row?.maximum].map((value, index) =>
              <td key={index}>{value === undefined ? '—' : display(value).toFixed(2)}</td>)}
          </tr>;
        })}</tbody>
      </table>
    </div>
    <dl className="culture-details room-current">
      {equipmentRoles.map(role => {
        const sample = summary.equipment[role];
        return <Runtime key={role} label={equipmentLabels[role]} sample={sample} />;
      })}
      <dt>Wet yield</dt><dd>{formatWeight(summary.weights.wet_mg)}</dd>
      <dt>Dry yield</dt><dd>{formatWeight(summary.weights.dry_mg)}</dd>
    </dl>
    <p className="muted">Runtime is estimated from consecutive observations. Missing intervals and short cycles between samples are unknown.</p>
    {!!events.length && <section><h3>Flushes and harvests</h3>
      <p className="muted">Dashed chart markers use the recorded event date.</p>
      <div className="table-scroll" tabIndex={0} role="region" aria-label="Flushes and harvests">
        <table><thead><tr>{['Date', 'Container', 'Event', 'Wet', 'Dry'].map(label =>
          <th scope="col" key={label}>{label}</th>)}</tr></thead>
          <tbody>{events.map((event, index) => <tr key={index}>
            <td>{event.event_date}</td>
            <th scope="row"><IconLink href={containerLink(event.grow_id)} label={event.container_code} photo="fruiting" caption /></th>
            <td>{event.kind === 'flush' ? 'Flush ' : 'Harvest · flush '}{event.sequence}</td>
            <td>{formatWeight(event.wet_mg)}</td><td>{formatWeight(event.dry_mg)}</td>
          </tr>)}</tbody>
        </table>
      </div>
    </section>}
  </>;
}

function Runtime({ label, sample }: { label: string; sample: { covered_ms: number; running_ms: number } }) {
  return <><dt>{label} estimated on time</dt><dd>{sample.covered_ms ?
    formatRuntime(sample.running_ms) + ' of ' + formatRuntime(sample.covered_ms) + ' observed' : 'Unknown'}</dd></>;
}

export function ContainerConditions({ id, flushes }: {
  id: string; flushes: { id: string; sequence: number; started_on: string }[];
}) {
  const [selected, setSelected] = useState('');
  const search = new URLSearchParams({ container_id: id });
  if (selected) search.set('flush_id', selected);
  const { data, error } = useRoom('?' + search);
  return <section>
    <div className="field"><label htmlFor="boom-reading-period">Reading period</label>
      <select id="boom-reading-period" value={selected} onChange={event => setSelected(event.target.value)}>
        <option value="">Last 24 hours</option>
        {flushes.map(entry => <option key={entry.id} value={entry.id}>Flush {entry.sequence} · {entry.started_on}</option>)}
      </select>
    </div>
    {error && <p className="notice error" role="alert">{error}</p>}
    {!data && !error && <p role="status">Loading conditions…</p>}
    {data && <><Analysis data={data} containerId={id} flushId={selected} /><PlacementHistory history={data.history} /></>}
  </section>;
}

type Discovery = { setup_id: string; controllers: { id: string; name: string }[] };

export function AcInfinitySettings() {
  const [connection, setConnection] = useState<Connection | null>(null);
  const [discovery, setDiscovery] = useState<Discovery | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [signingIn, setSigningIn] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const refresh = async () => {
      try {
        const data = await request<Connection>('ac-infinity', 'GET', undefined, controller.signal);
        if (!controller.signal.aborted) setConnection(data);
      } catch (error) {
        if (!controller.signal.aborted) setError(message(error));
      }
    };
    void refresh();
    const timer = window.setInterval(() => void refresh(), 2500);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, []);

  async function act(operation: () => Promise<void>) {
    setBusy(true); setError(''); setNotice('');
    try { await operation(); }
    catch (error) { setError(message(error)); }
    finally { setBusy(false); }
  }
  function discover(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    void act(async () => {
      try {
        setDiscovery(await request<Discovery>('ac-infinity/discover', 'POST', values, undefined, 15000));
        setSigningIn(false);
      } finally { form.reset(); }
    });
  }

  function configure(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    void act(async () => {
      setConnection(await request<Connection>('ac-infinity', 'PUT', {
        controller_id: values.get('controller_id') ?? connection?.controller?.id,
        interval: Number(values.get('interval')), setup_id: discovery?.setup_id ?? null,
      }));
      setDiscovery(null);
      setNotice('AC Infinity settings saved.');
    });
  }

  function mapEquipment(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const port = (name: string) => fields.get(name) ? Number(fields.get(name)) : null;
    void act(async () => {
      setConnection(await request<Connection>('ac-infinity/equipment', 'PUT', {
        controller_id: connection?.controller?.id, fan_port: port('fan_port'),
        humidifier_port: port('humidifier_port'),
      }));
      setNotice('Equipment ports saved.');
    });
  }

  return <section>
    <h3>AC Infinity</h3>
    <p>Connect your AC Infinity app account to collect Boom Room temperature and humidity. The connection is encrypted with the key mounted for this Docker service.</p>
    {connection && <ConnectionStatus connection={connection} />}
    {error && <p role="alert" className="notice error">{error}</p>}
    {notice && <p role="status" className="notice">{notice}</p>}
    {connection && !discovery && (signingIn || !connection.controller) && <form className="culture-action" onSubmit={discover}>
      <fieldset disabled={busy}><legend>Connect AC Infinity</legend>
        <label className="field">AC Infinity app email<input name="email" type="email" required maxLength={254} autoComplete="username" /></label>
        <label className="field">AC Infinity password<input name="password" type="password" required maxLength={256} autoComplete="off" /></label>
        <button disabled={busy}>{busy ? 'Checking account…' : 'Find controllers'}</button>
      </fieldset>
    </form>}
    {discovery?.controllers.length === 0 && <p>No controllers found on this account. <button type="button"
      className="secondary" onClick={() => setDiscovery(null)}>Try another account</button></p>}
    {(!!discovery?.controllers.length || (!discovery && connection?.controller && !signingIn)) &&
      <form className="culture-action" onSubmit={configure}>
        <fieldset disabled={busy}><legend>Monitoring settings</legend>
          {discovery ? <div className="field"><label htmlFor="boom-controller">Controller</label>
            <select id="boom-controller" name="controller_id" required defaultValue={discovery.controllers[0]?.id}>
              {discovery.controllers.map(device => <option key={device.id} value={device.id}>{device.name}</option>)}
            </select></div> : <p>Controller {connection?.controller?.name}</p>}
          <label className="field">Collection interval (seconds)<input name="interval" type="number" min={30} max={900}
            step={1} required defaultValue={connection?.interval ?? 60} /></label>
          <div className="form-actions"><button>Save monitoring settings</button>
            {discovery && <button type="button" className="secondary" onClick={() => setDiscovery(null)}>Cancel</button>}</div>
        </fieldset>
      </form>}
    {connection?.controller && !discovery && !signingIn && <>
      {(!!connection.ports.length || connection.fan_port !== null || connection.humidifier_port !== null) ?
        <form className="culture-action" onSubmit={mapEquipment}
          key={connection.controller.id + ':' + connection.fan_port + ':' + connection.humidifier_port}>
          <fieldset disabled={busy}><legend>Equipment telemetry</legend>
            {equipmentRoles.map(role => <PortSelection key={role} role={role} connection={connection} />)}
            <button>Save equipment ports</button>
          </fieldset>
        </form> : <p className="muted">Waiting for a controller response with its equipment ports.</p>}
    <div className="form-actions">
      <button type="button" className="secondary" disabled={busy} onClick={() => void act(async () => {
        setConnection(await request<Connection>('ac-infinity/test', 'POST'));
        setNotice('Connection check requested.');
      })}>Test connection</button>
      <button type="button" className="secondary" disabled={busy} onClick={() => setSigningIn(true)}>Change controller</button>
      <button type="button" className="secondary" disabled={busy} onClick={() => void act(async () => {
        setConnection(await request<Connection>('ac-infinity', 'DELETE'));
        setNotice('AC Infinity disconnected. Saved readings are still available.');
      })}>Disconnect</button>
    </div></>}
  </section>;
}

function PortSelection({ role, connection }: { role: Role; connection: Connection }) {
  const mapped = connection[`${role}_port`];
  const available = connection.ports.some(port => port.port === mapped);
  const id = 'room-' + role + '-port';
  return <div className="field"><label htmlFor={id}>{equipmentLabels[role]} port</label>
    <select name={role + '_port'} id={id} defaultValue={mapped ?? ''}>
      <option value="">Do not monitor</option>
      {mapped !== null && !available && <option value={mapped}>Port {mapped} · saved mapping</option>}
      {connection.ports.map(({ port, name }) => <option key={port} value={port}>
        Port {port}{name && ' · ' + name}
      </option>)}
    </select>
  </div>;
}
