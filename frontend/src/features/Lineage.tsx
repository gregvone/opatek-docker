import { newRequestId } from '../browser';
import { useEffect, useState, type FormEvent } from 'react';
import { request, message } from './client';
import { type Culture } from './cultureTypes';
import { blankSource, eligibleSource, SourceFields, type SourceLink } from './LineageSources';
import { IconLink } from '../IconLink';
import { RecordLink } from './RecordDetailLayout';
import { recordPhoto } from '../linkPhotos';
import { LineageDiagram, LineageTabs, focusLink, recordLabel, recordLink, type LineageEdge, type LineageGraph, type LineageRecord } from './LineageDiagram';

export function LineagePanel({ culture, cultures }: { culture: LineageRecord; cultures: Culture[] }) {
  const [ancestors, setAncestors] = useState(true);
  const [descendants, setDescendants] = useState(true);
  const [graph, setGraph] = useState<LineageGraph | null>(null);
  const [selectedNodeId, setSelectedNodeId] = useState(culture.id);
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [adding, setAdding] = useState(false);
  const [source, setSource] = useState<SourceLink>(blankSource);
  const [requestId, setRequestId] = useState(() => newRequestId());
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [allCultures, setAllCultures] = useState(cultures);
  const [correcting, setCorrecting] = useState<LineageEdge | null>(null);
  const [replacementId, setReplacementId] = useState('');
  const [correctionReason, setCorrectionReason] = useState('');
  const [correctionError, setCorrectionError] = useState('');
  const [correctionRequestId, setCorrectionRequestId] = useState(() => newRequestId());
  const [correctionSaving, setCorrectionSaving] = useState(false);
  const path = 'lineage/' + culture.id;
  useEffect(() => {
    const controller = new AbortController();
    setGraph(null);
    setError('');
    const depth = '?ancestors=' + (ancestors ? 6 : 1) + '&descendants=' + (descendants ? 6 : 1);
    request<LineageGraph>(path + depth, 'GET', undefined, controller.signal).then(result => {
      if (!controller.signal.aborted) setGraph(result);
    }).catch(error => {
      if (!controller.signal.aborted) setError(message(error));
    });
    return () => controller.abort();
  }, [path, ancestors, descendants, attempt]);

  useEffect(() => {
    if (cultures.length) { setAllCultures(cultures); return; }
    const controller = new AbortController();
    request<{ items: Culture[] }>('cultures', 'GET', undefined, controller.signal)
      .then(result => { if (!controller.signal.aborted) setAllCultures(result.items); })
      .catch(() => { if (!controller.signal.aborted) setAllCultures([]); });
    return () => controller.abort();
  }, [path, cultures.length]);

  const linkedSources = new Set(graph?.edges.filter(edge => edge.child_id === culture.id).map(edge => edge.source_id));
  const options = allCultures.filter(item => item.id !== culture.id && item.strain_id === culture.strain_id
    && eligibleSource(item) && !linkedSources.has(item.id)
    && (!item.is_test_plate || culture.culture_type === 'agar')
    && (item.culture_type !== 'slant' || (culture.culture_type === 'liquid' && culture.form?.toLowerCase() === 'jar')));
  const selectedNode = graph?.nodes.find(node => node.id === selectedNodeId);
  const graphFocus = graph?.nodes.find(node => node.id === graph.focus);
  const correctionChild = correcting && graph?.nodes.find(node => node.id === correcting.child_id);
  const correctionOldSource = correcting && graph?.nodes.find(node => node.id === correcting.source_id);
  const correctionOptions = correcting && correctionChild ? allCultures.filter(item => {
    if (item.id === correcting.child_id || item.strain_id !== correctionChild.strain_id) return false;
    const childType = correctionChild.kind === 'container' ? 'container' : correctionChild.culture_type;
    const allowed: Record<string, string[]> = {
      agar: ['agar', 'liquid', 'spores'], liquid: ['liquid', 'agar', 'slant'],
      slant: ['agar'], spawn: ['liquid', 'agar'], container: ['spawn'],
    };
    if (!allowed[childType ?? '']?.includes(item.culture_type)) return false;
    if (childType === 'container' && !['jar', 'bag', 'spawn jar', 'spawn bag'].includes(item.form.toLowerCase())) return false;
    if (childType === 'spawn' && !(item.culture_type === 'liquid'
      ? ['jar', 'syringe'].includes(item.form.toLowerCase())
      : ['plate', 'agar plate'].includes(item.form.toLowerCase()))) return false;
    if (item.syringe_content === 'spores' && childType !== 'agar') return false;
    if (item.culture_type === 'slant' && !(childType === 'liquid' && correctionChild.form?.toLowerCase() === 'jar')) return false;
    return item.id !== correcting.source_id;
  }) : [];

  async function save(event: FormEvent) {
    event.preventDefault();
    const chosen = options.find(item => item.id === source.source_id);
    if (!chosen || saving) return;
    if (!window.confirm('Record ' + chosen.code + ' as a ' + source.certainty + ' source for ' + culture.code + '?')) return;
    setSaving(true);
    setSaveError('');
    setNotice('');
    try {
      await request(path, 'POST', { ...source, request_id: requestId });
      setAdding(false);
      setSource(blankSource);
      setRequestId(newRequestId());
      setNotice('Source relationship recorded.');
      setAttempt(value => value + 1);
    } catch (error) {
      setSaveError(message(error));
    } finally {
      setSaving(false);
    }
  }

  async function saveCorrection(event: FormEvent) {
    event.preventDefault();
    const replacement = correctionOptions.find(item => item.id === replacementId);
    if (!correcting || !replacement || !correctionReason.trim() || correctionSaving) return;
    if (!window.confirm(`Correct ${correctionOldSource?.code ?? 'current source'} → ${replacement.code} for ${correctionChild?.code ?? 'this record'}? Prior operational history will stay unchanged.`)) return;
    setCorrectionSaving(true);
    setCorrectionError('');
    try {
      await request('lineage/' + correcting.child_id + '/corrections', 'POST', {
        request_id: correctionRequestId, original_edge_id: correcting.id,
        replacement_source_id: replacement.id, reason: correctionReason.trim(),
      });
      setCorrecting(null);
      setReplacementId('');
      setCorrectionReason('');
      setCorrectionRequestId(newRequestId());
      setNotice('Source relationship corrected. Operational history was retained.');
      setAttempt(value => value + 1);
    } catch (failure) {
      setCorrectionError(message(failure));
    } finally { setCorrectionSaving(false); }
  }

  return <section className="lineage-content" aria-label={'Lineage for ' + culture.code}>
    {correcting && correctionChild && correctionOldSource && <form className="culture-action" onSubmit={event => void saveCorrection(event)}>
      <fieldset disabled={correctionSaving}><legend>Correct source relationship</legend>
        <p><strong>Affected record:</strong> {correctionChild.code} · {correctionChild.name}</p>
        <p><strong>Current relationship:</strong> {correctionOldSource.code} → {correctionChild.code} ({correcting.certainty})</p>
        <label className="field">Replacement source<select required value={replacementId} onChange={event => setReplacementId(event.target.value)}>
          <option value="">Choose a replacement source</option>
          {correctionOptions.map(item => <option key={item.id} value={item.id}>{item.code} · {item.name} · {item.lifecycle}{item.archived_at ? ' · Archived' : ''}</option>)}
        </select></label>
        <label className="field">Reason<textarea required minLength={1} maxLength={2000} value={correctionReason}
          onChange={event => setCorrectionReason(event.target.value)} rows={3} /></label>
        {replacementId && <p className="muted">Preview: {allCultures.find(item => item.id === replacementId)?.code} → {correctionChild.code}. This becomes the current lineage link. Existing consumption, volume, equipment, and stock entries remain as recorded.</p>}
        <div className="form-actions"><button type="submit" disabled={!replacementId || !correctionReason.trim()}>Save correction</button>
          <button type="button" className="secondary" onClick={() => { setCorrecting(null); setCorrectionError(''); }}>Cancel</button></div>
      </fieldset>
      {correctionError && <p className="notice error" role="alert">{correctionError}</p>}
    </form>}
    <header className="lineage-title">
      <div>
        <h2>Lineage Graph: {culture.code} {'\u00b7'} {graphFocus?.strain_name ?? culture.name}</h2>
        <p className="muted">Recorded sources and derivatives for {culture.name}.</p>
      </div>
      <RecordLink href={recordLink(culture)} label={'Open ' + culture.code} photo={recordPhoto(graphFocus ?? culture)} />
    </header>
    <div className="lineage-controls">
      <button className="secondary" aria-pressed={ancestors} onClick={() => setAncestors(value => !value)}>
        {ancestors ? 'Show direct sources' : 'Expand ancestors'}
      </button>
      <button className="secondary" aria-pressed={descendants} onClick={() => setDescendants(value => !value)}>
        {descendants ? 'Show direct descendants' : 'Expand descendants'}
      </button>
      {culture.kind !== 'container' && culture.syringe_content !== 'spores' && culture.culture_type !== 'slant' && !culture.archived_at && !!graph && !!options.length && !adding && <button onClick={() => setAdding(true)}>Record existing source</button>}
    </div>
    {(ancestors || descendants) && <p className="muted">Expanded directions show up to six recorded steps.</p>}
    {!!graphFocus?.deleted_source_count && <p className="notice">{graphFocus.deleted_source_count === 1
      ? 'Source deleted.' : `${graphFocus.deleted_source_count} sources deleted.`}</p>}
    {notice && <p className="notice" role="status">{notice}</p>}
    {adding && <form className="culture-action" onSubmit={event => void save(event)}>
      <fieldset disabled={saving}><legend>Record an existing source</legend>
        <SourceFields id="existing-source" link={source} options={options} onChange={setSource} />
        <div className="form-actions">
          <button type="submit" disabled={!options.some(item => item.id === source.source_id)}>Save source</button>
          <button type="button" className="secondary" onClick={() => { setAdding(false); setSaveError(''); }}>Cancel</button>
        </div>
      </fieldset>
      {saveError && <p className="notice error" role="alert">{saveError}</p>}
    </form>}
    {error ? <div className="notice error" role="alert"><p>{error}</p>
      <button onClick={() => setAttempt(value => value + 1)}>Retry lineage</button></div>
      : !graph ? <p role="status">Loading lineage…</p>
      : <>
        <LineageDiagram graph={graph} selectedId={selectedNode?.id ?? graph.focus} onFocus={setSelectedNodeId} />
        {selectedNode && selectedNode.id !== graph.focus && <p className="lineage-selection">
          <strong>{recordLabel(selectedNode)}</strong>
          <span className="lineage-selection-links">
            <RecordLink href={focusLink(selectedNode.id)} label="Focus lineage here" photo="lineage" />
            <RecordLink href={recordLink(selectedNode)} label={'Open ' + selectedNode.code} photo={recordPhoto(selectedNode)} />
          </span>
        </p>}
        {graph.limited && <p className="muted">View limit reached. Open a linked record to explore more.</p>}
        <LineageTabs graph={graph} onCorrectSource={edge => {
          setCorrecting(edge); setReplacementId(''); setCorrectionReason(''); setCorrectionError('');
        }} />
      </>}
  </section>;
}

export function LineageWorkspace({ initialCulture }: { initialCulture: string }) {
  type ContainerChoice = Omit<LineageRecord, 'kind'> & { strain_name: string };
  const [records, setRecords] = useState<{ cultures: Culture[]; containers: ContainerChoice[] } | null>(null);
  const [selected, setSelected] = useState(initialCulture);
  const [query, setQuery] = useState('');
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setError('');
    Promise.all([
      request<{ items: Culture[] }>('cultures', 'GET', undefined, controller.signal),
      request<{ items: ContainerChoice[] }>('containers', 'GET', undefined, controller.signal),
    ]).then(([cultures, containers]) => {
      if (!controller.signal.aborted) setRecords({ cultures: cultures.items, containers: containers.items });
    }).catch(error => {
      if (!controller.signal.aborted) setError(message(error));
    });
    return () => controller.abort();
  }, [attempt]);
  const choices = records ? [
    ...records.cultures,
    ...records.containers.map(item => ({ ...item, kind: 'container' as const })),
  ] : [];
  const focus = selected ? choices.find(item => item.id === selected) : choices[0];
  const needle = query.trim().toLocaleLowerCase();
  const matches = choices.filter(item => item.id === focus?.id
    || [item.code, item.name, item.strain_name].join(' ').toLocaleLowerCase().includes(needle));
  return <section className="panel">
    <div className="panel-heading"><h2>Origins &amp; Relationships</h2></div>
    <div className="settings-content lineage-workspace">
      {error ? <div className="notice error" role="alert"><p>{error}</p>
        <button onClick={() => setAttempt(value => value + 1)}>Retry lineage records</button></div>
        : !records ? <p role="status">Loading lineage records…</p>
        : !choices.length ? <p>No lineage records yet. <IconLink href="#/cultures?create=1" label="Register a culture" photo="records" caption /> to start tracking sources.</p>
        : <>
          <div className="form-grid">
            <label className="field">Search lineage records<input type="search" value={query} maxLength={200}
              onChange={event => setQuery(event.target.value)} /></label>
            <div className="field"><label htmlFor="lineage-focus">Focus record</label>
              <select id="lineage-focus" value={focus?.id ?? ''} onChange={event => setSelected(event.target.value)}>
                <option value="" disabled>Choose a record</option>
                {matches.map(item => <option key={item.id} value={item.id}>{recordLabel(item)}</option>)}
              </select>
            </div>
          </div>
          {focus ? <LineagePanel key={focus.id} culture={focus} cultures={records.cultures} />
            : <p>This record is unavailable. Choose a record to see its source and derived records.</p>}
        </>}
    </div>
  </section>;
}
