import { useEffect, useState, type ReactNode } from 'react';
import { recordActions } from './recordActions';
import { message, request, strainPictureUrl } from './client';
import { lifecycleLabels, summaryCultureTypes, type CultureType, type CultureSummaryStatus, type Lifecycle, type SummaryCultureType } from './cultureTypes';
import { IconLink, PhotoArtwork, PhotoButton, type LinkPhoto } from '../IconLink';
import { culturePhoto, recordPhoto } from '../linkPhotos';
import { containerLabels, openContainerStages, type ContainerState, type OpenContainerStage } from './GrowContainer';
import { RoomConditionsWidget } from './RoomConditionsWidget';
import { MaterialDecision, StartCultureTest } from './MaterialDialogs';

const rooms = [
  ['dark-box', 'Dark Box'],
  ['boom-room', 'Boom Room'],
  ['chill-box', 'Chill Box'],
] as const;
type Room = typeof rooms[number][0];

type ActiveCulture = {
  id: string; code: string; name: string; strain_name: string; culture_type: CultureType;
  lifecycle: Lifecycle; observed_on: string | null; is_syringe: number;
  cover_id: string | null; strain_id: string; strain_revision: number; strain_has_picture: number;
  lifecycle_recorded_at: string | null;
};
type Reminder = {
  culture_id: string; code: string; name: string; kind: 'observation' | 'confirmation';
  cause: string; due_on: string; culture_type: CultureType; is_syringe: number;
};
type Action = 'snooze' | 'dismiss' | 'keep_growing' | 'mark_ready';
type Activity = {
  event_id: string; sequence: number; occurred_at: string; kind: string; target_id: string | null;
  code: string | null; name: string; action: string; value: string | null;
  culture_type: CultureType | null; form: string | null;
};
type CultureReview = { id: string; code: string; name: string; revision: number;
  kind: 'culture' | 'container'; can_discard: number };
type FailedJarTest = Pick<CultureReview, 'id' | 'code' | 'name' | 'revision'> & {
  can_retest: number; failed_attempt_count: number; failed_plate_count: number; last_failed_at: string | null;
  current_plate_count: number; current_failed_plate_count: number;
};
type DashboardData = {
  today: string; active: ActiveCulture[]; attention: Reminder[]; ready_count: number;
  culture_counts: Record<CultureSummaryStatus, Partial<Record<SummaryCultureType, number>>>;
  stage_alerts: { id: string; code: string; name: string; key: string; label: string; detail: string;
    kind: 'culture' | 'container'; material: 'agar' | 'jar' | 'syringe' | 'spawn' | 'container' }[];
  open_containers: number; container_stages: Partial<Record<OpenContainerStage, number>>; activity: Activity[];
  rooms: Record<Room, { count: number; temperature_f: number | null }>;
  culture_reviews?: CultureReview[];
  failed_jar_tests?: FailedJarTest[];
  inventory: { consumables: number; empty: number; equipment: number; allocated: number };
};
const alertPhotos = {
  agar: 'plate', jar: 'liquid', syringe: 'syringes', spawn: 'grain', container: 'fruiting',
} as const satisfies Record<DashboardData['stage_alerts'][number]['material'], LinkPhoto>;

const reminderActions = {
  mark_ready: { label: 'Mark Ready', photo: 'mark-ready' },
  snooze: { label: 'Snooze until tomorrow', photo: 'snooze' },
  dismiss: { label: 'Dismiss occurrence', photo: 'dismiss' },
  keep_growing: { label: 'Keep growing', photo: 'keep-growing' },
} as const satisfies Record<Action, { label: string; photo: LinkPhoto }>;

const cultureLink = (id: string) => '#/cultures?record=' + id;
const actionLabels: Record<string, string> = {
  registered: 'Record created', archive: 'Archived', restore: 'Restored to view',
  observation: 'Observation saved', harvest: 'Harvest measured', harvest_correction: 'Harvest corrected',
  adjustment: 'Stock adjusted', allocation: 'Equipment allocated', release: 'Equipment released',
  registration: 'Registration inventory posted', correction: 'Stock corrected',
};

function Panel({ title, aside, children, className = '', hideHeading = false }: {
  title: string; aside?: ReactNode; children: ReactNode; className?: string; hideHeading?: boolean;
}) {
  return <section className={['panel', 'dashboard-panel', className].filter(Boolean).join(' ')}>
    {hideHeading ? <h2 className="sr-only">{title}</h2>
      : <div className="panel-heading"><h2>{title}</h2>{aside}</div>}
    {children}
  </section>;
}

const quickActions = [
  { ...recordActions.liquid, href: '#/liquid-jars?create=from', title: 'Liquid Culture', label: 'Create liquid culture jar' },
  { href: '#/liquid-syringes?create=receive', art: 'syringes', title: 'Receive Syringe', label: 'Receive an external syringe' },
  { ...recordActions.agar, title: 'Agar Plate' },
  recordActions.spawn,
  { ...recordActions.fruiting, title: 'Fruiting Container' },
] as const;

function DashboardRooms({ connection, readings }: {
  connection: string; readings?: DashboardData['rooms'];
}) {
  return <section className="dashboard-room-cards" aria-label="Lab rooms">
    {rooms.map(([room, title]) => {
      const reading = readings?.[room];
      const count = reading?.count;
      const unit = room === 'boom-room' ? 'container' : 'item';
      return <a className={'dashboard-room-card ' + room} href={'#/' + room} key={room} aria-labelledby={'dashboard-' + room}>
        <PhotoArtwork photo={room} className="dashboard-room-photo" />
        <h2 id={'dashboard-' + room}>{title}</h2>
        {room === 'boom-room' && <RoomConditionsWidget localConnection={connection} />}
        <span className="dashboard-room-footer">
          <span>{count == null ? 'Count unavailable' : count + ' ' + unit + (count === 1 ? '' : 's')}</span>
          {room !== 'boom-room' && <span>{reading?.temperature_f != null
            ? reading.temperature_f + ' °F' : reading ? 'Temperature unset' : 'Temperature unavailable'}</span>}
        </span>
      </a>;
    })}
  </section>;
}

function reminderButtons(kind: Reminder['kind']): readonly Action[] {
  return kind === 'confirmation' ? ['mark_ready', 'snooze', 'keep_growing'] : ['snooze', 'dismiss'];
}

function activityLink(item: Activity) {
  if (item.kind === 'culture' && item.target_id) return cultureLink(item.target_id);
  if (item.kind === 'container') return '#/grows?container=' + item.target_id;
  if (item.kind === 'inventory') return '#/inventory?history=1';
  return '#/collection';
}

export function Dashboard({ connection }: { connection: string }) {
  const [data, setData] = useState<DashboardData | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [pending, setPending] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [attentionLimit, setAttentionLimit] = useState(6);
  const [discardReview, setDiscardReview] = useState<Pick<CultureReview, 'id' | 'code'> | null>(null);
  const [containerDiscard, setContainerDiscard] = useState<Pick<CultureReview, 'id' | 'code'> | null>(null);
  const [retest, setRetest] = useState<FailedJarTest | null>(null);
  const [activeView, setActiveView] = useState<'cards'|'list'>(() => localStorage.getItem('opatek-active-cultures-view') === 'list' ? 'list' : 'cards');

  useEffect(() => {
    if (connection !== 'connected' || pending) return;
    const controller = new AbortController();
    const load = () => {
      if (document.hidden) return;
      request<DashboardData>('dashboard', 'GET', undefined, controller.signal).then(value => {
        if (!controller.signal.aborted) { setData(value); setError(''); }
      }).catch(error => { if (!controller.signal.aborted) setError(message(error)); });
    };
    load();
    const interval = window.setInterval(load, 60000);
    document.addEventListener('visibilitychange', load);
    return () => {
      controller.abort();
      window.clearInterval(interval);
      document.removeEventListener('visibilitychange', load);
    };
  }, [attempt, connection, pending]);

  async function act(item: Reminder, action: Action) {
    if (pending) return;
    if (action === 'mark_ready' && !window.confirm('Mark ' + item.code + ' Ready?')) return;
    setPending(true);
    setError('');
    setNotice('');
    try {
      await request('dashboard/reminders', 'PUT', {
        culture_id: item.culture_id, kind: item.kind, cause: item.cause, due_on: item.due_on,
        action, confirmed: true,
      });
      setData(previous => previous && ({
        ...previous, attention: previous.attention.filter(row => row.cause !== item.cause || row.culture_id !== item.culture_id),
      }));
      setNotice(action === 'mark_ready' ? item.code + ' marked Ready.'
        : action === 'snooze' ? 'Reminder snoozed until tomorrow.'
        : action === 'dismiss' ? 'This observation reminder was dismissed.'
        : item.code + ' will stay Growing.');
    } catch (error) { setNotice(message(error)); }
    finally { setPending(false); }
  }

  async function resolveReview(item: CultureReview) {
    if (pending) return;
    setPending(true);
    setNotice('');
    try {
      const path = (item.kind === 'container' ? 'containers/' : 'cultures/') + item.id;
      const confirmation = { revision: item.revision, confirmed: true };
      await request(path + '/clear-review', 'POST', confirmation);
      setNotice(item.code + ' kept. Review flag cleared.');
    } catch (error) { setNotice(message(error)); }
    finally { setPending(false); }
  }

  const summaries = [
    ['Growing cultures', data?.active.length, '#/cultures?status=growing', 'plate', 'growing'],
    ['Ready cultures', data?.ready_count, '#/cultures?status=ready', 'liquid', 'ready'],
    ['Open fruiting containers', data?.open_containers, '#/grows?status=open', 'fruiting'],
  ] as const;
  const reviews = data?.culture_reviews ?? [];
  const failedJarTests = data?.failed_jar_tests ?? [];
  const attentionCount = data && data.attention.length + data.stage_alerts.length + reviews.length + failedJarTests.length;

  return <div className="command-center-view">
    {retest && <StartCultureTest<unknown> jar={retest} retest close={() => setRetest(null)} saved={() => {
      setNotice(retest.code + ' retest started.');
      setRetest(null);
      setAttempt(value => value + 1);
    }} />}
    {discardReview && <MaterialDecision<unknown> record={discardReview} mode="discard" close={() => setDiscardReview(null)} saved={() => {
      setNotice(discardReview.code + ' discarded.');
      setDiscardReview(null);
      setAttempt(value => value + 1);
    }} />}
    {containerDiscard && <MaterialDecision<unknown> record={containerDiscard} mode="discard" kind="container"
      close={() => setContainerDiscard(null)} saved={() => {
        setNotice(containerDiscard.code + ' discarded.');
        setContainerDiscard(null);
        setAttempt(value => value + 1);
      }} />}
    {error && <div className="notice error" role="alert"><p>{error}</p>
      <button className="secondary" onClick={() => setAttempt(value => value + 1)}>Refresh Command Center</button></div>}
    {notice && <p className="notice" role="status">{notice}</p>}
    <div className="dashboard-mobile-top">
    <a className="dashboard-attention-banner" href="#attention-panel" onClick={event => {
      event.preventDefault();
      document.getElementById('attention-panel')?.focus();
    }}>
      <PhotoArtwork photo="grain" className="dashboard-attention-photo" />
      <span className="dashboard-attention-icon" aria-hidden="true">⚠</span>
      <span>{attentionCount == null ? 'Needs Attention' : attentionCount === 0 ? 'Nothing Needs Attention'
        : attentionCount + (attentionCount === 1 ? ' Needs Attention' : ' Need Attention')}</span>
      <span aria-hidden="true">›</span>
    </a>
    <DashboardRooms connection={connection} readings={data?.rooms} />
    </div>
    <Panel title="Quick Create" className="dashboard-quick-create" hideHeading>
      <div className="dashboard-links">
        {quickActions.map(({ title, label, href, art }) =>
          <a className="dashboard-action" href={href} key={title} aria-label={title + ' — ' + label}>
            <PhotoArtwork photo={art} className="quick-create-photo" />
            <span>{title}</span>
          </a>)}
      </div>
    </Panel>
    <Panel title="Active Cultures" className="dashboard-active" hideHeading>
      <div className="room-view-tools"><div role="group" aria-label="Active culture display">
        <button type="button" className={activeView==='cards'?'selected':'secondary'} aria-pressed={activeView==='cards'} onClick={()=>{setActiveView('cards');localStorage.setItem('opatek-active-cultures-view','cards')}}>Photo cards</button>
        <button type="button" className={activeView==='list'?'selected':'secondary'} aria-pressed={activeView==='list'} onClick={()=>{setActiveView('list');localStorage.setItem('opatek-active-cultures-view','list')}}>List</button>
      </div></div>
      {data?.active.length ? <ul className="dashboard-records" aria-label="Active cultures">
        {data.active.map(item => {
          const imageUrl = item.cover_id ? '/api/v1/culture-photos/' + item.cover_id + '?thumbnail=true'
            : item.strain_has_picture ? strainPictureUrl({ id: item.strain_id, revision: item.strain_revision }) : null;
          return <li key={item.id}>
            <a className={'dashboard-record' + (activeView==='list'?' dashboard-record-list':'')} href={cultureLink(item.id)}
              aria-label={item.code + ' ' + (item.strain_name || item.name)}>
              {activeView==='cards' && (imageUrl ? <img src={imageUrl} alt="" loading="lazy" />
                : <PhotoArtwork photo={recordPhoto(item)} className="dashboard-record-photo" />)}
              <span className="dashboard-record-copy">
                <strong>{item.strain_name || item.name}</strong>
                <span>{item.name} · {item.code}</span>
                <span className="dashboard-state">{lifecycleLabels[item.lifecycle]} · {item.lifecycle_recorded_at
                  ? Math.max(0,Math.floor((Date.now()-new Date(item.lifecycle_recorded_at).getTime())/86400000))+' day(s) in status'
                  : 'days in status unavailable'}</span>
                <span>Last observation {item.observed_on || 'unavailable'}</span>
              </span>
            </a>
          </li>;
        })}
      </ul> : <p className="panel-copy">{data ? 'No growing cultures.' : 'Waiting for workspace data.'}</p>}
      <div className="dashboard-panel-tools"><IconLink href="#/cultures" label="View cultures" photo="records" /></div>
    </Panel>
    <div className="summaries dashboard-summaries">
      {summaries.map(([label, value, href, art, status]) => <div className="summary" key={label}>
        <div className="dashboard-summary-row">
          <IconLink className="dashboard-summary-photo" href={href} label={label + ' ' + (value ?? '-')} photo={art} />
          <span className="dashboard-summary-label">
            <span className="eyebrow">{label}</span><strong>{value ?? '—'}</strong>
          </span>
        </div>
        {status && !!value && data &&
          <ul className="dashboard-culture-types" aria-label={label + ' by type'}>
            {(Object.keys(summaryCultureTypes) as SummaryCultureType[]).map(type => {
              const count = data.culture_counts[status][type];
              return count ? <li key={type}>
                <span>{summaryCultureTypes[type]} <strong>{count}</strong></span>
                <IconLink href={href + '&type=' + type} label={summaryCultureTypes[type] + ' ' + count} photo={culturePhoto(type)} />
              </li> : null;
            })}
          </ul>}
        {art === 'fruiting' && !!data?.open_containers &&
          <ul className="dashboard-container-stages" aria-label="Open fruiting container stages">
            {openContainerStages.map(stage => {
              const count = data.container_stages[stage];
              if (!count) return null;
              return <li key={stage}>
                <span>{containerLabels[stage]} <strong>{count}</strong></span>
                <IconLink href={'#/grows?status=' + stage} label={containerLabels[stage] + ' ' + count} photo="fruiting" />
              </li>;
            })}
          </ul>}
      </div>)}
    </div>
      <Panel title="Needs Attention" className="dashboard-attention" aside={<IconLink href="#/settings?tab=reminders" label="Reminder settings" photo="settings" />}>
        <div id="attention-panel" tabIndex={-1} aria-label="Needs Attention">
          {!!failedJarTests.length && <ul className="dashboard-items" aria-label="Liquid culture tests needing retest">
            {failedJarTests.map(item => <li key={item.id}>
              <a href={cultureLink(item.id)}>{item.code} · {item.name}</a>
              <p>{item.current_failed_plate_count} of {item.current_plate_count} plates failed in this attempt; {item.failed_attempt_count} failed attempt(s) total.
                {' '}{item.last_failed_at ? 'Last failure ' + new Date(item.last_failed_at).toLocaleDateString() + '. ' : ''}
                This is one affected jar; it remains in Testing.</p>
              <div className="reminder-actions">
                <button className="secondary" disabled={pending || !item.can_retest} onClick={() => setRetest(item)}>Retest</button>
                <button className="secondary" disabled={pending} onClick={() => setDiscardReview(item)}>Discard</button>
              </div>
            </li>)}
          </ul>}
          {!!reviews.length && <ul className="dashboard-items" aria-label="Contamination review">
            {reviews.map(item => <li key={item.id}>
              <a href={item.kind === 'container' ? '#/grows?container=' + item.id : cultureLink(item.id)}>
                {item.code} · {item.name}</a>
              <p>Source discarded. Review before use.</p>
              <div className="reminder-actions">
                <button className="secondary" disabled={pending} onClick={() => void resolveReview(item)}>Keep and clear flag</button>
                {!!item.can_discard && <button className="secondary" disabled={pending} onClick={() => {
                  if (item.kind === 'container') setContainerDiscard(item);
                  else setDiscardReview(item);
                }}>Discard</button>}
              </div>
            </li>)}
          </ul>}
          {!!data?.stage_alerts.length && <ul className="dashboard-items" aria-label="Lifecycle alerts">
            {data.stage_alerts.map(item => <li key={item.id + item.key}>
              <IconLink href={item.kind === 'container' ? '#/grows?container=' + item.id : cultureLink(item.id)}
                label={item.code + ' · ' + item.name} photo={alertPhotos[item.material]} caption />
              <p>{item.label} · {item.detail}</p>
            </li>)}
          </ul>}
          {data?.attention.length ? <ul className="dashboard-items">
            {data.attention.slice(0, attentionLimit).map(item => <li key={item.culture_id + item.cause}>
              <IconLink href={cultureLink(item.culture_id)} label={item.code + ' · ' + item.name} photo={recordPhoto(item)} caption />
              <p>{item.kind === 'confirmation' ? '100% observed. Confirm readiness.' : 'Observation due ' + item.due_on}</p>
              <div className="reminder-actions">
                {item.kind === 'observation' && <IconLink href={cultureLink(item.culture_id) + '&tab=observations'}
                  label="Log observation" photo="observation" />}
                {reminderButtons(item.kind).map(action => {
                  const { label, photo } = reminderActions[action];
                  return <PhotoButton key={action} label={label} photo={photo} disabled={pending}
                    className={action === 'mark_ready' ? 'photo-button' : 'secondary photo-button'}
                    onClick={() => void act(item, action)} />;
                })}
              </div>
            </li>)}
          </ul> : !data?.stage_alerts.length && !reviews.length && !failedJarTests.length && <p className="panel-copy">{data ? 'No reminders are due.' : 'Waiting for workspace data…'}</p>}
          {!!data && data.attention.length > attentionLimit && <div className="panel-link">
            <PhotoButton className="secondary photo-button" label="Show more reminders" photo="attention"
              onClick={() => setAttentionLimit(value => value + 6)} />
          </div>}
        </div>
      </Panel>
    <div className="dashboard-grid dashboard-overview-grid">
      <Panel title="Recent Activity">
        {data?.activity.length ? <ol className="dashboard-items">{data.activity.map(item => <li key={item.event_id + item.action + item.sequence}>
          <IconLink href={activityLink(item)} label={(item.code ? item.code + ' · ' : '') + item.name} photo={recordPhoto(item)} caption />
          <p>{item.action === 'lifecycle' ? 'Status changed to ' + (item.kind === 'container'
            ? containerLabels[item.value as ContainerState] : lifecycleLabels[item.value as Lifecycle]) : actionLabels[item.action]}
            {' · '}<time dateTime={item.occurred_at}>{new Date(item.occurred_at).toLocaleString()}</time></p>
        </li>)}</ol> : <p className="panel-copy">{data ? 'No activity to show.' : 'Waiting for workspace data…'}</p>}
      </Panel>
      <Panel title="Inventory Summary" aside={<IconLink href="#/inventory" label="View inventory" photo="inventory" />}>
        {data && <dl className="dashboard-inventory">
          <div><dt>Consumables</dt><dd>{data.inventory.consumables}</dd></div>
          <div><dt>Out of stock</dt><dd>{data.inventory.empty}</dd></div>
          <div><dt>Equipment</dt><dd>{data.inventory.equipment}</dd></div>
          <div><dt>Allocated</dt><dd>{data.inventory.allocated}</dd></div>
        </dl>}
      </Panel>
    </div>
  </div>;
}
