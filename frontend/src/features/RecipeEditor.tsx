import { useRef, useState, type FormEvent } from 'react';
import { allUnits, units, type RecipeMeasurements, type Unit } from './recipeMeasurements';

type EditorProps = {
  title: string;
  legacy?: { name: string; mix: string };
  copy?: { name: string; mix: string; measurements: RecipeMeasurements | null };
  allowTextOnly?: boolean;
  saving: boolean;
  error: string;
  onCancel: () => void;
  onSave: (measurements: RecipeMeasurements | null, name: string, mix: string) => void;
};

const amountProps = { type: 'number', min: '0.000001', max: '1000000000', step: 'any' } as const;

function UnitOptions() {
  return <>{allUnits.map(unit => <option key={unit} value={unit}>{units[unit].label}</option>)}</>;
}

export function RecipeEditor({ title, legacy, copy, allowTextOnly = false, saving, error, onCancel, onSave }: EditorProps) {
  const [rows, setRows] = useState(copy?.measurements?.ingredients.map((_, index) => index + 1) ?? [1]);
  const [validation, setValidation] = useState('');
  const nextRow = useRef(Math.max(2, (copy?.measurements?.ingredients.length ?? 0) + 1));

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const value = (name: string) => String(fields.get(name) ?? '').trim();
    const name = value('name') || legacy?.name || '';
    const mix = legacy?.mix ?? value('mix');
    const entered = rows.map(row => ({
      name: value('ingredient-' + row), amount: value('amount-' + row),
      maximum: value('maximum-' + row) || null, unit: value('unit-' + row) as Unit,
    }));
    const populated = entered.filter(row => row.name || row.amount || row.maximum || row.unit);
    if (allowTextOnly && !value('yield') && !value('yield-unit') && !populated.length) {
      onSave(null, name, mix);
      return;
    }
    const ingredients = populated.length ? populated : entered;
    if (!value('yield') || !value('yield-unit') || ingredients.some(row => !row.name || !row.amount || !row.unit)) {
      setValidation('Enter a base yield and complete each ingredient, or leave all measurements blank to keep the original text only.');
      return;
    }
    const invalidRange = ingredients.findIndex(row => row.maximum !== null && Number(row.maximum) < Number(row.amount));
    if (invalidRange >= 0) {
      setValidation('Ingredient ' + (invalidRange + 1) + ' has an upper amount below its starting amount.');
      return;
    }
    setValidation('');
    onSave({
      yield: { amount: value('yield'), unit: value('yield-unit') as Unit },
      ingredients: ingredients.map(({ name, amount, maximum, unit }) => ({ name, amount, maximum, unit })),
    }, name, mix);
  }

  return <form className="recipe-editor" onSubmit={submit}>
    <h3>{title}</h3>
    {legacy && <details className="recipe-original" open>
      <summary>Original recipe text</summary>
      <p className="recipe-mix">{legacy.mix}</p>
    </details>}
    {(validation || error) && <p className="notice error" role="alert">{validation || error}</p>}
    <fieldset className="recipe-editor-fields" disabled={saving}>
      <legend className="recipe-visually-hidden">Recipe details</legend>
      {!legacy && <label className="field">Recipe name<input name="name" maxLength={160} required autoFocus defaultValue={copy?.name} /></label>}
      <div className="recipe-yield-fields">
        <label className="field">Base yield<input name="yield" {...amountProps} required={!allowTextOnly} autoFocus={!!legacy}
          defaultValue={copy?.measurements?.yield.amount} /></label>
        <div className="field"><label htmlFor="recipe-base-unit">Base yield unit</label>
          <select id="recipe-base-unit" name="yield-unit" required={!allowTextOnly} defaultValue={copy?.measurements?.yield.unit ?? ''}>
          <option value="" disabled>Select unit</option><UnitOptions />
          </select>
        </div>
      </div>
      <div className="recipe-editor-ingredients">
        {rows.map((row, index) => <fieldset key={row} className="recipe-editor-ingredient">
          <legend>Ingredient {index + 1}</legend>
          <label className="field">Name<input name={'ingredient-' + row} maxLength={160} required={!allowTextOnly}
            defaultValue={copy?.measurements?.ingredients[index]?.name} /></label>
          <label className="field">Amount<input name={'amount-' + row} {...amountProps} required={!allowTextOnly}
            defaultValue={copy?.measurements?.ingredients[index]?.amount} /></label>
          <label className="field">Upper amount <span className="recipe-optional">(optional)</span>
            <input name={'maximum-' + row} {...amountProps} defaultValue={copy?.measurements?.ingredients[index]?.maximum ?? ''} /></label>
          <div className="field"><label htmlFor={'recipe-ingredient-unit-' + row}>Unit</label>
            <select id={'recipe-ingredient-unit-' + row} name={'unit-' + row} required={!allowTextOnly}
              defaultValue={copy?.measurements?.ingredients[index]?.unit ?? ''}>
              <option value="" disabled>Select unit</option><UnitOptions />
            </select>
          </div>
          {rows.length > 1 && <button type="button" className="secondary" aria-label={'Remove ingredient ' + (index + 1)}
            onClick={() => { setRows(rows.filter(value => value !== row)); setValidation(''); }}>Remove</button>}
        </fieldset>)}
      </div>
      <button type="button" className="secondary" disabled={rows.length >= 100}
        onClick={() => { const row = nextRow.current++; setRows([...rows, row]); }}>Add ingredient</button>
      {!legacy && <label className="field">Notes <span className="recipe-optional">(optional)</span>
        <textarea name="mix" rows={3} maxLength={10000} defaultValue={copy?.mix} /></label>}
      <div className="form-actions">
        <button type="submit">{saving ? 'Saving…' : legacy ? 'Save measurements' : 'Save recipe'}</button>
        <button type="button" className="secondary" onClick={onCancel}>Cancel</button>
      </div>
    </fieldset>
  </form>;
}
