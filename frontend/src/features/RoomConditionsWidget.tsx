import { useEffect, useState } from 'react';
import { fahrenheit } from './BoomRoom';
import { request } from './client';

type Equipment = 'fan' | 'humidifier';
type Reading = {
  recorded_at: number; temperature_c: number; humidity: number;
  controller_vpd_kpa: number | null; air_vpd_kpa: number;
} & Record<`${Equipment}_${'port' | 'level' | 'online' | 'running'}`, number | null>;

type Conditions = {
  status: 'disconnected' | 'waiting' | 'connected' | 'unavailable';
  last: Reading | null;
  fan_port: number | null;
  humidifier_port: number | null;
};

const statusLabels = {
  disconnected: 'AC Infinity disconnected',
  waiting: 'Waiting for AC Infinity reading',
  connected: 'AC Infinity connected',
  unavailable: 'AC Infinity unavailable',
};

function equipmentStatus(conditions: Conditions, reading: Reading, role: Equipment) {
  const port = conditions[`${role}_port`];
  if (port == null) return 'not mapped';
  if (reading[`${role}_port`] !== port) return 'state unknown';
  if (reading[`${role}_online`] === 0) return 'disconnected';
  const running = reading[`${role}_running`];
  const level = reading[`${role}_level`];
  if (running == null) return 'state unknown';
  return running ? 'on' + (level == null ? '' : ' · Level ' + level) : 'off';
}

export function RoomConditionsWidget({ localConnection }: { localConnection: string }) {
  const [conditions, setConditions] = useState<Conditions | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (localConnection !== 'connected') return;
    const controller = new AbortController();
    let loading = false;

    async function load() {
      if (loading || document.hidden) return;
      loading = true;
      try {
        const current = await request<Conditions>('boom-room/current?details=true', 'GET', undefined, controller.signal);
        if (!controller.signal.aborted) {
          setConditions(current);
          setFailed(false);
        }
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      } finally {
        loading = false;
      }
    }

    void load();
    const timer = window.setInterval(load, 10000);
    document.addEventListener('visibilitychange', load);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', load);
    };
  }, [localConnection]);

  const status = failed || localConnection === 'unavailable' ? 'unavailable'
    : localConnection === 'connected' ? conditions?.status : undefined;
  const last = conditions?.last;
  if (!conditions || !last) {
    return <span className="dashboard-room-status">{status ? statusLabels[status] : 'Checking AC Infinity'}</span>;
  }

  const date = new Date(last.recorded_at);
  const minutes = Math.max(0, Math.floor((Date.now() - last.recorded_at) / 60000));
  const vpd = last.controller_vpd_kpa ?? last.air_vpd_kpa;
  return <span className="dashboard-room-conditions">
    <span className="dashboard-room-metrics">
      <span><span className="sr-only">Temperature </span>{fahrenheit(last.temperature_c).toFixed(1)} °F</span>
      <span><span className="sr-only">Relative humidity </span>{last.humidity.toFixed(1)}% RH</span>
      {vpd != null && <span>{vpd.toFixed(2)} kPa {last.controller_vpd_kpa == null ? 'air VPD' : 'VPD'}</span>}
    </span>
    <span className="dashboard-room-status">
      <span>Fan {equipmentStatus(conditions, last, 'fan')}</span>
      <span>Humidifier {equipmentStatus(conditions, last, 'humidifier')}</span>
      <span>{status === 'connected' ? 'Updated ' : 'Last reading '}
        <time dateTime={date.toISOString()} title={date.toLocaleString()}>
          {status === 'connected' && minutes < 60 ? minutes === 0 ? 'just now' : minutes + ' min ago' : date.toLocaleString()}
        </time>
      </span>
      {status && status !== 'connected' && <span>{statusLabels[status]}</span>}
    </span>
  </span>;
}
