import { newRequestId } from '../browser';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { message, request } from './client';
import { cultureRoute, type Culture } from './cultureTypes';
import { containerLabels, openContainerStages, type Container, type ContainerState, type OpenContainerStage } from './GrowContainer';
import { creationSourceInstructions, eligibleCreationSource, sourceOption } from './LineageSources';
import { PhotoThumbnail } from './CultureDetail';
import { recipeLink, type Recipe } from './Recipes';
import { IconLink, PhotoArtwork } from '../IconLink';
import { recordPhoto } from '../linkPhotos';
import { StatusImage } from './StatusChoices';
import './fruiting-containers.css';

type ContainerRow = {
  id: string; code: string; name: string; lifecycle: ContainerState; archived_at: string | null;
  strain_name: string; recipe_name: string | null;
};
type ContainerFilter = 'all' | 'open' | 'completed' | OpenContainerStage;
const filters = ['all', 'open', ...openContainerStages, 'completed'] as const;
const filterLabels = { ...containerLabels, all: 'All containers', open: 'Open containers' };
const containerLink = (id: string) => '#/grows?container=' + encodeURIComponent(id);
const containerName = (item: ContainerRow) => item.code + ' · ' + item.name;

export function FruitingContainers({ creating, sourceId, status }: {
  creating: boolean; sourceId: string | null; status?: 'open' | OpenContainerStage;
}) {
  return <section className="panel grow-workspace">
    {creating ? <>
      <div className="panel-heading"><h2>Create fruiting container</h2></div>
      <div className="settings-content"><ContainerForm sourceId={sourceId} /></div>
    </> : <ContainerList initialFilter={status ?? 'all'} />}
  </section>;
}

import { printAfterSave, RecordLabels } from './RecordLabels';

function ContainerList({ initialFilter }: { initialFilter: ContainerFilter }) {
  const [labelIds, setLabelIds] = useState<string[]>([]);
  const [items, setItems] = useState<ContainerRow[] | null>(null);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [filter, setFilter] = useState(initialFilter);
  const [query, setQuery] = useState('');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const previewButton = useRef<HTMLButtonElement | null>(null);
  const inspectorHeading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    request<{ items: ContainerRow[] }>('containers', 'GET', undefined, controller.signal).then(result => {
      if (!controller.signal.aborted) setItems(result.items);
    }).catch(error => { if (!controller.signal.aborted) setError(message(error)); });
    return () => controller.abort();
  }, [attempt]);

  const terms = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
  const matches = items?.filter(item => {
    const text = [item.code, item.name, item.strain_name, item.recipe_name].join(' ').toLocaleLowerCase();
    return terms.every(term => text.includes(term));
  });
  const groups: Record<ContainerFilter, ContainerRow[]> = {
    all: matches ?? [], open: [], registered: [], growing: [], ready: [], pinning: [], fruiting: [], completed: [],
  };
  for (const item of groups.all) {
    if (item.archived_at || item.lifecycle === 'discarded') continue;
    groups[item.lifecycle].push(item);
    if (item.lifecycle !== 'completed') groups.open.push(item);
  }
  const visible = groups[filter];
  const selected = visible.find(item => item.id === selectedId);



  function closeInspector() {
    setSelectedId(null);
    previewButton.current?.focus();
  }

  const title = filter === 'all' ? 'Fruiting containers'
    : filter === 'open' ? 'Open fruiting containers' : 'Fruiting containers · ' + containerLabels[filter];

  return <>
    <div className="panel-heading">
      <h2>{title}</h2>
      <IconLink href="#/grows?create=container" label="Create fruiting container" photo="fruiting" />
    </div>
    <div className="settings-content">
      {error && <div className="notice error" role="alert"><span>{error}</span>
        <button className="secondary" onClick={() => { setError(''); setAttempt(value => value + 1); }}>Retry</button>
      </div>}
      {!items && !error && <p role="status">Loading containers…</p>}
      {items && <>
        <label className="field search-field grow-search">Search fruiting containers
          <input type="search" value={query} onChange={event => setQuery(event.target.value)}
            placeholder="Container ID, name, strain, or substrate" />
        </label>
        <div className="grow-filters" role="group" aria-label="Container stages">
          {filters.map(stage => <button key={stage} type="button" className="status-tile"
            aria-pressed={filter === stage} onClick={() => setFilter(stage)}>
            <StatusImage status={stage} />
            <span>{filterLabels[stage]} <strong>{groups[stage].length}</strong></span>
          </button>)}
        </div>
        <div className="grow-list-layout">
          <div className="grow-list">
            <p className="muted grow-result-count" role="status">{visible.length} {visible.length === 1 ? 'container' : 'containers'}</p>
            {visible.length === 0 && <p>{terms.length ? 'No containers match this search and stage.'
              : filter === 'all' ? 'No fruiting containers yet.' : 'No containers in this view.'}</p>}
            <RecordLabels ids={visible.filter(item => labelIds.includes(item.id)).map(item => item.id)} />
            {visible.length > 0 && <div className="table-scroll" role="region" aria-label="Fruiting containers" tabIndex={0}>
              <table><thead><tr>{['Container', 'Strain', 'Substrate mix', 'Status'].map(label =>
                <th key={label} scope="col">{label}</th>)}</tr></thead>
                <tbody>{visible.map(item => <tr key={item.id} className={item.id === selectedId ? 'grow-selected-row' : undefined}>
                  <th scope="row">
                    <label><input type="checkbox" checked={labelIds.includes(item.id)}
                      onChange={event => setLabelIds(event.target.checked ? [...labelIds, item.id] : labelIds.filter(id => id !== item.id))} />Label</label>
                    <IconLink href={containerLink(item.id)} label={containerName(item)} photo="fruiting" caption />
                    <button type="button" className="secondary grow-preview"
                      aria-label={'Preview ' + containerName(item)} aria-controls="grow-inspector" aria-pressed={item.id === selectedId}
                      onClick={event => {
                        if (item.id === selectedId) closeInspector();
                        else {
                          previewButton.current = event.currentTarget;
                          setSelectedId(item.id);
                          if (window.matchMedia('(max-width: 1120px)').matches) inspectorHeading.current?.focus();
                        }
                      }}>Preview</button>
                  </th>
                  <td>{item.strain_name}</td><td>{item.recipe_name ?? '—'}</td>
                  <td>{containerLabels[item.lifecycle]}{item.archived_at && ' · Archived'}</td>
                </tr>)}</tbody>
              </table>
            </div>}
          </div>
          <aside id="grow-inspector" className="grow-inspector" aria-labelledby="grow-inspector-title">
            <div className="grow-inspector-heading">
              <h3 id="grow-inspector-title" ref={inspectorHeading} tabIndex={-1}>Container inspector</h3>
              {selected && <button type="button" className="secondary" onClick={closeInspector}>Close preview</button>}
            </div>
            {selected ? <ContainerInspector key={selected.id} row={selected} />
              : <p className="muted">Preview a container to see its latest photo, sources, and observation.</p>}
          </aside>
        </div>
      </>}
    </div>
  </>;
}

type InspectorLineage = {
  nodes: Pick<import('./LineageDiagram').LineageNode, 'id' | 'code' | 'name' | 'archived_at' | 'kind' | 'culture_type' | 'form'>[];
  edges: { id: string; source_id: string; child_id: string; certainty: string }[];
};

function ContainerInspector({ row }: { row: ContainerRow }) {
  const [detail, setDetail] = useState<Container | null>(null);
  const [lineage, setLineage] = useState<InspectorLineage | null>(null);
  const [detailError, setDetailError] = useState('');
  const [sourceError, setSourceError] = useState('');
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const id = encodeURIComponent(row.id);
    request<Container>('containers/' + id, 'GET', undefined, controller.signal).then(result => {
      if (!controller.signal.aborted) setDetail(result);
    }).catch(error => { if (!controller.signal.aborted) setDetailError(message(error)); });
    request<InspectorLineage>('lineage/' + id + '?ancestors=1&descendants=0', 'GET', undefined, controller.signal).then(result => {
      if (!controller.signal.aborted) setLineage(result);
    }).catch(error => { if (!controller.signal.aborted) setSourceError(message(error)); });
    return () => controller.abort();
  }, [row.id, attempt]);

  const photo = detail?.photos[0];
  const observation = detail?.observations[0];
  const sources = lineage?.edges.filter(edge => edge.child_id === row.id).flatMap(edge => {
    const source = lineage.nodes.find(node => node.id === edge.source_id);
    return source ? [{ edge, source }] : [];
  });

  return <div className="grow-inspector-content">
    <h4>{containerName(row)}</h4>
    <span className="badge">{containerLabels[(detail ?? row).lifecycle]}{(detail ?? row).archived_at && ' · Archived'}</span>
    <IconLink href={containerLink(row.id)} label="Open full record" photo="fruiting" caption />
    {(detailError || sourceError) && <div className="grow-preview-error" role="alert">
      {detailError && <p>Container details: {detailError}</p>}
      {sourceError && <p>Sources: {sourceError}</p>}
      <button type="button" className="secondary" onClick={() => {
        setDetailError('');
        setSourceError('');
        setAttempt(value => value + 1);
      }}>Retry preview</button>
    </div>}
    <dl className="grow-inspector-facts culture-details">
      <dt>Strain</dt><dd>{row.strain_name}</dd>
      <dt>Substrate mix</dt><dd>{detail?.recipe_id
        ? <IconLink href={recipeLink('substrate', detail.recipe_id)} label={detail.recipe_name ?? 'Open recipe'} photo="recipe-book" caption />
        : row.recipe_name ?? 'No substrate mix recorded'}</dd>
      <dt>Sources</dt><dd>{sources ? sources.length > 0 ? <ul>{sources.map(({ edge, source }) => <li key={edge.id}>
        <IconLink href={'#/cultures?record=' + encodeURIComponent(source.id)} photo={recordPhoto(source)}
          label={source.code + ' · ' + source.name + (source.archived_at ? ' · Archived' : '')} caption />
        <span className="muted"> ({edge.certainty})</span>
      </li>)}</ul> : 'No linked sources' : sourceError ? 'Unavailable' : 'Loading sources…'}</dd>
    </dl>
    {detail && <>
      <section aria-label="Latest photo">
        <h4>Latest photo</h4>
        {photo ? <PhotoThumbnail id={photo.id} alt={'Latest photo of ' + containerName(row)} originalLabel="Open original photo" /> : <>
          <PhotoArtwork photo={recordPhoto(row)} className="record-photo-fallback" />
          <p className="muted">No photos yet.</p>
        </>}
      </section>
      <section aria-label="Last observation">
        <h4>Last observation</h4>
        {observation ? <>
          <p><time dateTime={observation.observed_on}>{observation.observed_on}</time>
            {observation.observed_percent !== null && ' · ' + observation.observed_percent + '% observed'}</p>
          {observation.note && <p className="preserve-text grow-observation-note">{observation.note}</p>}
        </> : <p className="muted">No observations yet.</p>}
      </section>
    </>}
    {!detail && !detailError && <p role="status">Loading container details…</p>}
  </div>;
}


const ratios = ['1:1', '1:1.25', '1:1.5', '1:1.75', '1:2'];

type SavedContainer = { id: string; code: string };

function ContainerForm({ sourceId }: { sourceId: string | null }) {
  const [sourceIds, setSourceIds] = useState(sourceId ? [sourceId] : []);
  const [quantity, setQuantity] = useState('1');
  const [saved, setSaved] = useState<{ records: SavedContainer[]; sources: Culture[]; recipe: Recipe } | null>(null);
  const [options, setOptions] = useState<{ cultures: Culture[]; recipes: Recipe[]; releasedIds: string[] } | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [requestId] = useState(() => newRequestId());
  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      request<{ items: Culture[] }>('cultures', 'GET', undefined, controller.signal),
      request<{ items: Recipe[] }>('recipes', 'GET', undefined, controller.signal),
      request<{ items: string[] }>('containers/released-ids', 'GET', undefined, controller.signal),
    ]).then(([cultures, recipes, ids]) => {
      if (!controller.signal.aborted) setOptions({
        cultures: cultures.items.filter(item => eligibleCreationSource(item, 'container')),
        recipes: recipes.items.filter(recipe => recipe.category === 'substrate'),
        releasedIds: ids.items,
      });
    }).catch(error => { if (!controller.signal.aborted) setError(message(error)); });
    return () => controller.abort();
  }, [attempt]);

  const selectedSources = options?.cultures.filter(item => sourceIds.includes(item.id)) ?? [];
  const availableSources = options?.cultures.filter(item => !sourceIds.includes(item.id)
    && (!selectedSources.length || item.strain_id === selectedSources[0].strain_id)) ?? [];

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving) return;
    const fields = Object.fromEntries(new FormData(event.currentTarget));
    const printLabels = Boolean(fields.print_labels);
    delete fields.print_labels;
    const selectedRecipe = options?.recipes.find(item => item.id === fields.recipe_id);
    if (!selectedSources.length || !selectedRecipe) return;
    setError('');
    setSaving(true);
    try {
      const result = await request<{ items: string[]; records: SavedContainer[] }>('containers', 'POST', {
        ...fields, source_ids: selectedSources.map(item => item.id),
        quantity: Number(fields.quantity), reuse_code: fields.reuse_code || null, request_id: requestId,
      });
      if (printLabels) await printAfterSave(result.items, requestId);
      if (result.items.length === 1) window.location.hash = '/grows?container=' + result.items[0];
      else setSaved({ records: result.records, sources: selectedSources, recipe: selectedRecipe });
    } catch (error) {
      setError(message(error));
      setSaving(false);
    }
  }

  if (saved) return <section className="culture-action" aria-labelledby="created-containers">
    <h3 id="created-containers">Containers created</h3>
    <p role="status">{saved.records.length} fruiting containers created.</p>
    <RecordLabels ids={saved.records.map(record => record.id)} />
    <h4>Spawn sources</h4>
    <ul>{saved.sources.map(item => <li key={item.id}>
      <IconLink href={cultureRoute(item.culture_type) + '?record=' + encodeURIComponent(item.id)}
        label={item.code + ' · ' + item.name} photo={recordPhoto(item)} caption />
    </li>)}</ul>
    <p>Substrate mix <IconLink href={recipeLink('substrate', saved.recipe.id)} label={saved.recipe.name} photo="recipe-book" caption /></p>
    <ul>{saved.records.map(record => <li key={record.id}>
      <IconLink href={'#/grows?container=' + encodeURIComponent(record.id)} label={record.code} photo="fruiting" caption />
    </li>)}</ul>
    <IconLink href="#/grows" label="View all containers" photo="fruiting" />
  </section>;

  return <form className="culture-action" onSubmit={event => void save(event)}>
    {error && <div className="notice error" role="alert"><span>{error}</span>
      {!options && <button type="button" className="secondary" onClick={() => { setError(''); setAttempt(value => value + 1); }}>Retry</button>}
    </div>}
    {!options && !error && <p role="status">Loading sources and recipes…</p>}
    {options?.cultures.length === 0 && <p>{creationSourceInstructions.container}{' '}<IconLink href="#/spawn" label="Open Spawn Bags / Containers" photo="grain" /></p>}
    {options && sourceId && !options.cultures.some(item => item.id === sourceId) &&
      <p className="notice error" role="alert">{creationSourceInstructions.container}</p>}
    {options?.recipes.length === 0 && <p><IconLink href="#/recipes?category=substrate" label="Add a substrate mix recipe" photo="recipe-book" caption /> to use for these containers.</p>}
    <fieldset disabled={saving || !options?.cultures.length || !options.recipes.length}>
      <legend className="sr-only">Fruiting container details</legend>
      <div className="form-grid">
        <label className="field">Number of containers<input name="quantity" type="number" required min={1} max={100}
          value={quantity} onChange={event => setQuantity(event.target.value)} /></label>
        <div className="field">
          <label htmlFor="fruiting-source">Add spawn source</label>
          <select id="fruiting-source" value="" disabled={!availableSources.length}
            onChange={event => {
              const id = event.target.value;
              setSourceIds(current => [...current, id]);
            }}>
            <option value="" disabled>{availableSources.length ? 'Choose a Ready jar or bag' : 'No eligible sources available'}</option>
            {availableSources.map(item => <option key={item.id} value={item.id}>{sourceOption(item)}</option>)}
          </select>
          {selectedSources.length > 0 && <ul className="grow-source-selection" aria-label="Selected spawn sources">
            {selectedSources.map(item => <li key={item.id}>
              <span>{sourceOption(item)}</span>
              <button type="button" className="secondary" aria-label={'Remove ' + item.code}
                onClick={() => setSourceIds(current => current.filter(id => id !== item.id))}>Remove</button>
            </li>)}
          </ul>}
        </div>
        <div className="field"><label htmlFor="fruiting-mix">Substrate mix</label>
        <select id="fruiting-mix" name="recipe_id" required defaultValue="">
          <option value="" disabled>Choose a substrate mix</option>
          {options?.recipes.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select></div>
        <div className="field"><label htmlFor="fruiting-ratio">Source-to-substrate ratio</label>
          <select id="fruiting-ratio" name="ratio" required defaultValue="">
            <option value="" disabled>Choose a ratio</option>
            {ratios.map(ratio => <option key={ratio} value={ratio}>{ratio}</option>)}
          </select>
        </div>
        {Number(quantity) === 1 && !!options?.releasedIds.length &&
          <div className="field"><label htmlFor="fruiting-reuse">Container ID</label>
            <select id="fruiting-reuse" name="reuse_code" defaultValue="">
              <option value="">Assign a new ID</option>
              {options.releasedIds.map(code => <option key={code} value={code}>Reuse {code}</option>)}
            </select>
          </div>}
      </div>
      {selectedSources.length > 0 && <p className="muted">
        Each selected source will be linked to every container created here and marked Consumed when the save succeeds.
      </p>}
      <label className="check-field"><input type="checkbox" name="print_labels" />Print labels after saving</label>
      <button type="submit" disabled={!selectedSources.length}>{saving ? 'Creating…' : 'Create containers'}</button>
    </fieldset>
    <IconLink href="#/grows" label="Cancel" photo="fruiting" />
  </form>;
}
