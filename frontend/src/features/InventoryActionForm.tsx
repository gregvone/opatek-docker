import { newRequestId } from '../browser';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { message, request } from './client';
import { amountPayload, InventoryAmounts, newAmount, type AmountDraft } from './InventoryAmounts';
import type { Equipment, InventoryActivity, InventoryCatalog, MaterialList, Stock } from './inventoryTypes';

export type InventoryAction =
  | { kind: 'stock' }
  | { kind: 'equipment' }
  | { kind: 'adjustment'; item: Stock }
  | { kind: 'allocate' | 'release'; item: Equipment }
  | { kind: 'list'; list?: MaterialList }
  | { kind: 'correction'; activity: InventoryActivity };

export function InventoryActionForm({ action, catalog, onSaved, onCancel }: {
  action: InventoryAction;
  catalog: InventoryCatalog;
  onSaved: () => void;
  onCancel: () => void;
}) {
  const [requestId] = useState(() => newRequestId());
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [items, setItems] = useState<AmountDraft[]>(() => action.kind === 'list'
    ? action.list?.items.map(item => ({ ...item, key: newRequestId() })) ?? [newAmount()]
    : []);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { heading.current?.focus(); }, []);
  const title = action.kind === 'stock' ? 'Add consumable'
    : action.kind === 'equipment' ? 'Add equipment'
    : action.kind === 'adjustment' ? 'Adjust stock · ' + action.item.name
    : action.kind === 'list' ? (action.list ? 'Edit materials list' : 'Add materials list')
    : action.kind === 'correction' ? 'Reverse stock activity'
    : (action.kind === 'allocate' ? 'Allocate equipment · ' : 'Release equipment · ') + action.item.name;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const fields = Object.fromEntries(new FormData(event.currentTarget));
    const body = { ...fields, request_id: requestId };
    let path: string;
    let method = 'POST';
    let payload: Record<string, unknown> = body;
    switch (action.kind) {
      case 'stock':
      case 'equipment':
        path = 'inventory/' + action.kind;
        break;
      case 'adjustment':
        path = 'inventory/adjustments';
        payload = { ...body, stock_id: action.item.id, confirmed: true };
        if (!window.confirm('Confirm this stock adjustment?')) return;
        break;
      case 'allocate':
      case 'release':
        path = 'inventory/equipment/' + action.item.id + '/' + action.kind;
        payload = { ...body, confirmed: true, ...(action.kind === 'release' ? { allocation_id: action.item.allocation_id } : {}) };
        if (!window.confirm(action.kind === 'allocate' ? 'Allocate this equipment?' : 'Release this equipment?')) return;
        break;
      case 'correction':
        path = 'inventory/activities/' + action.activity.id + '/correct';
        payload = { ...body, confirmed: true };
        if (!window.confirm('Post a reversing stock entry and retain the original history?')) return;
        break;
      case 'list':
        path = 'inventory/material-lists' + (action.list ? '/' + action.list.id : '');
        method = action.list ? 'PUT' : 'POST';
        payload = { ...body, revision: action.list?.revision ?? 0, items: amountPayload(items) };
        break;
    }
    setPending(true);
    setError('');
    try {
      await request(path, method, payload);
      onSaved();
    } catch (error) {
      setError(message(error));
    } finally {
      setPending(false);
    }
  }

  const needsReason = action.kind === 'adjustment' || action.kind === 'allocate'
    || action.kind === 'release' || action.kind === 'correction';
  const canSave = action.kind !== 'list' || !!items.length;
  return <section className="panel" aria-labelledby="inventory-action-title">
    <div className="panel-heading"><h2 id="inventory-action-title" ref={heading} tabIndex={-1}>{title}</h2></div>
    <form className="entry-form" onSubmit={event => void submit(event)} aria-busy={pending}>
      <fieldset disabled={pending}>
        <legend className="sr-only">{title}</legend>
        {action.kind === 'stock' && <>
          <label className="field">Consumable name<input name="name" required maxLength={160} /></label>
          <div className="field"><label htmlFor="stock-unit">Unit</label>
            <select id="stock-unit" name="unit">
              <option value="each">Each</option><option value="g">Grams (g)</option><option value="mL">Milliliters (mL)</option>
            </select>
          </div>
          <p className="muted">A new consumable starts at zero. Record its quantity with a stock adjustment.</p>
        </>}
        {action.kind === 'equipment' && <>
          <label className="field">Equipment name<input name="name" required maxLength={160} /></label>
          <div className="field"><label htmlFor="equipment-notes">Equipment notes (optional)</label>
            <textarea id="equipment-notes" name="notes" maxLength={1000} rows={3} />
          </div>
        </>}
        {action.kind === 'adjustment' && <>
          <p>Current balance: {action.item.balance} {action.item.unit}</p>
          <div className="field"><label htmlFor="stock-direction">Movement</label>
            <select id="stock-direction" name="direction">
              <option value="add">Add stock</option><option value="remove">Remove stock</option>
            </select>
          </div>
          <label className="field">Quantity ({action.item.unit})
            <input name="quantity" type="number" required
              min={action.item.unit === 'each' ? 1 : 0.001} step={action.item.unit === 'each' ? 1 : 0.001} />
          </label>
        </>}
        {action.kind === 'correction' && <>
          <ul>{action.activity.movements.map((item, index) => <li key={index}>
            {item.delta.startsWith('-') ? 'Add ' + item.delta.slice(1) : 'Deduct ' + item.delta} {item.unit} of {item.name}
          </li>)}</ul>
          <p className="muted">The original activity, culture records, and equipment allocation history are retained. Review the dependencies before confirming.</p>
        </>}
        {needsReason && <label className="field">Reason<input name="reason" required maxLength={500} /></label>}
        {action.kind === 'list' && <>
          <label className="field">List name<input name="name" required maxLength={160} defaultValue={action.list?.name} /></label>
          <p className="muted">Saved amounts are a starting point for one registration. Saving this list has no stock effect.</p>
          <InventoryAmounts prefix="material-list" stock={catalog.stock} items={items} onChange={setItems} />
        </>}
        <div className="form-actions">
          <button type="submit" disabled={!canSave}>{pending ? 'Saving…' : action.kind === 'correction' ? 'Post correction' : 'Save'}</button>
          <button type="button" className="secondary" onClick={onCancel}>Cancel</button>
        </div>
      </fieldset>
      {error && <p className="notice error" role="alert">{error}</p>}
    </form>
  </section>;
}
