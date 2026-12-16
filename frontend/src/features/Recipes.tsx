import { useEffect, useState } from 'react';
import { newRequestId } from '../browser';
import { message, request } from './client';
import { RecipeBatch } from './RecipeBatch';
import { RecipeEditor } from './RecipeEditor';
import type { RecipeMeasurements } from './recipeMeasurements';
import './recipes.css';

export const recipeCategories = {
  liquid: 'Liquid Culture Mix',
  substrate: 'Substrate Mix',
  agar: 'Agar Mix',
  spawn: 'Spawn Seed',
} as const;

export type RecipeCategory = keyof typeof recipeCategories;
export type Recipe = { id: string; category: RecipeCategory; name: string; mix: string };
type SavedRecipe = Recipe & { measurements: RecipeMeasurements | null };
type Editor = { kind: 'new'; id: string } | { kind: 'legacy'; recipe: SavedRecipe }
  | { kind: 'duplicate'; id: string; recipe: SavedRecipe } | { kind: 'edit'; recipe: SavedRecipe };
type Measurements = {
  container_count: number; fresh_count: number; dry_count: number;
  fresh_g: string | null; dry_g: string | null;
  fresh_average_g: string | null; dry_average_g: string | null;
};
type Result = Measurements & { id: string; name: string; completed: Measurements };
type ResultDetailItem = {
  container_id: string; code: string; name: string; strain_name: string; lifecycle: string;
  fresh_g: string | null; dry_g: string | null; container_included: boolean; container_reason: string | null;
  fresh_included: boolean; fresh_reason: string | null; dry_included: boolean; dry_reason: string | null;
};
type ResultDetail = { recipe_name: string; items: ResultDetailItem[] };

export function recipeLink(category: RecipeCategory, id: string) {
  return '#/recipes?category=' + category + '&recipe=' + encodeURIComponent(id);
}

export function Recipes({ initialCategory, selected }: { initialCategory: string | null; selected: string | null }) {
  const [category, setCategory] = useState<RecipeCategory>(
    initialCategory === 'substrate' || initialCategory === 'agar' || initialCategory === 'spawn' ? initialCategory : 'liquid');
  const [selectedId, setSelectedId] = useState(selected);
  const [showResults, setShowResults] = useState(false);
  const [items, setItems] = useState<SavedRecipe[] | null>(null);
  const [editor, setEditor] = useState<Editor | null>(null);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [saveError, setSaveError] = useState('');
  const [notice, setNotice] = useState('');
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    request<{ items: SavedRecipe[] }>('recipes', 'GET', undefined, controller.signal)
      .then(result => { if (!controller.signal.aborted) setItems(result.items); })
      .catch(error => { if (!controller.signal.aborted) setLoadError(message(error)); });
    return () => controller.abort();
  }, [attempt]);

  async function save(measurements: RecipeMeasurements | null, name: string, mix: string) {
    if (!editor || saving) return;
    setSaving(true);
    setSaveError('');
    try {
      const saved = editor.kind === 'legacy'
        ? await request<SavedRecipe>('recipes/' + editor.recipe.id + '/measurements', 'PUT', measurements)
        : editor.kind === 'edit'
          ? await request<SavedRecipe>('recipes/' + editor.recipe.id, 'PUT', { name, mix, measurements })
          : await request<SavedRecipe>('recipes', 'POST', { name, mix, measurements,
            category: editor.kind === 'duplicate' ? editor.recipe.category : category, request_id: editor.id });
      setItems(previous => [...(previous ?? []).filter(item => item.id !== saved.id), saved]
        .sort((first, second) => first.name.localeCompare(second.name)));
      setSelectedId(saved.id);
      setEditor(null);
      setNotice(editor.kind === 'legacy' ? 'Measurements saved.' : editor.kind === 'edit' ? 'Recipe updated.' : 'Recipe saved.');
    } catch (error) {
      setSaveError(message(error));
    } finally {
      setSaving(false);
    }
  }

  const visible = items?.filter(item => item.category === category) ?? [];
  const current = visible.find(item => item.id === selectedId) ?? visible[0];
  const legacy = editor?.kind === 'legacy' ? editor.recipe : undefined;
  const duplicate = editor?.kind === 'duplicate' ? editor.recipe : undefined;
  const edited = editor?.kind === 'edit' ? editor.recipe : undefined;
  const editorKey = editor ? editor.kind === 'legacy' || editor.kind === 'edit'
    ? editor.kind + '-' + editor.recipe.id : editor.kind + '-' + editor.id : undefined;

  function openEditor(next: Editor) {
    setSaveError('');
    setNotice('');
    setEditor(next);
  }

  return <section className="panel recipes-workspace">
    <div className="panel-heading">
      <h2>Mix recipes</h2>
      {!showResults && <button disabled={!items || !!editor}
        onClick={() => openEditor({ kind: 'new', id: newRequestId() })}>Add recipe</button>}
    </div>
    <div className="tabs recipes-navigation" role="group" aria-label="Recipes views">
      {(Object.keys(recipeCategories) as RecipeCategory[]).map(value => {
        const active = !showResults && category === value;
        return <button key={value} aria-pressed={active} className={active ? 'selected' : ''}
          disabled={!!editor} onClick={() => {
            setNotice('');
            if (value !== category) setSelectedId(null);
            setCategory(value);
            setShowResults(false);
          }}>{recipeCategories[value]}</button>;
      })}
      <button aria-pressed={showResults} className={showResults ? 'selected recipe-results-tab' : 'recipe-results-tab'}
        disabled={!!editor} onClick={() => setShowResults(true)}>Results</button>
    </div>
    {showResults ? <SubstrateResults /> : <div className="recipes-content">
      {loadError && <div className="notice error" role="alert"><span>{loadError}</span>
        <button className="secondary" onClick={() => { setLoadError(''); setAttempt(value => value + 1); }}>Retry</button>
      </div>}
      {!items && !loadError && <p role="status">Loading recipes…</p>}
      {notice && <p role="status" className="recipe-save-notice">{notice}</p>}
      {items && <div className="recipes-layout">
        <aside className="recipe-library" aria-label={recipeCategories[category] + ' recipes'}>
          <ul>
            {visible.map(item => <li key={item.id}>
              <button aria-current={item.id === current?.id ? 'true' : undefined} disabled={!!editor}
                onClick={() => { setSelectedId(item.id); setNotice(''); }}>
                {item.name}
              </button>
            </li>)}
          </ul>
          {!visible.length && <p>No recipes in this category yet.</p>}
        </aside>
        <div className="recipe-detail">
          {editor ? <RecipeEditor key={editorKey}
            title={legacy ? 'Add measurements to ' + legacy.name : edited ? 'Edit ' + recipeCategories[edited.category] + ' recipe' : duplicate ? 'Duplicate ' + recipeCategories[duplicate.category] + ' as a variation' : 'Add ' + recipeCategories[category] + ' recipe'}
            legacy={legacy} copy={edited ?? (duplicate ? { ...duplicate, name: duplicate.name + ' variation' } : undefined)}
            allowTextOnly={!!(edited && !edited.measurements) || !!duplicate && !duplicate.measurements} saving={saving} error={saveError}
            onCancel={() => setEditor(null)} onSave={(...args) => void save(...args)} />
            : current ? <>
              <div className="recipe-detail-heading">
                <h3>{current.name}</h3>
                <div className="form-actions">
                  <button className="secondary" disabled={!!editor}
                    onClick={() => openEditor({ kind: 'duplicate', recipe: current, id: newRequestId() })}>Duplicate as variation</button>
                  <button className="secondary" disabled={!!editor}
                    onClick={() => openEditor({ kind: 'edit', recipe: current })}>Edit</button>
                  {!current.measurements && <button className="secondary"
                    onClick={() => openEditor({ kind: 'legacy', recipe: current })}>Add measurements</button>}
                </div>
              </div>
              {current.measurements
                ? <RecipeBatch key={current.id} measurements={current.measurements} />
                : <p className="recipe-legacy-hint">Add a base yield and ingredient amounts to scale this recipe.</p>}
              {current.mix && <details className="recipe-original" open={!current.measurements}>
                <summary>{current.measurements ? 'Recipe notes' : 'Original recipe text'}</summary>
                <p className="recipe-mix">{current.mix}</p>
              </details>}
            </> : <p className="recipe-empty">Add a recipe to save its ingredients and scale a batch.</p>}
        </div>
      </div>}
    </div>}
  </section>;
}

function SubstrateResults() {
  const [results, setResults] = useState<Result[] | null>(null);
  const [completedOnly, setCompletedOnly] = useState(false);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [detail, setDetail] = useState<{ id: string; name: string; kind: 'containers' | 'fresh' | 'dry' } | null>(null);
  const [detailData, setDetailData] = useState<ResultDetail | null>(null);
  const [detailError, setDetailError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    request<{ items: Result[] }>('recipes/substrate-results', 'GET', undefined, controller.signal)
      .then(data => { if (!controller.signal.aborted) setResults(data.items); })
      .catch(failure => { if (!controller.signal.aborted) setError(message(failure)); });
    return () => controller.abort();
  }, [attempt]);

  useEffect(() => {
    if (!detail) { setDetailData(null); setDetailError(''); return; }
    const controller = new AbortController();
    setDetailData(null);
    setDetailError('');
    request<ResultDetail>(`recipes/${detail.id}/substrate-results?completed=${completedOnly}`, 'GET', undefined, controller.signal)
      .then(value => { if (!controller.signal.aborted) setDetailData(value); })
      .catch(failure => { if (!controller.signal.aborted) setDetailError(message(failure)); });
    return () => controller.abort();
  }, [detail, completedOnly]);

  return <section className="recipes-content recipe-results">
    <h3>Fruiting results by substrate mix</h3>
    {error && <div className="notice error" role="alert"><span>{error}</span>
      <button className="secondary" onClick={() => { setError(''); setAttempt(value => value + 1); }}>Retry</button>
    </div>}
    {!results && !error && <p role="status">Loading substrate results…</p>}
    {results?.length === 0 && <p>No substrate mixes to compare yet.</p>}
    {!!results?.length && <>
      <div className="form-actions recipe-result-views" role="group" aria-label="Recipe result views">
        <button className={completedOnly ? 'secondary' : ''} aria-pressed={!completedOnly} onClick={() => setCompletedOnly(false)}>Results to date</button>
        <button className={completedOnly ? '' : 'secondary'} aria-pressed={completedOnly} onClick={() => setCompletedOnly(true)}>Completed grows</button>
      </div>
      <p>{completedOnly
        ? 'Fresh and dry results each require that weight on every recorded harvest for a completed container.'
        : 'Fresh and dry results include weights recorded so far across all linked containers.'}
        {' '}The count in parentheses shows how many containers contributed.</p>
      <div className="table-scroll" role="region" aria-label="Substrate recipe comparison" tabIndex={0}>
        <table><thead><tr>{['Recipe', 'Containers', 'Fresh total', 'Fresh average', 'Dry total', 'Dry average'].map(label =>
          <th key={label} scope="col">{label}</th>)}</tr></thead>
          <tbody>{results.map(item => {
            const summary = completedOnly ? item.completed : item;
            return <tr key={item.id}>
              <th scope="row">{item.name}</th>
              <td><button className="recipe-result-count" onClick={() => setDetail({ id: item.id, name: item.name, kind: 'containers' })}>{summary.container_count}</button></td>
              <td>{totalGrams(summary.fresh_g)}</td>
              <td><button className="recipe-result-count" onClick={() => setDetail({ id: item.id, name: item.name, kind: 'fresh' })}>{measuredAverage(summary.fresh_average_g, summary.fresh_count)}</button></td>
              <td>{totalGrams(summary.dry_g)}</td>
              <td><button className="recipe-result-count" onClick={() => setDetail({ id: item.id, name: item.name, kind: 'dry' })}>{measuredAverage(summary.dry_average_g, summary.dry_count)}</button></td>
            </tr>;
          })}</tbody>
        </table>
      </div>
      {detail && <section className="recipe-result-detail" aria-label={'Grow records for ' + detail.name}>
        <div className="recipe-detail-heading"><h4>{detail.name} · {detail.kind === 'containers' ? 'containers' : detail.kind + ' contributions'}</h4>
          <button className="secondary" onClick={() => setDetail(null)}>Close records</button></div>
        {detailError && <p className="notice error" role="alert">{detailError}</p>}
        {!detailData && !detailError && <p role="status">Loading grow records…</p>}
        {detailData && <div className="table-scroll" role="region" aria-label="Grow records for this recipe" tabIndex={0}>
          <table><thead><tr>{['Container', 'Strain', 'Stage', 'Fresh total', 'Fresh result', 'Dry total', 'Dry result'].map(label => <th key={label} scope="col">{label}</th>)}</tr></thead>
            <tbody>{detailData.items.map(row => <tr key={row.container_id}>
              <th scope="row"><a href={'#/grows?container=' + encodeURIComponent(row.container_id)}>{row.code} · {row.name}</a></th>
              <td>{row.strain_name}</td><td>{row.lifecycle}</td>
              <td>{totalGrams(row.fresh_g)}</td><td>{row.fresh_included ? 'Included' : row.fresh_reason}</td>
              <td>{totalGrams(row.dry_g)}</td><td>{row.dry_included ? 'Included' : row.dry_reason}</td>
            </tr>)}</tbody>
          </table>
          <p className="muted">Included rows match the selected result view. The remaining rows show why a container did not contribute.</p>
        </div>}
      </section>}
    </>}
  </section>;
}

function totalGrams(total: string | null) {
  return total === null ? 'No measurement' : total + ' g';
}

function measuredAverage(average: string | null, count: number) {
  return average === null ? 'No measurement' : average + ' g (' + count + ')';
}
