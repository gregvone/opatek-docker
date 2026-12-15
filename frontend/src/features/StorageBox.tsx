import { useEffect, useState } from 'react';
import { RoomCards, type RoomItem } from './RoomCards';
import { message, request } from './client';
import './storage-box.css';

type Box = 'dark-box' | 'chill-box';
type Temperature = { temperature_f: number | null; revision: number };
type Snapshot = { items: RoomItem[]; temperature: Temperature };

const titles = { 'dark-box': 'Dark Box', 'chill-box': 'Chill Box' };

function TemperatureForm({ box, temperature, onSaved, onConflict }: {
  box: Box; temperature: Temperature; onSaved: (updated: Temperature) => void; onConflict: () => void;
}) {
  const [draft, setDraft] = useState(temperature.temperature_f?.toString() ?? '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const value = draft === '' ? null : Number(draft);

  return <>
    <form className="room-temperature" onSubmit={async event => {
      event.preventDefault();
      setSaving(true);
      setError('');
      try {
        onSaved(await request<Temperature>('storage-boxes/' + box + '/temperature', 'PUT', {
          temperature_f: value, revision: temperature.revision,
        }));
      } catch (error) {
        setError(message(error));
      } finally {
        setSaving(false);
      }
    }}>
      <label htmlFor="room-temperature">Room temperature (°F)</label>
      <input id="room-temperature" type="number" step="any" value={draft} placeholder="Unset" disabled={saving}
        onChange={event => setDraft(event.target.value)} />
      <button type="submit" className="secondary" disabled={saving || value === temperature.temperature_f}>Save</button>
    </form>
    {error && <div className="notice error" role="alert">
      <span>{error}</span> <button type="button" onClick={onConflict}>Reload</button>
    </div>}
  </>;
}

export function StorageBox({ box }: { box: Box }) {
  const [data, setData] = useState<Snapshot | null>(null);
  const [reload, setReload] = useState(0);
  const [loadError, setLoadError] = useState('');
  const [notice, setNotice] = useState('');
  const refresh = () => setReload(value => value + 1);

  useEffect(() => {
    const abort = new AbortController();
    void request<Snapshot>('storage-boxes/' + box, 'GET', undefined, abort.signal).then(result => {
      if (!abort.signal.aborted) { setData(result); setLoadError(''); }
    }).catch(error => {
      if (!abort.signal.aborted) setLoadError(message(error));
    });
    return () => abort.abort();
  }, [box, reload]);

  return <section aria-label={titles[box] + ' storage'}>
    {loadError && <div className="notice error" role="alert"><span>{loadError}</span>
      <button type="button" onClick={refresh}>Reload</button></div>}
    <p className="sr-only" role="status">{notice}</p>
    {!data && !loadError && <p role="status">Loading {titles[box]}.</p>}
    {data && <>
      <TemperatureForm key={data.temperature.revision + ':' + reload} box={box} temperature={data.temperature}
        onConflict={refresh} onSaved={temperature => {
          setData({ ...data, temperature });
          setNotice('Room temperature saved.');
        }} />
      <div className={'room-interior ' + box}>
        <section className="room-section" aria-labelledby="room-items">
          <h2 id="room-items">{box === 'dark-box' ? 'Incubating and colonizing' : 'Stored cultures and syringes'}</h2>
          <RoomCards items={data.items.filter(item => item.culture_type !== 'spores')} viewKey={box} onChanged={refresh} />
        </section>
        {box === 'chill-box' && <section className="room-section" aria-labelledby="room-spore-prints">
          <h2 id="room-spore-prints">Spore prints</h2>
          <RoomCards items={data.items.filter(item => item.culture_type === 'spores')} viewKey="chill-box-spores" onChanged={refresh} />
        </section>}
      </div>
    </>}
  </section>;
}
