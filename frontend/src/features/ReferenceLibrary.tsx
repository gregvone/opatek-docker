import { useEffect, useRef, useState, type FormEvent } from 'react';
import { message, request, type ReferenceLibrary, type ReferenceProfile } from './client';
import { LinkedLabPictures, ReferencePicture } from './ReferenceMedia';
import { ReferenceEntryForm } from './ReferenceEntryForm';
import { IconLink } from '../IconLink';

function EntryDetails({ profile }: { profile: ReferenceProfile }) {
  return <dl className="culture-details">
    <dt>Characteristics</dt><dd className="preserve-text">{profile.characteristics || 'Not recorded.'}</dd>
    <dt>Origins and Habitat</dt><dd className="preserve-text">{profile.origins_and_habitat || 'Not recorded.'}</dd>
    <dt>Potency</dt><dd className="preserve-text">{profile.potency || 'Not recorded.'}</dd>
  </dl>;
}

export function ReferenceLibraryView() {
  const [library, setLibrary] = useState<ReferenceLibrary | null>(null);
  const [error, setError] = useState(''); const [loading, setLoading] = useState(true); const [attempt, setAttempt] = useState(0);
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<ReferenceProfile>();
  const formOpen = creating || !!editing;
  const [species, setSpecies] = useState('');
  const [query, setQuery] = useState(''); const [favorites, setFavorites] = useState(false);
  const [selected, setSelected] = useState<ReferenceProfile | null>(null);
  const [note, setNote] = useState(''); const [favorite, setFavorite] = useState(false);
  const [saving, setSaving] = useState(false); const [saveError, setSaveError] = useState(''); const [notice, setNotice] = useState('');
  const detailTitle = useRef<HTMLHeadingElement>(null);
  const [linkedId, setLinkedId] = useState(() => new URLSearchParams(window.location.hash.split('?')[1]).get('profile'));
  useEffect(() => {
    const controller = new AbortController(); let active = true;
    setLoading(true); setError('');
    request<ReferenceLibrary>('reference', 'GET', undefined, controller.signal).then(value => {
      if (!active) return;
      setLibrary(value);
      const linked = linkedId && value.items.find(item => item.id === linkedId);
      if (linked) {
        setSelected(linked);
        setNote(linked.note);
        setFavorite(linked.favorite);
      }
    }).catch(error => { if (active) setError(message(error)); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; controller.abort(); };
  }, [attempt, linkedId]);
  useEffect(() => { if (selected) detailTitle.current?.focus(); }, [selected?.id]);
  const dirty = selected && (note !== selected.note || favorite !== selected.favorite);
  function open(profile: ReferenceProfile) {
    if (dirty && !window.confirm('Open this profile and discard your unsaved reference note?')) return;
    setSelected(profile); setNote(profile.note); setFavorite(profile.favorite); setSaveError(''); setNotice('');
  }
  async function reload() {
    if (!selected || !window.confirm('Replace the unsaved reference note with its saved version?')) return;
    try { const value = await request<ReferenceLibrary>('reference'); const profile = value.items.find(item => item.id === selected.id); setLibrary(value); if (profile) { setSelected(profile); setNote(profile.note); setFavorite(profile.favorite); setSaveError(''); } }
    catch (error) { setSaveError(message(error)); }
  }
  async function save(event: FormEvent) {
    event.preventDefault(); if (!selected || saving) return;
    setSaving(true); setSaveError(''); setNotice('');
    try {
      const saved = await request<{ note: string; favorite: boolean; revision: number }>('reference/' + selected.id + '/bookmark', 'PUT', { favorite, note, revision: selected.bookmark_revision });
      const profile = { ...selected, note: saved.note, favorite: saved.favorite, bookmark_revision: saved.revision };
      setSelected(profile); setLibrary(previous => previous ? { ...previous, items: previous.items.map(item => item.id === profile.id ? profile : item) } : previous); setNotice('Reference favorite and note saved. No laboratory records were created.');
    } catch (error) { setSaveError(message(error)); }
    finally { setSaving(false); }
  }
  function entrySaved(id: string) {
    setCreating(false);
    setEditing(undefined);
    setSpecies('');
    setQuery('');
    setFavorites(false);
    setLinkedId(id);
    setNotice('Encyclopedia entry saved.');
    setAttempt(value => value + 1);
  }
  const speciesLabels = [...new Set(library?.items.filter(item => item.available && item.species_label).map(item => item.species_label))].sort();
  const filtered = (library?.items ?? []).filter(item => (!species || item.species_label === species) && (!favorites || item.favorite) && [item.name, item.species_label, ...item.aliases].join(' ').toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  return <>
    <div className="reference-note"><span className="badge">Educational reference</span><p>Create your own encyclopedia entries and link them from My Collection or culture registration.</p></div>
    {library?.packages.some(item => item.synthetic_fixture) && <p className="notice" role="status">Synthetic test fixture — these profiles are not factual reference content.</p>}
    {linkedId && !loading && library && !library.items.some(item => item.id === linkedId && item.available)
      && <p className="notice" role="status">The linked entry is unavailable in the current encyclopedia.</p>}
    <section className="panel"><div className="panel-heading"><h2>Reference Library</h2>
      <button disabled={formOpen || !!dirty || saving} aria-expanded={creating}
        onClick={() => setCreating(true)}>Add encyclopedia entry</button>
    </div>
      {creating && <ReferenceEntryForm onCancel={() => setCreating(false)} onSaved={entrySaved} />}
      <div className="feature-toolbar"><label className="field search-field">Search reference<input type="search" maxLength={200} value={query} onChange={event => setQuery(event.target.value)} placeholder="Profile name or alias"/></label>
        {speciesLabels.length > 1 && <div className="field"><label htmlFor="reference-species">Species</label>
          <select id="reference-species" value={species} onChange={event => setSpecies(event.target.value)}>
            <option value="">All species</option>
            {speciesLabels.map(label => <option key={label}>{label}</option>)}
          </select></div>}
        <label className="check-field"><input type="checkbox" checked={favorites} onChange={event => setFavorites(event.target.checked)}/><span>Favorites only</span></label></div>
      {loading ? <p className="feature-message" role="status">Loading the offline library…</p> : error ? <div className="notice error" role="alert"><p>{error}</p><button onClick={() => setAttempt(x => x + 1)}>Retry reference</button></div> : <>{library?.error && <p className="notice error" role="alert">{library.error}</p>}{!filtered.length ? <div className="empty"><h3>{query || favorites || species ? 'No matching references' : 'Your reference library is waiting'}</h3><p>{query || favorites || species ? 'Try a different search or show all profiles.' : 'Add your first encyclopedia entry.'}</p>{(query || favorites || species) && <button className="secondary" onClick={() => { setQuery(''); setFavorites(false); setSpecies(''); }}>Clear reference filters</button>}</div> : <div className="reference-grid">{filtered.map(profile => <article key={profile.id} className="reference-card"><span className="eyebrow">{profile.available ? 'Reference profile' : 'Saved bookmark · Profile unavailable'}</span><h3>{profile.name}</h3>
      {profile.photos[0] && <ReferencePicture photo={profile.photos[0]} profileId={profile.id} packageId={profile.package_id} />}
      {profile.species_label && <p>{profile.species_label}</p>}{profile.aliases.length > 0 && <p>Aliases: {profile.aliases.join(', ')}</p>}{profile.ambiguous_aliases.length > 0 && <p className="alias-note">Shared alias: {profile.ambiguous_aliases.join(', ')}. More than one profile uses this name.</p>}{profile.favorite && <span className="badge">Favorite</span>}<button className="secondary" disabled={saving || formOpen} onClick={() => open(profile)} aria-label={'Read ' + profile.name}>Read profile</button></article>)}</div>}</>}
    </section>
    {selected && <section className="panel"><div className="panel-heading"><h2 ref={detailTitle} tabIndex={-1}>{selected.name}</h2>{selected.available && <button disabled={formOpen || !!dirty || saving} onClick={() => {
      setEditing(selected); setNotice('');
    }} aria-expanded={!!editing}>Edit encyclopedia entry</button>}</div>
      {editing && <ReferenceEntryForm key={editing.id} entry={editing}
        onCancel={() => setEditing(undefined)} onSaved={entrySaved} />}
      <div className="profile-content">{selected.authored && <EntryDetails profile={selected} />}{(!selected.authored || selected.package_id) && <><p className="eyebrow">{selected.species_label || 'Saved reference bookmark'}</p>{!selected.authored && <p className="preserve-text">{selected.description}</p>}<h3>Claims & evidence</h3>{selected.claims.length ? selected.claims.map((claim,index) => <article className="claim" key={index}><span className="badge neutral">{claim.evidence}</span><p className="preserve-text">{claim.text}</p><p className="muted">Sources: {claim.source_ids.map(id => selected.sources.find(source => source.id === id)?.title ?? 'Unknown source').join('; ') || 'No sources supplied'}</p></article>) : <p>No claims supplied.</p>}<h3>Sources</h3>{selected.sources.length ? <ul className="source-list">{selected.sources.map(source => <li key={source.id}>{source.url ? <IconLink href={source.url} target="_blank" rel="noopener noreferrer" label={source.title} photo="reference-book" caption /> : <strong>{source.title}</strong>}<p>Author: {source.author || 'Unknown'} · Publication date: {source.published_on || 'Unknown'}</p>{!source.url && <p>No source link supplied.</p>}</li>)}</ul> : <p>No sources supplied. This is not a verified identification.</p>}</>}{selected.photos.length > 0 ? <div className="culture-photo-grid">{selected.photos.map(photo =>
        <ReferencePicture key={photo.id} photo={photo} profileId={selected.id} packageId={selected.package_id} />)}</div>
        : <p className="muted">No encyclopedia photo supplied.</p>}
      {selected.available && <LinkedLabPictures key={selected.id} profileId={selected.id} />}
      <p className="muted">A variety name alone does not establish identity or genetics.</p>
      <form onSubmit={event => void save(event)} aria-busy={saving}><fieldset disabled={saving || formOpen}><legend>Your reference bookmark</legend><label className="check-field"><input type="checkbox" checked={favorite} onChange={event => setFavorite(event.target.checked)}/><span>Favorite this reference</span></label><div className="field"><label htmlFor="reference-note">Personal reference note</label><textarea id="reference-note" maxLength={10000} rows={4} value={note} onChange={event => setNote(event.target.value)}/></div><div className="form-actions"><button type="submit">{saving ? 'Saving…' : 'Save reference note'}</button></div></fieldset></form>{saveError && <div className="notice error" role="alert"><p>{saveError}</p><button disabled={saving} onClick={() => void reload()}>Reload saved reference</button></div>}{notice && <p className="notice" role="status">{notice}</p>}</div></section>}
  </>;
}
