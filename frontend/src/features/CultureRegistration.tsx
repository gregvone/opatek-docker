import { newRequestId } from '../browser';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { message, request, type Strain } from './client';

import { cultureRoute, cultureTypes, syringeLabels, type Culture, type CulturePreset, type CultureType, type LiquidForm } from './cultureTypes';
import { blankSource, creationSourceInstructions, eligibleCreationSource, sourceOption, SourceFields, type SourceLink } from './LineageSources';
import { recipeCategories, type Recipe } from './Recipes';
import { InventoryReview, RegistrationInventory } from './RegistrationInventory';
import type { InventoryPreview, RegistrationInventory as InventoryEffects } from './inventoryTypes';
import { IconLink } from '../IconLink';
import { recordPhoto } from '../linkPhotos';

const suggestedForms = {
  liquid: ['Jar'],
  agar: ['Plate'],
  slant: ['Slant'],
  spawn: ['Bag', 'Jar', 'Container'],
} satisfies Record<CulturePreset, string[]>;

export type RegistrationMode = 'register' | 'receive' | 'from';

import { printAfterSave } from './RecordLabels';

function localDate() {
  const now = new Date();
  return [now.getFullYear(), String(now.getMonth() + 1).padStart(2, '0'), String(now.getDate()).padStart(2, '0')].join('-');
}

export function CultureRegistration({ strains, type, fixedType, cultures, initialSource, preset, mode, liquidForm, onSaved, onCancel }: {
  strains: Strain[];
  type: CultureType;
  fixedType?: CultureType;
  cultures: Culture[];
  initialSource?: Culture;
  preset?: CulturePreset;
  mode: RegistrationMode;
  liquidForm?: LiquidForm;
  onSaved: (records: Culture[]) => void;
  onCancel: () => void;
}) {
  const [requestId] = useState(() => newRequestId());
  const derived = mode === 'from';
  const heading = type === 'slant' ? 'Create culture slant' : derived ? 'Create ' + cultureTypes[type] : mode === 'receive' ? 'Receive Material' : 'Register physical cultures';
  const action = type === 'slant' ? 'Save culture slant' : derived ? 'Create records' : mode === 'receive' ? 'Save received material' : 'Register cultures';
  const formType = preset ?? (derived && type !== 'spores' ? type : undefined);
  const forms = formType ? suggestedForms[formType] : [];
  const [materialType, setMaterialType] = useState(type);
  const isSlant = materialType === 'slant';
  const [liquidDestination, setLiquidDestination] = useState<LiquidForm>(
    mode === 'receive' && liquidForm === 'syringe' ? 'syringe' : 'jar');
  const [recipes, setRecipes] = useState<Recipe[] | null>(null);
  const [recipeError, setRecipeError] = useState('');
  const [recipeAttempt, setRecipeAttempt] = useState(0);
  const mixCategory = materialType === 'agar' || (materialType === 'liquid' && liquidDestination === 'jar')
    || (materialType === 'spawn' && mode !== 'receive') ? materialType : null;
  useEffect(() => {
    if (!mixCategory) return;
    const controller = new AbortController();
    request<{ items: Recipe[] }>('recipes', 'GET', undefined, controller.signal).then(result => {
      if (!controller.signal.aborted) setRecipes(result.items);
    }).catch(error => { if (!controller.signal.aborted) setRecipeError(message(error)); });
    return () => controller.abort();
  }, [mixCategory, recipeAttempt]);
  const [quantity, setQuantity] = useState('1');
  const [source, setSource] = useState(initialSource ? 'strain:' + initialSource.strain_id : '');
  const [sourceLinks, setSourceLinks] = useState<(SourceLink & { key: string })[]>(() =>
    initialSource && !derived ? [{ ...blankSource, key: newRequestId(), source_id: initialSource.id }] : []);
  const [name, setName] = useState('');
  const [parentId, setParentId] = useState(initialSource?.id ?? '');
  const availableParents = derived ? cultures.filter(culture => eligibleCreationSource(culture, materialType, liquidDestination)
    && strains.some(strain => strain.id === culture.strain_id)) : [];
  const parent = availableParents.find(culture => culture.id === parentId);
  const chosenStrain = strains.find(strain => derived ? strain.id === parent?.strain_id : source === 'strain:' + strain.id);
  const eligible = cultures.filter(culture => culture.strain_id === chosenStrain?.id && eligibleCreationSource(culture, materialType, liquidDestination));
  const selectedParents = parent ? [parent] : eligible.filter(item => sourceLinks.some(link => link.source_id === item.id));
  const liquidParent = selectedParents.find(item => item.culture_type === 'liquid');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [inventory, setInventory] = useState<InventoryEffects | null>(null);
  const [review, setReview] = useState<{
    payload: Record<string, unknown>; preview: InventoryPreview; count: number; links: string[];
  } | null>(null);
  const reviewHeading = useRef<HTMLHeadingElement>(null);
  const [printLabels, setPrintLabels] = useState(false);
  useEffect(() => { if (review) reviewHeading.current?.focus(); }, [review]);

  async function save(payload: Record<string, unknown>) {
    if (pending) return;
    setPending(true);
    setError('');
    try {
      const result = await request<{ items: Culture[] }>('cultures', 'POST', payload);
      if (printLabels) await printAfterSave(result.items.map(item => item.id), String(payload.request_id));
      onSaved(result.items);
    } catch (error) {
      setError(message(error));
    } finally {
      setPending(false);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const fields = Object.fromEntries(new FormData(event.currentTarget));
    for (const key of ['recipe_id', 'starting_ml', 'capacity_ml', 'draw_per_item_ml']) {
      if (fields[key] === '') delete fields[key];
    }
    const count = isSlant ? 1 : Number(quantity);
    if (derived && !parent) {
      setError('Choose a source material.');
      return;
    }
    const sources = parent ? [{ ...blankSource, source_id: parent.id }] : sourceLinks;
    if (sources.some(link => !eligible.some(culture => culture.id === link.source_id))) {
      setError(creationSourceInstructions[materialType]);
      return;
    }
    const links = sources.map(link => {
      const culture = eligible.find(culture => culture.id === link.source_id);
      return culture?.code + ' \u00b7 ' + link.certainty;
    });
    const payload = {
      ...fields, quantity: count, request_id: requestId,
      ...(parent ? { origin: 'Created from ' + parent.code, name: String(fields.name).trim() || parent.strain_name } : {}),
      sources: sources.map(({ source_id, certainty, evidence }) => ({ source_id, certainty, evidence })),
      strain_id: chosenStrain?.id,
      ...(inventory ? { inventory } : {}),
    };
    if (inventory) {
      setPending(true);
      setError('');
      try {
        const preview = await request<InventoryPreview>('inventory/registration-preview', 'POST', {
          request_id: requestId, inventory,
        });
        setReview({ payload, preview, count, links });
      } catch (error) {
        setError(message(error));
      } finally {
        setPending(false);
      }
      return;
    }
    if (count > 1 || links.length) {
      const summary = 'Register ' + count + (count === 1 ? ' physical culture' : ' separate physical cultures')
        + (links.length ? ' with these sources?\n' + links.join('\n') : ' with these details?');
      if (!window.confirm(summary)) return;
    }
    await save(payload);
  }

  return <section className="panel" aria-labelledby="register-cultures">
    <div className="panel-heading"><h2 id="register-cultures" tabIndex={-1}>{heading}</h2></div>
    <form className="entry-form" onSubmit={event => void submit(event)} aria-busy={pending}>
      <fieldset disabled={pending || !!review}>
        <legend className="sr-only">Culture registration details</legend>
        {derived && (initialSource ? <p>Source material <IconLink
          href={cultureRoute(initialSource.culture_type) + '?record=' + encodeURIComponent(initialSource.id)} label={sourceOption(initialSource)} photo={recordPhoto(initialSource)} caption /></p> : <div className="field">
          <label htmlFor="creation-source">Source material</label>
          <select id="creation-source" required value={parentId} onChange={event => setParentId(event.target.value)}>
            <option value="" disabled>Choose source material</option>
            {availableParents.map(item => <option key={item.id} value={item.id}>{sourceOption(item)}</option>)}
          </select>
        </div>)}
        {derived && !availableParents.length && <p>{creationSourceInstructions[materialType]}{' '}
          {!isSlant && <IconLink href={cultureRoute(type) + '?create=receive'} label="Receive Material" photo="receive" />}</p>}
        <div className="form-grid">
          <label className="field">{derived ? 'Name (optional)' : 'Name'}<input name="name" maxLength={160} value={name}
            onChange={event => setName(event.target.value)} required={!derived} placeholder={parent?.strain_name} /></label>
          {!derived && <div className="field"><label htmlFor="culture-strain">Strain</label><select id="culture-strain"
            required value={source} onChange={event => {
              const value = event.target.value;
              if (sourceLinks.length && !window.confirm('Change the strain and clear the selected sources?')) return;
              setSource(value);
              setSourceLinks([]);
            }}>
            <option value="" disabled>Choose a strain from My Collection</option>
            {!!strains.length && <optgroup label="My Collection">
              {strains.map(strain => <option key={strain.id} value={'strain:' + strain.id}>{strain.name} · {strain.code}</option>)}
            </optgroup>}
          </select></div>}
          <div className="field"><label htmlFor="culture-type">Type</label><select id="culture-type" name="culture_type" value={materialType}
            onChange={event => setMaterialType(event.target.value as CultureType)}>
            {Object.entries(cultureTypes).filter(([value]) => value !== 'spores' && (value !== 'slant' || fixedType === 'slant') && (!fixedType || fixedType === value)).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select></div>
          {isSlant ? <input type="hidden" name="form" value="Slant" /> : materialType === 'liquid' ? <div className="field">
            <label htmlFor="liquid-form">Form</label>
            {mode === 'receive' ? <select id="liquid-form" name="form" value={liquidDestination} onChange={event => {
              setLiquidDestination(event.target.value as LiquidForm);
              setParentId('');
            }}>
              {(!liquidForm || liquidForm === 'jar') && <option value="jar">Jar</option>}
              {(!liquidForm || liquidForm === 'syringe') && <option value="syringe">Syringe</option>}
            </select> : <input id="liquid-form" name="form" value="Jar" readOnly />}
          </div> : <label className="field">Form<input name="form" maxLength={80}
            defaultValue={formType === 'agar' ? 'Plate' : fixedType === 'spores' ? 'Print' : ''}
            list={forms.length ? 'culture-form-suggestions' : undefined}
            placeholder={forms.length ? forms.join(' or ') : 'Plate, jar, bag, or print'} required />
          </label>}
          {!!forms.length && materialType !== 'liquid' && <datalist id="culture-form-suggestions">
            {forms.map(form => <option key={form} value={form} />)}
          </datalist>}
          {mode === 'receive' && materialType === 'liquid' && liquidDestination === 'syringe' &&
            <div className="field">
              <label htmlFor="syringe-contents">Syringe contents</label>
              <select id="syringe-contents" name="syringe_content" defaultValue="culture">
                {Object.entries(syringeLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </div>}
          {mixCategory && <div className="field"><label htmlFor="registration-recipe">{recipeCategories[mixCategory]} recipe
              {mixCategory === 'spawn' && selectedParents.length > 0 ? '' : ' (optional)'}</label>
            <select id="registration-recipe" name="recipe_id" key={mixCategory} defaultValue="" required={mixCategory === 'spawn' && selectedParents.length > 0} disabled={!recipes}>
              <option value="">No recipe selected</option>
              {recipes?.filter(recipe => recipe.category === mixCategory).map(recipe =>
                <option key={recipe.id} value={recipe.id}>{recipe.name}</option>)}
            </select>
          </div>}
          <label className="field">{derived ? 'Created on' : 'Acquired on'}
            <input name="acquired_on" type="date" required defaultValue={derived ? localDate() : undefined} /></label>
          {!derived && <>
            <label className="field">Origin<input name="origin" maxLength={500} placeholder="Where this material came from" required /></label>
            <label className="field">Supplier (optional)<input name="supplier" maxLength={160} /></label>
          </>}
          <label className="field">Location (optional)<input name="location" maxLength={160} /></label>
          {materialType === 'liquid' && liquidDestination === 'jar' &&
            <label className="field">Jar capacity (mL)<input name="capacity_ml" type="number" required min="0.001" max={100000} step="0.001" /></label>}
          {materialType === 'liquid' &&
            <label className="field">Starting liquid per container (mL)<input name="starting_ml" type="number" required min={0} max={100000} step="0.001" /></label>}
          {liquidParent && <div className="field">
            <label htmlFor="culture-draw">Draw per container (mL)</label>
            <input id="culture-draw" name="draw_per_item_ml" type="number" required min="0.001" max={100000} step="0.001"
              aria-describedby="culture-draw-available" />
            <small id="culture-draw-available">{liquidParent.remaining_ml} mL available in {liquidParent.code}</small>
          </div>}
          {!isSlant && <label className="field">Quantity<input name="quantity" type="number" min={1} max={100} step={1}
            value={quantity} onChange={event => setQuantity(event.target.value)} required /></label>}
        </div>
        {mixCategory && recipeError && <div className="notice error" role="alert"><span>{recipeError}</span>
          <button type="button" className="secondary" onClick={() => { setRecipeError(''); setRecipeAttempt(value => value + 1); }}>Retry recipes</button>
        </div>}
        {mixCategory && recipes && !recipes.some(recipe => recipe.category === mixCategory)
          && <p><IconLink href={'#/recipes?category=' + mixCategory} label="Add a mix recipe" photo="recipe-book" /></p>}
        <div className="field"><label htmlFor="culture-registration-notes">Registration notes (optional)</label>
          <textarea id="culture-registration-notes" name="notes" maxLength={10000} rows={3} />
        </div>
        {mode === 'register' && chosenStrain && <div className="culture-source-picker">
          <h3>Source cultures (optional)</h3>
          <p className="muted">{creationSourceInstructions[materialType]}</p>
          {sourceLinks.map((link, index) => <div key={link.key}>
            <SourceFields id={'registration-source-' + index} link={link}
              options={eligible.filter(culture => culture.id === link.source_id || !sourceLinks.some(item => item.source_id === culture.id))}
              onChange={next => setSourceLinks(previous => previous.map(item => item.key === link.key ? { ...next, key: link.key } : item))} />
            <button type="button" className="secondary" onClick={() => setSourceLinks(previous => previous.filter(item => item.key !== link.key))}>
              Remove source {index + 1}
            </button>
          </div>)}
          {eligible.length > sourceLinks.length && sourceLinks.length < 10 &&
            <button type="button" className="secondary" onClick={() =>
              setSourceLinks(previous => [...previous, { ...blankSource, key: newRequestId() }])}>Add source culture</button>}
          {sourceLinks.length > 1 && <p className="muted">Multiple source links record provenance and make no genetic hybrid claim.</p>}
        </div>}
        {selectedParents.some(item => item.culture_type === 'agar') &&
          <p className="muted">Saving this transfer marks the source agar {selectedParents.filter(item =>
            item.culture_type === 'agar').length === 1 ? 'plate' : 'plates'} as Discarded.</p>}
        {!isSlant && <>
          <RegistrationInventory onChange={setInventory} />
          <p className="muted">Each item gets its own permanent ID. A bulk registration uses these details for every item.</p>
        </>}
        <label className="check-field"><input type="checkbox" checked={printLabels} onChange={event => setPrintLabels(event.target.checked)} />Print labels after saving</label>
        <div className="form-actions"><button type="submit" disabled={derived && !parent}>{pending ? 'Working…' : inventory ? 'Review registration' : action}</button>
          <button type="button" className="secondary" onClick={onCancel}>Cancel</button>
        </div>
      </fieldset>
      {review && <section className="inventory-review" aria-label="Review inventory effects">
        <h3 ref={reviewHeading} tabIndex={-1}>Review inventory effects</h3>
        <p>Register {review.count} {review.count === 1 ? 'culture' : 'cultures'}.</p>
        {!!review.links.length && <p>Sources: {review.links.join(', ')}</p>}
        <InventoryReview preview={review.preview} />
        <div className="form-actions">
          <button type="button" disabled={pending} onClick={() => void save(review.payload)}>Confirm registration</button>
          <button type="button" disabled={pending} className="secondary" onClick={() => { setReview(null); setError(''); }}>Edit details</button>
        </div>
      </section>}
      {error && <p className="notice error" role="alert">{error}</p>}
    </form>
  </section>;
}
