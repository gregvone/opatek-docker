import { useState } from 'react';

type Photo = { id: string; imported_at: string; caption?: string };

export function PhotoComparison({ photos }: { photos: Photo[] }) {
  const [firstId, setFirst] = useState('');
  const [secondId, setSecond] = useState('');
  if (photos.length < 2) return null;
  const selected = [firstId, secondId].map(id => photos.find(item => item.id === id));
  const first = selected[0]?.id ?? '';
  const second = selected[1]?.id ?? '';
  const optionLabel = (photo: Photo) => photo.caption || new Date(photo.imported_at).toLocaleString();
  return <details className="culture-action"><summary>Compare photos</summary>
    <div className="form-grid">
      <label className="field">First photo<select value={first} onChange={event => setFirst(event.target.value)}>
        <option value="">Select a photo</option>{photos.map(photo => <option key={photo.id} value={photo.id} disabled={photo.id === second}>{optionLabel(photo)}</option>)}
      </select></label>
      <label className="field">Second photo<select value={second} onChange={event => setSecond(event.target.value)}>
        <option value="">Select a photo</option>{photos.map(photo => <option key={photo.id} value={photo.id} disabled={photo.id === first}>{optionLabel(photo)}</option>)}
      </select></label>
    </div>
    {selected.every(Boolean) && <div className="culture-photo-grid">{selected.map(photo => photo && <figure key={photo.id}>
      <a href={`/api/v1/culture-photos/${photo.id}`} target="_blank" rel="noreferrer">
        <img width="250" src={`/api/v1/culture-photos/${photo.id}?thumbnail=true`} alt={optionLabel(photo)} />
      </a><figcaption>{optionLabel(photo)}</figcaption>
    </figure>)}</div>}
  </details>;
}
