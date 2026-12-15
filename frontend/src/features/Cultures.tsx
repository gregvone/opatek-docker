import { newRequestId } from '../browser';
import { useEffect, useState } from 'react';
import { CultureDetail, PhotoThumbnail } from './CultureDetail';
import { CultureRegistration, type RegistrationMode } from './CultureRegistration';
import { cultureRoute, cultureTypes, lifecycleLabels, liquidRoute, materialLabel, summaryCultureTypes, type Culture, type CultureSummaryStatus, type SummaryCultureType, type CulturePreset, type CultureType, type Lifecycle, type LiquidForm } from './cultureTypes';
import { message, request, strainPictureUrl, type Strain } from './client';
import { creationSourceInstructions, eligibleCreationSource } from './LineageSources';
import { IconLink } from '../IconLink';
import { culturePhoto, recordPhoto } from '../linkPhotos';
import { StatusChoices } from './StatusChoices';

const storageTabs = ['spores', 'slant'] as const;
const tabs = ['all', 'agar', 'liquid', ...storageTabs, 'spawn'] as const;
type Tab = typeof tabs[number];
type Preferences = {
  view: 'table' | 'cards';
  sort: 'recent' | 'code' | 'name';
  archive: 'current' | 'archived' | 'all';
  query: string;
  lifecycle: '' | Lifecycle;
  revision: number;
};
const filterLabels = { ...lifecycleLabels, '': 'Any status' };
const filterStatuses = Object.keys(lifecycleLabels) as Lifecycle[];
const defaultView: Preferences = { view: 'cards', sort: 'recent', archive: 'current', query: '', lifecycle: '', revision: 0 };

import { RecordLabels } from './RecordLabels';

export function Cultures({ onChanged, initialCreate, initialCulture, logObservation, summaryStatus, summaryType, preset, category, mode, sourceId, liquidForm }: {
  onChanged: () => void; initialCreate: boolean; initialCulture: string | null; preset?: CulturePreset; category?: CultureType;
  mode: RegistrationMode; sourceId: string | null; liquidForm?: LiquidForm;
  logObservation?: boolean; summaryStatus?: CultureSummaryStatus; summaryType?: SummaryCultureType;
}) {
  const [tab, setTab] = useState<Tab>(category ?? 'all');
  const [items, setItems] = useState<Culture[]>([]);
  const [strains, setStrains] = useState<Strain[]>([]);
  const [attempt, setAttempt] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [deletionNotice, setDeletionNotice] = useState('');
  const [registering, setRegistering] = useState<{ key: string; source?: Culture; preset?: CulturePreset; mode: RegistrationMode } | null>(() =>
    initialCreate && category !== 'spores' && (category !== 'slant' || mode === 'from') ? { key: newRequestId(), preset, mode } : null);
  const [saved, setSaved] = useState<Culture[]>([]);
  const [labelIds, setLabelIds] = useState<string[]>([]);
  const toggleLabel = (id: string, checked: boolean) => setLabelIds(ids => checked ? [...ids, id] : ids.filter(value => value !== id));
  const [selected, setSelected] = useState(initialCulture);
  const [openingObservation, setOpeningObservation] = useState(logObservation);
  const [preferences, setPreferences] = useState<Preferences>(defaultView);
  const [preferenceReady, setPreferenceReady] = useState(false);
  const [preferenceSaving, setPreferenceSaving] = useState(false);
  const [preferenceError, setPreferenceError] = useState('');
  const [preferenceNotice, setPreferenceNotice] = useState('');
  const [preferenceAttempt, setPreferenceAttempt] = useState(0);
  const preferencePath = 'preferences/cultures/' + (liquidForm ? liquidRoute(liquidForm).slice(2) : tab);
  const canRegister = strains.length > 0;
  const destination = category ?? registering?.preset ?? 'agar';
  const sourceRecord = sourceId ? items.find(item => item.id === sourceId) : undefined;
  const linkedSource = sourceRecord && registering?.mode === 'from' && eligibleCreationSource(sourceRecord, destination, liquidForm)
    ? sourceRecord : undefined;
  const missingSource = sourceId && registering?.mode === 'from' && !linkedSource;
  useEffect(() => {
    if (registering && !loading && canRegister && !missingSource) document.getElementById('register-cultures')?.focus();
  }, [registering, loading, canRegister, missingSource]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    Promise.all([
      request<{ items: Culture[] }>('cultures', 'GET', undefined, controller.signal),
      request<{ items: Strain[] }>('collection', 'GET', undefined, controller.signal),
    ]).then(([cultures, strains]) => {
      if (controller.signal.aborted) return;
      setItems(cultures.items);
      setStrains(strains.items);
    }).catch(error => {
      if (!controller.signal.aborted) setError(message(error));
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [attempt]);

  useEffect(() => {
    const controller = new AbortController();
    setPreferenceReady(false);
    setPreferenceNotice('');
    setPreferenceError('');
    request<Preferences>(preferencePath, 'GET', undefined, controller.signal).then(value => {
      if (!controller.signal.aborted) { setPreferences(value); setPreferenceReady(true); }
    }).catch(error => {
      if (!controller.signal.aborted) setPreferenceError(message(error));
    });
    return () => controller.abort();
  }, [preferencePath, preferenceAttempt]);

  async function saveView() {
    setPreferenceSaving(true);
    setPreferenceError('');
    setPreferenceNotice('');
    try {
      setPreferences(await request<Preferences>(preferencePath, 'PUT', preferences));
      setPreferenceNotice('View saved for this tab.');
    } catch (error) {
      setPreferenceError(message(error));
    } finally {
      setPreferenceSaving(false);
    }
  }

  function updateView(patch: Partial<Preferences>) {
    setPreferences(previous => ({ ...previous, ...patch }));
    setPreferenceNotice('');
  }

  const needle = preferences.query.trim().toLocaleLowerCase();
  const matches = items.filter(item => {
    const isSyringe = item.culture_type === 'liquid' && item.form.toLowerCase() === 'syringe';
    if (summaryStatus) return !item.archived_at && item.lifecycle === summaryStatus
      && (!summaryType || (isSyringe ? 'syringes' : item.culture_type) === summaryType)
      && (summaryStatus === 'growing' ? item.culture_type !== 'spores' : !item.test_locked && !(isSyringe && item.remaining_ml === 0));
    return (tab === 'all' || item.culture_type === tab)
    && (!liquidForm || item.form.toLowerCase() === liquidForm)
    && (preferences.archive === 'all' || Boolean(item.archived_at) === (preferences.archive === 'archived'))
    && (!preferences.lifecycle || item.lifecycle === preferences.lifecycle)
    && [item.code, item.name, item.strain_name, item.form, materialLabel(item)].join(' ').toLocaleLowerCase().includes(needle);
  });
  if (preferences.sort === 'code') matches.sort((a, b) => a.code.localeCompare(b.code, undefined, { numeric: true }));
  if (preferences.sort === 'name') matches.sort((a, b) => a.name.localeCompare(b.name) || a.code.localeCompare(b.code));

  function registered(records: Culture[]) {
    const ids = new Set(records.map(record => record.id));
    setItems(previous => [...records, ...previous.filter(record => !ids.has(record.id))]);
    setSaved(records);
    setRegistering(null);
    setAttempt(previous => previous + 1);
    onChanged();
  }

  const storageWorkspace = category === 'spores' || category === 'slant';
  const strainsById = new Map(strains.map(strain => [strain.id, strain]));
  const showVolume = category === 'liquid';
  const statusText = (item: Culture) => (item.test_locked && item.lifecycle === 'ready'
    ? 'Test syringe · Awaiting release' : lifecycleLabels[item.lifecycle])
    + (item.review_required ? ' · Needs review' : '') + (item.archived_at ? ' · Archived' : '');
  const volumeText = (item: Culture) => item.remaining_ml === null ? 'Unmeasured'
    : item.syringe_content && item.remaining_ml === 0 ? 'Empty · 0 mL'
    : item.remaining_ml + (item.capacity_ml === null ? '' : ' / ' + item.capacity_ml) + ' mL';
  return <>
    {deletionNotice && <p className="notice" role="status">{deletionNotice}</p>}
    {selected && <CultureDetail key={selected} id={selected} cultures={items}
      logObservation={openingObservation && selected === initialCulture}
      onClose={() => { setOpeningObservation(false); setSelected(null); }}
      onRefreshList={() => { setAttempt(value => value + 1); onChanged(); }}
      onDeleted={(id, cleanupPending) => {
        setSelected(null);
        setOpeningObservation(false);
        setItems(previous => previous.filter(item => item.id !== id));
        setLabelIds(previous => previous.filter(item => item !== id));
        setSaved(previous => previous.filter(item => item.id !== id));
        setAttempt(value => value + 1);
        onChanged();
        setDeletionNotice(cleanupPending ? 'Record deleted. Photo file cleanup will retry at next launch.' : 'Record permanently deleted.');
      }}
      onCreate={source => {
        if (registering && !window.confirm('Replace the current registration draft?')) return;
        setSaved([]);
        setRegistering({ key: newRequestId(), source, mode: 'register' });
      }}
      onChanged={record => setItems(previous => [record, ...previous.filter(item => item.id !== record.id)])} />}
    <section className="panel">
      <div className="panel-heading"><h2>{summaryStatus ? lifecycleLabels[summaryStatus] + ' cultures' + (summaryType ? ' · ' + summaryCultureTypes[summaryType] : '')
        : liquidForm ? (liquidForm === 'jar' ? 'Jar records' : 'Syringe records')
        : storageWorkspace ? cultureTypes[category] : category ? cultureTypes[category] + ' records' : 'Culture Library'}</h2>
        {summaryStatus ? <IconLink href="#/cultures" label="All culture records" photo="records" />
          : category === 'spores' ? <IconLink href="#/grows" label="Record a print from a flush" photo="fruiting" />
          : category === 'slant' ? <IconLink href={cultureRoute('slant') + '?create=from'} label="Create a culture slant" photo="slant" />
          : <div className="form-actions">
        {liquidForm && <IconLink href="#/liquid-culture" label="All liquid cultures" photo="liquid" />}
        {category && <IconLink href={(liquidForm ? liquidRoute(liquidForm) : cultureRoute(category)) + '?create=from'} label={liquidForm === 'syringe' ? 'Draw from jar' : category === 'spawn' ? 'Make in lab' : 'Create from source'}
          photo={culturePhoto(liquidForm === 'syringe' ? 'syringes' : category)} />}
        <button disabled={loading || !!error || !!registering || !canRegister}
          onClick={() => { setSaved([]); setRegistering({ key: newRequestId(), mode: 'receive' }); }}>Receive Material</button></div>}
      </div>
      {storageWorkspace && <div className="tabs" aria-label="Spores/Slants views">
        {storageTabs.map(value => <button key={value} type="button" className={tab === value ? 'selected' : ''}
          aria-pressed={tab === value} disabled={preferenceSaving}
          onClick={() => { if (tab !== value) window.location.hash = cultureRoute(value); }}>{cultureTypes[value]}</button>)}
      </div>}
      {!summaryStatus && !category && <div className="tabs" aria-label="Culture types">
        {tabs.map(value => <button key={value} type="button" className={tab === value ? 'selected' : ''}
          disabled={preferenceSaving} aria-pressed={tab === value} onClick={() => {
            if (tab !== value) { setPreferenceReady(false); setTab(value); }
          }}>{value === 'all' ? 'All' : cultureTypes[value]}</button>)}
      </div>}
      {!summaryStatus && preferenceReady && <form className="culture-controls" onSubmit={event => { event.preventDefault(); void saveView(); }}>
        <fieldset disabled={preferenceSaving}>
          <legend className="sr-only">Preferences for this culture tab</legend>
          <label className="field">Search cultures
            <input type="search" maxLength={200} value={preferences.query} onChange={event => updateView({ query: event.target.value })}
              placeholder="Name, strain, form, or permanent ID" />
          </label>
          <div className="field"><label htmlFor="culture-visibility">Visibility</label><select id="culture-visibility" value={preferences.archive}
            onChange={event => updateView({ archive: event.target.value as Preferences['archive'] })}>
            <option value="current">Current</option><option value="archived">Archived</option><option value="all">All records</option>
          </select></div>
          <div className="field"><label htmlFor="culture-sort">Sort</label><select id="culture-sort" value={preferences.sort}
            onChange={event => updateView({ sort: event.target.value as Preferences['sort'] })}>
            <option value="recent">Recently updated</option><option value="code">Permanent ID</option><option value="name">Name</option>
          </select></div>
          <div className="field"><label htmlFor="culture-layout">Layout</label><select id="culture-layout" value={preferences.view}
            onChange={event => updateView({ view: event.target.value as Preferences['view'] })}>
            <option value="table">Table</option><option value="cards">Photo cards</option>
          </select></div>
          <button type="submit" className="secondary">Save this tab view</button>
          <StatusChoices label="Lifecycle" name="lifecycle-filter" value={preferences.lifecycle}
            labels={filterLabels} onChange={lifecycle => updateView({ lifecycle })}
            options={['', ...filterStatuses.filter(value => tab === 'all' || value === preferences.lifecycle
              || items.some(item => item.culture_type === tab && item.lifecycle === value)
              || (tab === 'spores' ? value === 'saved'
                : tab === 'slant' ? value === 'saved' || value === 'discarded'
                : ['growing', 'ready', 'discarded', 'consumed'].includes(value)))]} />
        </fieldset>
      </form>}
      {preferenceError && <div className="notice error" role="alert"><p>{preferenceError}</p>
        <button disabled={preferenceSaving} onClick={() => setPreferenceAttempt(value => value + 1)}>Reload tab preferences</button>
      </div>}
      {preferenceNotice && <p className="feature-message" role="status">{preferenceNotice}</p>}
      {loading || (!preferenceReady && !preferenceError) ? <p className="feature-message" role="status">Loading cultures…</p>
        : error ? <div className="notice error" role="alert"><p>{error}</p>
          <button onClick={() => setAttempt(value => value + 1)}>Retry cultures</button></div>
        : !preferenceReady ? null
        : !matches.length && summaryStatus ? <p className="feature-message">No {summaryStatus} cultures.</p>
        : !matches.length ? <div className="empty"><h3>{items.length ? 'No matching cultures' : 'No cultures registered in this view'}</h3>
          <p>{canRegister ? 'Register material or choose a different view.' : 'Add a strain in My Collection before registering physical material.'}</p>
          {!canRegister && <IconLink href="#/collection" label="Open My Collection" photo="reference-book" />}
        </div>
        : preferences.view === 'cards' ? <div className="reference-grid">{matches.map(item => {
          const strain = strainsById.get(item.strain_id);
          return <article className="reference-card" key={item.id}>
            <label><input type="checkbox" checked={labelIds.includes(item.id)} onChange={event => toggleLabel(item.id, event.target.checked)} />Label</label>
            {item.cover_id ? <PhotoThumbnail key={item.cover_id} id={item.cover_id} alt={'Lab cover photo of ' + item.code} />
              : strain?.has_picture ? <img className="culture-thumbnail" src={strainPictureUrl(strain)}
                  alt={strain.name + ' profile picture'} loading="lazy" /> : null}
            <span className="record-code">{item.code}</span><h3>{item.name}</h3>
            <p>{item.strain_name} · {materialLabel(item)}</p>
            <p>{statusText(item)}</p>
            {showVolume && <p>{volumeText(item)}</p>}
            <button className="secondary" onClick={() => setSelected(item.id)} aria-label={'View ' + item.code}>View record</button>
          </article>;
        })}</div>
        : <div className="table-scroll" role="region" aria-label="Culture records" tabIndex={0}>
          <table><caption className="sr-only">Individual cultures</caption>
            <thead><tr>{['Permanent ID', 'Name', 'Strain', 'Type', 'Status', ...(showVolume ? ['Remaining / capacity'] : []), 'Last observation'].map(label =>
              <th scope="col" key={label}>{label}</th>)}</tr></thead>
            <tbody>{matches.map(item => <tr key={item.id}>
              <td><label><input type="checkbox" checked={labelIds.includes(item.id)} onChange={event => toggleLabel(item.id, event.target.checked)} />Label</label>
                <button className="secondary record-code" onClick={() => setSelected(item.id)}
                aria-label={'View ' + item.code}>{item.code}</button></td>
              <td>{item.name}</td><td>{item.strain_name}</td><td>{materialLabel(item)}</td>
              <td>{statusText(item)}</td>
              {showVolume && <td>{volumeText(item)}</td>}
              <td>{item.last_observed_on ?? 'None recorded'}</td>
            </tr>)}</tbody>
          </table>
        </div>}
      <RecordLabels ids={matches.filter(item => labelIds.includes(item.id)).map(item => item.id)} />
    </section>
    {!loading && !error && missingSource && <p className="notice error" role="alert">{creationSourceInstructions[destination]}
      <IconLink href={'#/cultures?record=' + encodeURIComponent(sourceId)} label="Open source record" photo={sourceRecord ? recordPhoto(sourceRecord) : "records"} />
    </p>}
    {registering && canRegister && !loading && !error && !missingSource && <CultureRegistration key={registering.key} strains={strains}
      cultures={items} initialSource={linkedSource ?? registering.source} preset={registering.preset} mode={registering.mode} liquidForm={liquidForm}
      fixedType={category} type={category ?? registering.preset ?? registering.source?.culture_type ?? (tab === 'all' || tab === 'slant' ? 'agar' : tab)}
      onSaved={registered} onCancel={() => {
        if (window.confirm('Discard this unsaved registration?')) setRegistering(null);
      }} />}
    {!!saved.length && <section className="panel">
      <div className="panel-heading"><h2>Registration complete</h2></div>
      <div className="settings-content">
        <p role="status">{saved.length} {saved.length === 1 ? 'culture registered' : 'cultures registered'}.</p>
        <RecordLabels ids={saved.map(record => record.id)} />
        <div className="form-actions">{saved.map(record => <button key={record.id} className="secondary"
          onClick={() => setSelected(record.id)}>{record.code}</button>)}</div>
      </div>
    </section>}
  </>;
}
