import { newRequestId } from '../browser';
import type { Stock, StockAmount } from './inventoryTypes';

export type AmountDraft = StockAmount & { key: string };
export const newAmount = () => ({ key: newRequestId(), stock_id: '', quantity: '' });
export const amountPayload = (items: AmountDraft[]) => items.map(({ stock_id, quantity }) => ({ stock_id, quantity }));

export function InventoryAmounts({ prefix, stock, items, onChange }: {
  prefix: string;
  stock: Stock[];
  items: AmountDraft[];
  onChange: (items: AmountDraft[]) => void;
}) {
  function patch(key: string, next: Partial<StockAmount>) {
    onChange(items.map(item => item.key === key ? { ...item, ...next } : item));
  }

  return <div className="inventory-amounts">
    {items.map((item, index) => {
      const id = prefix + '-' + index;
      const selected = stock.find(entry => entry.id === item.stock_id);
      const unit = selected?.unit;
      return <div className="inventory-amount" key={item.key}>
        <div className="field"><label htmlFor={id + '-stock'}>Consumable {index + 1}</label>
          <select id={id + '-stock'} value={item.stock_id} required onChange={event => patch(item.key, { stock_id: event.target.value })}>
            <option value="">Choose a consumable</option>
            {stock.filter(entry => entry.id === item.stock_id || !items.some(other => other.stock_id === entry.id))
              .map(entry => <option value={entry.id} key={entry.id}>{entry.name} · {entry.unit}</option>)}
          </select>
        </div>
        <label className="field">Amount {index + 1}{unit ? ' (' + unit + ')' : ''}
          <input type="number" required min={unit === 'each' ? 1 : 0.001} step={unit === 'each' ? 1 : 0.001}
            value={item.quantity} onChange={event => patch(item.key, { quantity: event.target.value })} />
        </label>
        <button type="button" className="secondary" onClick={() => onChange(items.filter(other => other.key !== item.key))}>
          Remove amount {index + 1}
        </button>
      </div>;
    })}
    {stock.length > items.length && items.length < 30 && <button type="button" className="secondary"
      onClick={() => onChange([...items, newAmount()])}>Add consumable amount</button>}
  </div>;
}
