import { newRequestId } from '../browser';
import { useEffect, useState } from 'react';
import { message, request } from './client';
import { amountPayload, InventoryAmounts, type AmountDraft } from './InventoryAmounts';
import type { InventoryCatalog, InventoryPreview, RegistrationInventory as Effects } from './inventoryTypes';
import { IconLink } from '../IconLink';

export function RegistrationInventory({ onChange }: { onChange: (effects: Effects | null) => void }) {
  const [open, setOpen] = useState(false);
  const [catalog, setCatalog] = useState<InventoryCatalog | null>(null);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [items, setItems] = useState<AmountDraft[]>([]);
  const [equipment, setEquipment] = useState<string[]>([]);
  const [listId, setListId] = useState('');

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setError('');
    request<InventoryCatalog>('inventory', 'GET', undefined, controller.signal).then(value => {
      if (!controller.signal.aborted) setCatalog(value);
    }).catch(error => {
      if (!controller.signal.aborted) setError(message(error));
    });
    return () => controller.abort();
  }, [open, attempt]);

  function change(nextItems: AmountDraft[], nextEquipment: string[], nextList: string) {
    const list = catalog?.lists.find(item => item.id === nextList);
    setItems(nextItems);
    setEquipment(nextEquipment);
    setListId(nextList);
    onChange(nextItems.length || nextEquipment.length ? {
      items: amountPayload(nextItems), equipment_ids: nextEquipment,
      ...(list && nextItems.length ? { material_list: { id: list.id, revision: list.revision } } : {}),
    } : null);
  }

  if (!open) return <button type="button" className="secondary" onClick={() => setOpen(true)}>Add inventory effects</button>;
  return <section className="inventory-effects" aria-label="Optional inventory effects">
    <h3>Inventory effects</h3>
    <p className="muted">Enter the total amount for the whole registration. Equipment is allocated until explicitly released.</p>
    {error ? <div className="notice error" role="alert"><p>{error}</p>
      <button type="button" onClick={() => setAttempt(value => value + 1)}>Retry inventory</button></div>
      : !catalog ? <p role="status">Loading inventory…</p>
      : <>
        {!!catalog.lists.length && <div className="field"><label htmlFor="registration-list">Use a saved materials list</label>
          <select id="registration-list" value={listId} onChange={event => {
            const next = event.target.value;
            if (!next) { change(items, equipment, ''); return; }
            if (items.length && !window.confirm('Replace the current amounts with this materials list?')) return;
            const selected = catalog.lists.find(item => item.id === next);
            change(selected?.items.map(item => ({ ...item, key: newRequestId() })) ?? [], equipment, next);
          }}>
            <option value="">Choose a list (optional)</option>
            {catalog.lists.map(list => <option value={list.id} key={list.id}>{list.name} · revision {list.revision}</option>)}
          </select>
        </div>}
        <InventoryAmounts prefix="registration-inventory" stock={catalog.stock} items={items}
          onChange={next => change(next, equipment, next.length ? listId : '')} />
        {!catalog.stock.length && <p>Add consumables in <IconLink href="#/inventory" label="Inventory" photo="inventory" caption /> to deduct them here.</p>}
        {catalog.equipment.some(item => !item.allocation_id) && <fieldset><legend>Allocate available equipment</legend>
          {catalog.equipment.filter(item => !item.allocation_id).map(item => <label className="check-field" key={item.id}>
            <input type="checkbox" checked={equipment.includes(item.id)}
              disabled={equipment.length >= 20 && !equipment.includes(item.id)}
              onChange={event => change(items,
                event.target.checked ? [...equipment, item.id] : equipment.filter(id => id !== item.id), listId)} />
            <span>{item.name}</span>
          </label>)}
        </fieldset>}
      </>}
    <button type="button" className="secondary" onClick={() => { change([], [], ''); setOpen(false); }}>Clear inventory effects</button>
  </section>;
}

export function InventoryReview({ preview }: { preview: InventoryPreview }) {
  if (preview.already_recorded) return <p>This registration has already been saved. Continue to retrieve the saved records.</p>;
  return <>
    {!!preview.stock.length && <ul>{preview.stock.map(item => <li key={item.id}>
      Deduct {item.quantity} {item.unit} of {item.name}. Balance {item.balance} → {item.remaining} {item.unit}.
    </li>)}</ul>}
    {!!preview.equipment.length && <p>Allocate {preview.equipment.join(', ')}.</p>}
  </>;
}
