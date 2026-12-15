import { newRequestId } from '../browser';
import { useState, type FormEvent } from 'react';
import { message, request, type ReferenceProfile } from './client';

const maxImageBytes = 5 * 1024 * 1024;
const maxTotalBytes = 20 * 1024 * 1024;

function encodeImage(file: File) {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',', 2)[1]);
    reader.onerror = () => reject(new Error('An image could not be read. Select its original file again.'));
    reader.readAsDataURL(file);
  });
}

export function ReferenceEntryForm({ entry, onSaved, onCancel }: {
  entry?: ReferenceProfile;
  onSaved: (id: string) => void;
  onCancel: () => void;
}) {
  const [requestId] = useState(() => newRequestId());
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving) return;
    const form = new FormData(event.currentTarget);
    const files = form.getAll('images').filter((item): item is File => item instanceof File && !!item.name);
    setError('');
    if (files.length > 8 || files.some(file => !file.size || file.size > maxImageBytes)
        || files.reduce((total, file) => total + file.size, 0) > maxTotalBytes) {
      setError('Choose up to 8 images, 5 MiB each and 20 MiB total.');
      return;
    }
    setSaving(true);
    try {
      const images = await Promise.all(files.map(encodeImage));
      const saved = await request<{ id: string }>(entry ? 'reference/' + entry.id : 'reference', entry ? 'PUT' : 'POST', {
        ...(entry ? { revision: entry.revision ?? 0 } : { request_id: requestId }),
        name: form.get('name'),
        characteristics: form.get('characteristics'),
        origins_and_habitat: form.get('origins_and_habitat'),
        potency: form.get('potency'),
        images,
      }, undefined, 60000);
      onSaved(saved.id);
    } catch (error) {
      setError(message(error));
    } finally {
      setSaving(false);
    }
  }

  return <form className="settings-content" onSubmit={event => void save(event)} aria-busy={saving}>
    <fieldset disabled={saving}>
      <legend>{entry ? 'Edit encyclopedia entry' : 'New encyclopedia entry'}</legend>
      <div className="field"><label htmlFor="entry-name">Name</label>
        <input id="entry-name" name="name" required maxLength={160} defaultValue={entry?.name} autoFocus />
      </div>
      <div className="field"><label htmlFor="entry-characteristics">Characteristics</label>
        <textarea id="entry-characteristics" name="characteristics" defaultValue={entry?.characteristics ?? entry?.description} rows={4} maxLength={10000} />
      </div>
      <div className="field"><label htmlFor="entry-origins">Origins and Habitat</label>
        <textarea id="entry-origins" name="origins_and_habitat" defaultValue={entry?.origins_and_habitat} rows={4} maxLength={10000} />
      </div>
      <div className="field"><label htmlFor="entry-images">Images</label>
        <input id="entry-images" name="images" type="file" multiple accept="image/jpeg,image/png,image/webp"
          aria-describedby="entry-image-limits" />
        <small id="entry-image-limits">{entry && 'Selected files will be added to the entry. '}JPEG, PNG or WebP. Up to 8 uploaded images, 5 MiB each and 20 MiB total.</small>
      </div>
      <div className="field"><label htmlFor="entry-potency">Potency</label>
        <textarea id="entry-potency" name="potency" defaultValue={entry?.potency} rows={3} maxLength={10000} />
      </div>
      <div className="form-actions">
        <button type="submit">{saving ? 'Saving…' : 'Save encyclopedia entry'}</button>
        <button type="button" className="secondary" onClick={() => {
          if (window.confirm('Discard this entry draft?')) onCancel();
        }}>Cancel</button>
      </div>
    </fieldset>
    {error && <p className="notice error" role="alert">{error}</p>}
  </form>;
}
