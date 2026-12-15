import { useState } from 'react';
import {
  compatibleUnits, convert, formatAmount, preferredUnit, units,
  type RecipeMeasurements, type Unit, type UnitSystem,
} from './recipeMeasurements';

const unitSystems: { value: UnitSystem; label: string }[] = [
  { value: 'entered', label: 'As entered' }, { value: 'us', label: 'US' }, { value: 'metric', label: 'Metric' },
];

export function RecipeBatch({ measurements }: { measurements: RecipeMeasurements }) {
  const base = measurements.yield;
  const [target, setTarget] = useState({ ...base, factor: 1 });
  const [system, setSystem] = useState<UnitSystem>('entered');
  const [overrides, setOverrides] = useState<Partial<Record<number, Unit>>>({});
  const valid = target.factor >= 1e-100 && target.factor <= 1e100;
  const isScaled = valid && target.factor !== 1;
  const yieldOptions = compatibleUnits(base.unit);

  function changeTargetUnit(unit: Unit) {
    const converted = convert(Number(base.amount) * target.factor, base.unit, unit);
    const amount = target.amount !== '' && Number.isFinite(converted) ? String(Number(converted.toPrecision(15))) : '';
    setTarget({ ...target, unit, amount });
  }

  return <>
    <section className="recipe-calculator" aria-label="Batch calculator">
      <div className="recipe-base-yield">
        <span>Base yield</span>
        <strong>{formatAmount(Number(base.amount))} {units[base.unit].symbol}</strong>
      </div>
      <div className="recipe-target">
        <label className="field">Make this much
          <input type="number" step="any" min="0" value={target.amount} aria-invalid={!valid}
            onChange={event => {
              const amount = event.target.value;
              setTarget({ ...target, amount, factor: convert(Number(amount), target.unit, base.unit) / Number(base.amount) });
            }} />
        </label>
        {yieldOptions.length > 1
          ? <div className="field"><label htmlFor="recipe-target-unit">Yield unit</label>
            <select id="recipe-target-unit" value={target.unit}
              onChange={event => changeTargetUnit(event.target.value as Unit)}>
              {yieldOptions.map(unit => <option key={unit} value={unit}>{units[unit].label}</option>)}
            </select>
          </div>
          : <span className="recipe-fixed-unit">{units[base.unit].symbol}</span>}
        <button type="button" className="secondary" disabled={target.amount === base.amount && target.unit === base.unit}
          onClick={() => setTarget({ ...base, factor: 1 })}>Reset yield</button>
      </div>
      <p className="recipe-calculator-status" role="status">
        {valid ? (isScaled ? formatAmount(target.factor) + '× base yield' : 'Base recipe amounts') : 'Enter a valid positive batch yield.'}
      </p>
    </section>
    <div className="recipe-section-heading">
      <h4>Ingredients</h4>
      <fieldset className="recipe-unit-system">
        <legend>Display units</legend>
        {unitSystems.map(({ value, label }) => <label key={value}>
          <input type="radio" name="recipe-unit-system" value={value} checked={system === value}
            onChange={() => { setSystem(value); setOverrides({}); }} />
          {label}
        </label>)}
      </fieldset>
    </div>
    <div className="table-scroll" role="region" aria-label="Ingredient amounts" tabIndex={0}>
      <table className="recipe-ingredient-table">
        <thead><tr><th scope="col">Ingredient</th><th scope="col">Amount</th><th scope="col">Unit</th></tr></thead>
        <tbody>{measurements.ingredients.map((ingredient, index) => {
          const unit = overrides[index] ?? preferredUnit(ingredient, system);
          const options = compatibleUnits(ingredient.unit);
          const amount = (value: string) => formatAmount(convert(Number(value) * target.factor, ingredient.unit, unit));
          return <tr key={index}>
            <th scope="row">{ingredient.name}</th>
            <td className="recipe-amount">{valid
              ? amount(ingredient.amount) + (ingredient.maximum === null ? '' : '–' + amount(ingredient.maximum))
              : '—'}</td>
            <td>{options.length > 1
              ? <select aria-label={'Unit for ' + ingredient.name} value={unit}
                onChange={event => setOverrides({ ...overrides, [index]: event.target.value as Unit })}>
                {options.map(option => <option key={option} value={option}>{units[option].symbol}</option>)}
              </select>
              : units[unit].symbol}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>
  </>;
}
