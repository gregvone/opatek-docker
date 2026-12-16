import { IconLink, type LinkPhoto } from './IconLink';
import { Workflows } from './features/Workflows';
import { AcInfinitySettings, BoomRoom } from './features/BoomRoom';
import { StorageBox } from './features/StorageBox';
import { LabelSettings } from './features/RecordLabels';
import { Dashboard } from './features/Dashboard';
import { MaterialAlerts, ReminderPolicy } from './features/ReminderSettings';
import { FruitingContainers } from './features/FruitingContainers';
import { ContainerDetail, openContainerStages } from './features/GrowContainer';
import { Recipes } from './features/Recipes';
import { cultureRoutes, cultureTypes, summaryCultureType, type CultureType, type LiquidForm } from './features/cultureTypes';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Collection } from './features/Collection';
import { Cultures } from './features/Cultures';
import { LineageWorkspace } from './features/Lineage';
import { Inventory } from './features/Inventory';
import { ContaminationHistory } from './features/ContaminationHistory';
import { getHealth, getStorage, getSession, appearanceRequest, type Appearance, type StorageSummary } from './api';
import { BackupRestore } from './features/BackupRestore';

const pages = [
  ['command-center', 'Command Center', ''],
  ['dark-box', 'Dark Box', ''],
  ['boom-room', 'Boom Room', 'Fruiting containers and tent conditions.'],
  ['chill-box', 'Chill Box', ''],
  [cultureRoutes.agar, cultureTypes.agar, 'Register and view agar records.'],
  ['liquid-jars', 'Liquid Culture Jars', 'Track jar capacity and remaining liquid.'],
  ['liquid-syringes', 'Syringes', 'Track liquid culture and spore syringes.'],
  [cultureRoutes.spores, 'Spores/Slants', 'View saved spore prints and culture slants.'],
  [cultureRoutes.spawn, cultureTypes.spawn, 'Register and view spawn records.'],
  ['collection', 'My Collection', 'Manage strain profiles and see photos from linked records.'],
  ['inventory', 'Inventory', 'Materials, equipment, and their movement through your lab.'],
  ['recipes', 'Recipes', 'Save mixes and compare recorded harvests.'],
  ['grows', 'Grows & Harvests', 'From individual containers to measured harvests.'],
  ['lineage', 'Lineage & Provenance', 'Trace records back to their sources.'],
  ['contamination-history', 'Contamination History', 'Search reported incidents, discard history, and test outcomes.'],
  ['workflows', 'Lab Workflows', 'Create and receive lab records, then review their sources and history.'],
  ['settings', 'Settings', ''],
] as const;
type PageId = typeof pages[number][0];
const workspacePhotos: Record<PageId, LinkPhoto> = {
  'dark-box': 'dark-box', 'boom-room': 'boom-room', 'chill-box': 'chill-box',
  'command-center': 'bench', agar: 'plate', 'liquid-jars': 'liquid', 'liquid-syringes': 'syringes',
  'spore-prints': 'slant', spawn: 'grain', collection: 'plate', inventory: 'grain',
  recipes: 'recipe-book', grows: 'fruiting', lineage: 'grain', workflows: 'plate',
  'contamination-history': 'plate',
  settings: 'bench',
};
const readLocation = () => window.location.hash.slice(2);

function Panel({ title, children, aside }: { title: string; children: ReactNode; aside?: ReactNode }) {
  return <section className="panel"><div className="panel-heading"><h2>{title}</h2>{aside}</div>{children}</section>;
}
function Empty({ title, children }: { title: string; children: ReactNode }) {
  return <div className="empty"><span className="empty-mark" aria-hidden="true">○</span><h3>{title}</h3><p>{children}</p></div>;
}
function Tabs({ items, active, onChange }: { items: string[]; active: string; onChange: (value: string) => void }) {
  return <div className="tabs" aria-label="Workspace views">{items.map(item => <button key={item} type="button" className={item === active ? 'selected' : ''} aria-pressed={item === active} onClick={() => onChange(item)}>{item}</button>)}</div>;
}

export function App() {
  const [location, setLocation] = useState(readLocation);
  const [phoneMenu, setPhoneMenu] = useState<'more' | 'create' | null>(null);
  const [pageRoute, routeQuery] = location.split('?');
  const route = pageRoute || 'command-center';
  const routeParams = new URLSearchParams(routeQuery);
  const create = routeParams.get('create');
  const culturePreset = create === 'agar' || create === 'liquid' || create === 'spawn' ? create : undefined;
  const [connection, setConnection] = useState('checking');
  const [attempt, setAttempt] = useState(0);
  const [storage, setStorage] = useState<StorageSummary | null>(null);
  const [appearance, setAppearance] = useState<Appearance | null>(null);
  const [token, setToken] = useState('');
  const [saving, setSaving] = useState(false);
  const [preferenceError, setPreferenceError] = useState('');
  const [preferenceNotice, setPreferenceNotice] = useState('');
  const [preferenceAttempt, setPreferenceAttempt] = useState(0);
  const [settingsTab, setSettingsTab] = useState('Appearance');
  useEffect(() => {
    if (route === 'settings') {
      const tab = new URLSearchParams(routeQuery).get('tab');
      if (tab === 'reminders') setSettingsTab('Reminders');
      if (tab === 'integrations') setSettingsTab('Integrations');
    }
  }, [route, routeQuery]);
  const heading = useRef<HTMLHeadingElement>(null);
  const firstRoute = useRef(true);
  const liquidForm: LiquidForm | undefined = route === 'liquid-jars' ? 'jar' : route === 'liquid-syringes' ? 'syringe' : undefined;
  const category = liquidForm ? 'liquid' : (Object.keys(cultureRoutes) as CultureType[]).find(type => cultureRoutes[type] === route);
  const workspaceRoute = route === cultureRoutes.slant ? cultureRoutes.spores : route;
  const page = route === 'cultures'
    ? ['cultures', 'Cultures', 'Individual records. A clear history for every culture.'] as const
    : route === cultureRoutes.liquid ? [route, cultureTypes.liquid, 'Register and view liquid culture records.'] as const
    : pages.find(p => p[0] === workspaceRoute);
  const subtitle = page?.[2] ?? 'Choose a workspace from the sidebar.';
  const headingPhoto = workspacePhotos[workspaceRoute as PageId] ?? (route === cultureRoutes.liquid ? 'liquid' : 'plate');
  const collapsed = appearance?.sidebar_collapsed ?? false;
  useEffect(() => { const changed = () => { setLocation(readLocation()); setPhoneMenu(null); }; window.addEventListener('hashchange', changed); return () => window.removeEventListener('hashchange', changed); }, []);
  useEffect(() => {
    document.title = `${page?.[1] ?? 'Page not found'} · Opa TEK`;
    if (firstRoute.current) firstRoute.current = false;
    else heading.current?.focus();
  }, [route]);
  useEffect(() => {
    const controller = new AbortController(); let active = true;
    const timeout = window.setTimeout(() => controller.abort(), 5000);
    setConnection('checking'); setStorage(null);
    Promise.all([getHealth(controller.signal), getStorage(controller.signal)]).then(([, summary]) => {
      if (active) { setConnection('connected'); setStorage(summary); }
    }).catch(() => { if (active) setConnection('unavailable'); }).finally(() => window.clearTimeout(timeout));
    return () => { active = false; controller.abort(); window.clearTimeout(timeout); };
  }, [attempt]);
  useEffect(() => {
    const controller = new AbortController(); let active = true;
    const timeout = window.setTimeout(() => controller.abort(), 5000);
    setPreferenceError(''); setPreferenceNotice(''); setAppearance(null);
    getSession(controller.signal).then(async key => { const value = await appearanceRequest(key, undefined, controller.signal); if (active) { setToken(key); setAppearance(value); } })
      .catch(error => { if (active) setPreferenceError(error.message); }).finally(() => window.clearTimeout(timeout));
    return () => { active = false; controller.abort(); window.clearTimeout(timeout); };
  }, [preferenceAttempt]);
  async function saveCollapsed(value: boolean) {
    if (!appearance || saving) return;
    setSaving(true); setPreferenceError(''); setPreferenceNotice('');
    const controller = new AbortController(); const timeout = window.setTimeout(() => controller.abort(), 5000);
    try { setAppearance(await appearanceRequest(token, { ...appearance, sidebar_collapsed: value }, controller.signal)); setPreferenceNotice('Sidebar preference saved.'); }
    catch (error) { setPreferenceError(error instanceof Error ? error.message : 'Could not save preference. Reload preferences to check the saved value.'); }
    finally { window.clearTimeout(timeout); setSaving(false); }
  }
  const status = routeParams.get('status');
  let content: ReactNode;
  if (route === 'command-center') content = <Dashboard connection={connection} />;
  else if (route === 'dark-box' || route === 'chill-box') content = <StorageBox key={route} box={route} />;
  else if (route === 'cultures' || category) content = <Cultures key={location} category={category} liquidForm={liquidForm}
    summaryStatus={route === 'cultures' && (status === 'growing' || status === 'ready') ? status : undefined}
    summaryType={summaryCultureType(routeParams.get('type'))}
    logObservation={routeParams.get('tab') === 'observations'}
    initialCreate={create === '1' || create === 'receive' || create === 'from' || !!culturePreset}
    mode={create === 'from' ? 'from' : create === 'receive' ? 'receive' : 'register'}
    sourceId={routeParams.get('source')} preset={culturePreset} initialCulture={routeParams.get('record')}
    onChanged={() => setAttempt(x => x + 1)}/>;
  else if (route === 'collection') content = <Collection selectedId={routeParams.get('strain')} onChanged={() => setAttempt(x => x + 1)}/>;
  else if (route === 'inventory') content = <Inventory key={location} showHistory={routeParams.get('history') === '1'}/>;
  else if (route === 'recipes') content = <Recipes key={location} initialCategory={routeParams.get('category')}
    selected={routeParams.get('recipe')} />;
  else if (route === 'boom-room') content = <BoomRoom />;
  else if (route === 'grows') {
    const containerId = routeParams.get('container');
    content = containerId ? <ContainerDetail key={containerId} id={containerId} initialTab={routeParams.get('tab')} />
      : <FruitingContainers key={location} creating={create === 'container'}
          sourceId={routeParams.get('source')} status={status === 'open' ? status
            : openContainerStages.find(stage => stage === status)} />;
  }
  else if (route === 'lineage') content = <LineageWorkspace key={location} initialCulture={routeParams.get('culture') ?? ''}/>;
  else if (route === 'contamination-history') content = <ContaminationHistory key={location}/>;
  else if (route === 'workflows') content = <Workflows/>;
  else if (route === 'settings') content = <Panel title="Workspace Settings">
    <Tabs items={['Appearance', 'Reminders', 'Integrations', 'Data & Backups', 'Help & Credits']}
      active={settingsTab} onChange={setSettingsTab}/>
    <div className="settings-content">
      {settingsTab === 'Appearance' ? <><h3>Navigation</h3>
        <p>Choose photos with workspace names or a compact sidebar. Your choice is saved in this Opa TEK workspace.</p>
        <label className="check-field"><input type="checkbox" checked={collapsed} disabled={!appearance || saving}
          onChange={e => void saveCollapsed(e.target.checked)}/><span>Use a compact sidebar</span></label>
        <p className="muted">Hover over a photo or focus it with the keyboard to see its label.</p>
      </> : settingsTab === 'Reminders' ? <><MaterialAlerts/><ReminderPolicy/></>
        : settingsTab === 'Integrations' ? <><AcInfinitySettings/><LabelSettings/></>
          : settingsTab === 'Data & Backups' ? <><h3>Your Docker workspace</h3>
            <p>{storage ? `${storage.record_count} saved records. Data is stored in the Docker volume.` : 'Storage is unavailable.'}</p>
            <BackupRestore onRestored={() => setAttempt(value => value + 1)}/>
          </> : <><h3>Opa TEK</h3><p>A personal laboratory workspace with a strain collection.</p>
            <h3>Fonts & imagery</h3><p>Manrope is bundled under the SIL Open Font License. The supplied logo and lab artwork are decorative.</p>
            <h3>Using Opa TEK</h3><p>Add and edit strains in My Collection. Register material with a saved strain, then find its record photos on the strain page.</p>
          </>}
    </div>
  </Panel>;
  else content = <Panel title="Page not found"><Empty title="This workspace doesn’t exist"><IconLink href="#/command-center" label="Return to Command Center" photo="bench" /></Empty></Panel>;

  return <div className={'app-shell' + (collapsed ? ' compact' : '')} data-workspace={route}>
    <IconLink className="skip-link" href="#main-content" label="Skip to content" photo="bench"
      onClick={event => { event.preventDefault(); heading.current?.focus(); }} />
    <aside className="sidebar" aria-label="Workspace sidebar">
      <div className="sidebar-home sidebar-label sidebar-brand">OpaTEK</div>
      <nav aria-label="Main navigation">
        {pages.map(([id, title]) => <div className="sidebar-entry" key={id}>
          <IconLink href={'#/' + id} data-destination={id}
            aria-current={workspaceRoute === id ? 'page' : undefined} label={title} photo={workspacePhotos[id]} />
          <span className="sidebar-label" aria-hidden="true">{title}</span>
        </div>)}
      </nav>
      <div className="sidebar-bottom">
        <button className="collapse-button" disabled={!appearance || saving} onClick={() => void saveCollapsed(!collapsed)}
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} aria-expanded={!collapsed}>
          <span aria-hidden="true">{collapsed ? '»' : '«'}</span>
        </button>
      </div>
    </aside>
    <div className="workspace">
      <header className="topbar">
        <span>OpaTEK {route !== 'command-center' && <span className="breadcrumb">/ {page?.[1] ?? 'Not found'}</span>}</span>
        <span className={'connection-badge ' + connection}>
          <span aria-hidden="true">●</span>
          {connection === 'connected' ? 'Local workspace connected' : connection === 'checking' ? 'Checking local workspace…' : 'Local workspace unavailable'}
        </span>
      </header>
      <main id="main-content">
        {route === 'command-center' ? <h1 className="sr-only" ref={heading} tabIndex={-1}>Command Center</h1>
          : <div className="page-heading">
            <span className={'workspace-heading-photo lab-photo ' + headingPhoto} aria-hidden="true" />
            <div>
              <h1 ref={heading} tabIndex={-1}>{page?.[1] ?? 'Page not found'}</h1>
              {subtitle && <p>{subtitle}</p>}
            </div>
          </div>}
      {connection !== 'connected' && <div className="notice" role="status"><p>{connection === 'checking' ? 'Checking your Opa TEK server and database…' : 'The Opa TEK server is unavailable. Check its deployment, then retry.'}</p><button disabled={connection === 'checking'} onClick={() => setAttempt(x => x + 1)}>Check again</button></div>}
      {preferenceError && <div className="notice error" role="alert"><p>{preferenceError}</p><button disabled={saving} onClick={() => setPreferenceAttempt(x => x + 1)}>Reload preferences</button></div>}
      <div className="sr-only" role="status">{saving ? 'Saving sidebar preference…' : preferenceNotice}</div>
      {content}
      <footer><span>Opa TEK · Local by design</span><span>Laboratory records & strain collection</span></footer>
    </main></div>
    <nav className="phone-nav" aria-label="Phone navigation">
      <a href="#/command-center" aria-current={route === 'command-center' ? 'page' : undefined}>Home</a>
      <a href="#/cultures">Records</a>
      <button type="button" aria-expanded={phoneMenu === 'create'} onClick={() => setPhoneMenu(phoneMenu === 'create' ? null : 'create')}>Create</button>
      <button type="button" aria-expanded={phoneMenu === 'more'} onClick={() => setPhoneMenu(phoneMenu === 'more' ? null : 'more')}>More</button>
    </nav>
    {phoneMenu && <section className="phone-menu" aria-label={phoneMenu === 'create' ? 'Create records' : 'More workspaces'}>
      <div className="phone-menu-head"><strong>{phoneMenu === 'create' ? 'Quick Create' : 'Workspaces'}</strong>
        <button className="secondary" onClick={() => setPhoneMenu(null)}>Close</button></div>
      <div className="phone-menu-links">{phoneMenu === 'create' ? [
        ['#/liquid-jars?create=from','Liquid Culture'],['#/liquid-syringes?create=receive','Receive Syringe'],['#/agar?create=agar','Agar Plate'],['#/spawn?create=spawn','Spawn'],['#/grows?create=container','Fruiting Container'],
      ].map(([href,label])=><a href={href} key={href}>{label}</a>) : pages.map(([id,label])=><a href={'#/'+id} key={id}>{label}</a>)}</div>
    </section>}
  </div>;
}
