import { newRequestId } from '../browser';
import { useEffect, useState } from 'react';
import { message, request } from './client';
import { InventoryActionForm, type InventoryAction } from './InventoryActionForm';
import type { InventoryCatalog, InventoryHistory } from './inventoryTypes';
import { IconLink } from '../IconLink';
import { recordPhoto } from '../linkPhotos';

const tabs = ['Consumables', 'Equipment', 'Materials lists', 'Movement history'] as const;
const activityLabels = {
  adjustment: 'Stock adjustment', allocation: 'Equipment allocation', release: 'Equipment release',
  registration: 'Culture registration', correction: 'Stock correction',
} as const;

export function Inventory({ showHistory }: { showHistory: boolean }) {
  const [tab, setTab] = useState<typeof tabs[number]>(showHistory ? 'Movement history' : 'Consumables');
  const [catalog, setCatalog] = useState<InventoryCatalog | null>(null);
  const [history, setHistory] = useState<InventoryHistory | null>(null);
  const [offset, setOffset] = useState(0);
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [action, setAction] = useState<{ key: string; value: InventoryAction } | null>(null);
  const historyTab = tab === 'Movement history';

  useEffect(() => {
    const controller = new AbortController();
    setError('');
    const inventory = request<InventoryCatalog>('inventory', 'GET', undefined, controller.signal);
    const movements = historyTab
      ? request<InventoryHistory>('inventory/history?offset=' + offset, 'GET', undefined, controller.signal)
      : Promise.resolve(null);
    Promise.all([inventory, movements]).then(([catalog, history]) => {
      if (!controller.signal.aborted) { setCatalog(catalog); setHistory(history); }
    }).catch(error => {
      if (!controller.signal.aborted) setError(message(error));
    });
    return () => controller.abort();
  }, [attempt, historyTab, offset]);

  function start(value: InventoryAction) {
    if (action && !window.confirm('Replace this inventory draft?')) return;
    setNotice('');
    setAction({ key: newRequestId(), value });
  }

  function saved() {
    setAction(null);
    setNotice('Inventory change saved.');
    setOffset(0);
    setAttempt(value => value + 1);
  }

  return <>
    <section className="panel">
      <div className="panel-heading"><h2>Lab Inventory</h2>
        {catalog && tab === 'Consumables' && <button disabled={!!action} onClick={() => start({ kind: 'stock' })}>Add consumable</button>}
        {catalog && tab === 'Equipment' && <button disabled={!!action} onClick={() => start({ kind: 'equipment' })}>Add equipment</button>}
        {catalog && tab === 'Materials lists' && <button disabled={!!action || !catalog.stock.length}
          onClick={() => start({ kind: 'list' })}>Add materials list</button>}
      </div>
      <div className="tabs" aria-label="Inventory views">
        {tabs.map(value => <button key={value} className={tab === value ? 'selected' : ''} aria-pressed={tab === value}
          disabled={!!action} onClick={() => { setTab(value); setOffset(0); setNotice(''); }}>{value}</button>)}
      </div>
      {notice && <p className="notice" role="status">{notice}</p>}
      {error ? <div className="notice error" role="alert"><p>{error}</p>
        <button onClick={() => setAttempt(value => value + 1)}>Retry inventory</button></div>
        : !catalog ? <p className="feature-message" role="status">Loading inventory…</p>
        : <>
          {tab === 'Consumables' && (catalog.stock.length ? <div className="table-scroll" role="region" aria-label="Consumable balances" tabIndex={0}>
            <table><caption className="sr-only">Consumable balances</caption>
              <thead><tr><th scope="col">Consumable</th><th scope="col">Balance</th><th scope="col">Stock movement</th></tr></thead>
              <tbody>{catalog.stock.map(item => <tr key={item.id}><td>{item.name}</td>
                <td>{item.balance} {item.unit}</td><td><button className="secondary" disabled={!!action}
                  aria-label={'Adjust stock for ' + item.name} onClick={() => start({ kind: 'adjustment', item })}>Adjust stock</button></td>
              </tr>)}</tbody>
            </table>
          </div> : <div className="empty"><h3>No consumables yet</h3><p>Add an item to start tracking its balance.</p></div>)}
          {tab === 'Equipment' && (catalog.equipment.length ? <div className="table-scroll" role="region" aria-label="Equipment availability" tabIndex={0}>
            <table><caption className="sr-only">Equipment availability</caption>
              <thead><tr><th scope="col">Equipment</th><th scope="col">Availability</th><th scope="col">Action</th></tr></thead>
              <tbody>{catalog.equipment.map(item => <tr key={item.id}><td>{item.name}
                {item.notes && <p className="muted preserve-text">{item.notes}</p>}</td>
                <td>{item.allocation_id ? 'Allocated' : 'Available'}
                  {item.allocation_reason && <p className="muted">{item.allocation_reason}</p>}</td>
                <td><button className="secondary" disabled={!!action}
                  aria-label={(item.allocation_id ? 'Release ' : 'Allocate ') + item.name}
                  onClick={() => start({ kind: item.allocation_id ? 'release' : 'allocate', item })}>
                  {item.allocation_id ? 'Release' : 'Allocate'}
                </button></td></tr>)}</tbody>
            </table>
          </div> : <div className="empty"><h3>No equipment yet</h3><p>Add one record for each reusable unit.</p></div>)}
          {tab === 'Materials lists' && (catalog.lists.length ? <div className="reference-grid">{catalog.lists.map(list =>
            <article className="reference-card" key={list.id}><h3>{list.name}</h3><p>Revision {list.revision}</p>
              <ul>{list.items.map(item => {
                const stock = catalog.stock.find(stock => stock.id === item.stock_id);
                return <li key={item.stock_id}>{item.quantity} {stock?.unit} · {stock?.name}</li>;
              })}</ul>
              <button className="secondary" disabled={!!action} aria-label={'Edit ' + list.name}
                onClick={() => start({ kind: 'list', list })}>Edit list</button>
            </article>)}</div>
            : <div className="empty"><h3>No saved materials lists</h3><p>Build a list from consumables already in Inventory.</p></div>)}
          {historyTab && (!history ? <p className="feature-message" role="status">Loading movement history…</p>
            : !history.items.length ? <div className="empty"><h3>No inventory movements yet</h3></div>
            : <>
              <div className="table-scroll" role="region" aria-label="Inventory movement history" tabIndex={0}>
                <table><caption className="sr-only">Inventory movement history</caption>
                  <thead><tr>{['Activity', 'Effects', 'Reason', 'Recorded', 'Correction'].map(label =>
                    <th key={label} scope="col">{label}</th>)}</tr></thead>
                  <tbody>{history.items.map(item => <tr key={item.id}>
                    <td><span>{activityLabels[item.kind]}</span><p className="muted" title={item.id}>{item.id.slice(0, 8)}</p>
                      {item.list_name && <p className="muted">{item.list_name} · revision {item.list_revision}</p>}
                      {item.cultures.map(culture => <p key={culture.id}><IconLink
                        href={'#/cultures?record=' + culture.id} label={culture.code} photo={recordPhoto(culture)} caption /></p>)}
                    </td>
                    <td>{item.movements.map((movement, index) => <p key={index}>
                      {movement.delta.startsWith('-') ? movement.delta : '+' + movement.delta} {movement.unit} · {movement.name}
                    </p>)}{item.equipment.map((unit, index) => <p key={index}>{unit.action} · {unit.name}</p>)}</td>
                    <td className="preserve-text">{item.reason}</td>
                    <td>{new Date(item.recorded_at).toLocaleString()}</td>
                    <td>{item.corrected_by ? <span title={item.corrected_by}>Corrected · {item.corrected_by.slice(0, 8)}</span>
                      : item.reverses_id ? <span title={item.reverses_id}>Reverses · {item.reverses_id.slice(0, 8)}</span>
                      : !!item.movements.length && <button disabled={!!action} className="secondary"
                        onClick={() => start({ kind: 'correction', activity: item })}>Reverse stock</button>}</td>
                  </tr>)}</tbody>
                </table>
              </div>
              <div className="feature-toolbar">
                {offset > 0 && <button className="secondary" disabled={!!action}
                  onClick={() => { setHistory(null); setOffset(Math.max(0, offset - 50)); }}>Newer movements</button>}
                {history.next_offset !== null && <button className="secondary" disabled={!!action}
                  onClick={() => { setHistory(null); setOffset(history.next_offset!); }}>Older movements</button>}
              </div>
            </>)}
        </>}
    </section>
    {action && catalog && <InventoryActionForm key={action.key} action={action.value} catalog={catalog}
      onSaved={saved} onCancel={() => setAction(null)} />}
  </>;
}
