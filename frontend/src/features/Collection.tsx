import { newRequestId } from '../browser';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { IconLink, PhotoArtwork } from '../IconLink';
import { recordPhoto } from '../linkPhotos';
import { PhotoThumbnail } from './CultureDetail';
import { DeletePhoto } from './DeletePhoto';
import { cultureRoute, liquidRoute } from './cultureTypes';
import { message, request, strainPictureUrl, type Strain, type StrainDetail } from './client';

const maxPictureBytes = 5 * 1024 * 1024;
const profileFields = [
  ['characteristics', 'Characteristics'],
  ['origin', 'Origin'],
  ['notes', 'Cultivation notes'],
] as const;

function encodePicture(file: File) {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',', 2)[1]);
    reader.onerror = () => reject(new Error('Select the original picture again. It could not be read.'));
    reader.readAsDataURL(file);
  });
}

function sourceLink(photo: StrainDetail['photos'][number]) {
  if (photo.kind === 'container') return '#/grows?container=' + photo.record_id;
  const route = photo.culture_type === 'liquid'
    ? liquidRoute(photo.form?.toLowerCase() === 'syringe' ? 'syringe' : 'jar')
    : photo.culture_type ? cultureRoute(photo.culture_type) : '#/cultures';
  return route + '?record=' + photo.record_id;
}

export function Collection({ selectedId, onChanged }: { selectedId: string | null; onChanged: () => void }) {
  const [items, setItems] = useState<Strain[]>([]);
  const [selected, setSelected] = useState<StrainDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState('');
  const [detailError, setDetailError] = useState('');
  const [query, setQuery] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [detailAttempt, setDetailAttempt] = useState(0);
  const [form, setForm] = useState<{ saved: StrainDetail | null; requestId: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const nameInput = useRef<HTMLInputElement>(null);
  const profileHeading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setListError('');
    request<{ items: Strain[] }>('collection', 'GET', undefined, controller.signal)
      .then(result => { if (!controller.signal.aborted) setItems(result.items); })
      .catch(error => { if (!controller.signal.aborted) setListError(message(error)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [attempt]);

  useEffect(() => {
    const controller = new AbortController();
    setSelected(null);
    setDetailError('');
    if (selectedId) {
      request<StrainDetail>('collection/' + encodeURIComponent(selectedId), 'GET', undefined, controller.signal)
        .then(result => { if (!controller.signal.aborted) setSelected(result); })
        .catch(error => { if (!controller.signal.aborted) setDetailError(message(error)); });
    }
    return () => controller.abort();
  }, [selectedId, detailAttempt]);

  useEffect(() => { if (form) nameInput.current?.focus(); }, [form]);

  function startForm(saved: StrainDetail | null) {
    if (form && !window.confirm('Replace your current draft?')) return;
    setNotice('');
    setError('');
    setForm({ saved, requestId: newRequestId() });
  }

  function openStrain(item: Strain) {
    if (form && !window.confirm('Discard this draft and open the strain?')) return;
    setForm(null);
    setError('');
    setNotice('');
    window.location.hash = '/collection?strain=' + item.id;
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!form || saving) return;
    const fields = new FormData(event.currentTarget);
    const picture = fields.get('picture');
    if (picture instanceof File && picture.name && (!picture.size || picture.size > maxPictureBytes)) {
      setError('Choose a profile picture up to 5 MiB.');
      return;
    }
    const editing = form.saved;
    setSaving(true);
    setError('');
    try {
      const saved = await request<Strain>(editing ? 'collection/' + editing.id : 'collection', editing ? 'PUT' : 'POST', {
        name: fields.get('name'),
        characteristics: fields.get('characteristics'),
        origin: fields.get('origin'),
        notes: fields.get('notes'),
        ...(picture instanceof File && picture.name ? { picture: await encodePicture(picture) } : {}),
        ...(editing ? { revision: editing.revision } : { request_id: form.requestId }),
      }, undefined, 60000);
      setItems(previous => [...previous.filter(item => item.id !== saved.id), saved].sort((a, b) => a.name.localeCompare(b.name)));
      setForm(null);
      setNotice(saved.code + ' saved.');
      setDetailAttempt(value => value + 1);
      window.location.hash = '/collection?strain=' + saved.id;
      onChanged();
    } catch (error) {
      setError(message(error));
    } finally {
      setSaving(false);
    }
  }

  async function removePicture(detail: StrainDetail) {
    if (saving) return;
    setSaving(true);
    setDetailError('');
    setNotice('');
    try {
      const saved = await request<Strain>('collection/' + detail.id + '/picture?revision=' + detail.revision, 'DELETE');
      setItems(previous => previous.map(item => item.id === saved.id ? saved : item));
      setSelected(previous => previous?.id === saved.id ? { ...previous, ...saved } : previous);
      setDetailAttempt(value => value + 1);
      setNotice('Profile picture deleted.');
      onChanged();
    } catch (error) {
      setDetailError(message(error));
    } finally {
      setSaving(false);
    }
  }

  const matches = items.filter(item => (item.name + ' ' + item.code).toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  const detail = selected?.id === selectedId ? selected : null;
  useEffect(() => {
    if (detail && !form) profileHeading.current?.focus();
  }, [detail, form]);
  return <>
    <section className="panel collection-gallery">
      <div className="feature-toolbar">
        <label className="field search-field"><span className="sr-only">Search collection</span>
          <input type="search" value={query} maxLength={200} onChange={event => setQuery(event.target.value)} placeholder="Search collection" />
        </label>
        <button disabled={saving || loading || !!listError} onClick={() => startForm(null)}>Add strain</button>
      </div>
      {loading ? <p className="feature-message" role="status">Loading your collection…</p>
        : listError ? <div className="notice error" role="alert"><p>{listError}</p>
          <button onClick={() => setAttempt(value => value + 1)}>Retry collection</button></div>
        : !matches.length ? <div className="empty"><h3>{query ? 'No matching strains' : 'No strains saved yet'}</h3></div>
        : <ul className="collection-cards" aria-label="Strain collection">
          {matches.map(item => <li key={item.id}>
            <button type="button" className="collection-card secondary" disabled={saving}
              onClick={() => openStrain(item)} aria-label={'View ' + item.name + ' ' + item.code}>
              {item.has_picture ? <img src={strainPictureUrl(item)} alt="" loading="lazy" />
                : <PhotoArtwork photo="reference-book" className="collection-card-photo" />}
              <span>{item.name}</span>
            </button>
          </li>)}
        </ul>}
    </section>
    {notice && <p className="notice" role="status">{notice}</p>}
    {form ? <section className="panel">
      <div className="panel-heading"><h2>{form.saved ? 'Edit ' + form.saved.name : 'Add a strain'}</h2></div>
      <form key={form.requestId} className="entry-form" onSubmit={event => void save(event)} aria-busy={saving}>
        <fieldset disabled={saving}>
          <legend className="sr-only">Strain profile</legend>
          <div className="field"><label htmlFor="strain-name">Name</label>
            <input id="strain-name" name="name" ref={nameInput} required maxLength={160} defaultValue={form.saved?.name} /></div>
          {profileFields.map(([key, label]) => <div className="field" key={key}>
            <label htmlFor={'strain-' + key}>{label}</label>
            <textarea id={'strain-' + key} name={key} rows={3} maxLength={10000} defaultValue={form.saved?.[key]} />
          </div>)}
          <label className="field">{form.saved?.has_picture ? 'Replace profile picture' : 'Profile picture'}
            <input name="picture" type="file" accept="image/jpeg,image/png,image/webp" aria-describedby="strain-picture-help" />
          </label>
          <p id="strain-picture-help" className="muted">JPEG, PNG, or WebP, up to 5 MiB.</p>
          {error && <div className="notice error" role="alert"><p>{error}</p>
            {form.saved && <button type="button" className="secondary" onClick={() => {
              if (!window.confirm('Discard this draft and reload the profile?')) return;
              setForm(null);
              setError('');
              setDetailAttempt(value => value + 1);
            }}>Reload saved strain</button>}
          </div>}
          <div className="form-actions"><button type="submit">{saving ? 'Saving…' : 'Save strain'}</button>
            <button type="button" className="secondary" onClick={() => {
              if (window.confirm('Discard this unsaved draft?')) { setForm(null); setError(''); }
            }}>Cancel</button>
          </div>
        </fieldset>
      </form>
    </section> : detail ? <section className="panel">
      <div className="panel-heading"><div><span className="record-code">{detail.code}</span><h2 ref={profileHeading} tabIndex={-1}>{detail.name}</h2></div>
        <button className="secondary" disabled={saving} onClick={() => startForm(detail)}>Edit strain</button></div>
      <div className="settings-content">
        {detailError && <p className="notice error" role="alert">{detailError}</p>}
        {!!detail.has_picture && <div className="culture-photo-grid">
          <article className="reference-card"><img className="culture-thumbnail" alt={detail.name + ' profile picture'}
            src={strainPictureUrl(detail)} />
            <DeletePhoto src={strainPictureUrl(detail)} alt={detail.name + ' profile picture'} disabled={saving}
              onDelete={() => void removePicture(detail)} />
          </article>
        </div>}
        <dl className="culture-details">{profileFields.map(([key, label]) => <div key={key}>
          <dt>{label}</dt><dd className="preserve-text">{detail[key] || 'Not recorded'}</dd>
        </div>)}</dl>
        <h3>Photo gallery</h3>
        {detail.photos.length ? <div className="culture-photo-grid">{detail.photos.map(photo =>
          <article className="reference-card" key={photo.id}>
            <PhotoThumbnail id={photo.id} alt={'Photo from ' + photo.name} originalLabel={'Open original photo from ' + photo.code} />
            <div className="form-actions">
              <IconLink href={sourceLink(photo)} label={photo.code + ' · ' + photo.name} photo={recordPhoto(photo)} caption />
            </div>
          </article>)}</div> : <p>No photos on linked records yet.</p>}
      </div>
    </section> : selectedId && (detailError ? <div className="notice error" role="alert"><p>{detailError}</p>
      <button onClick={() => setDetailAttempt(value => value + 1)}>Retry profile</button></div>
      : <p className="feature-message" role="status">Loading strain profile…</p>)}
  </>;
}
