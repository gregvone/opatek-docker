import { useEffect, useState } from 'react';
import { message, request, type ReferenceLibrary, type ReferencePhoto, type ReferenceProfile } from './client';
import { IconLink } from '../IconLink';
import { recordPhoto } from '../linkPhotos';

export function useReferenceLibrary() {
  const [library, setLibrary] = useState<ReferenceLibrary | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    request<ReferenceLibrary>('reference', 'GET', undefined, controller.signal).then(value => {
      if (!controller.signal.aborted) { setLibrary(value); setError(value.error ?? ''); }
    }).catch(error => {
      if (!controller.signal.aborted) setError(message(error));
    });
    return () => controller.abort();
  }, []);
  return { library, error };
}

export const encyclopediaLink = (id: string) => '#/encyclopedia?profile=' + encodeURIComponent(id);

function OriginalImage({ src, original, label, unavailable }: {
  src: string; original: string; label: string; unavailable: string;
}) {
  const [failed, setFailed] = useState(false);
  return failed ? <span className="photo-placeholder">{unavailable}</span>
    : <a className="reference-image-link" href={original} target="_blank" rel="noreferrer"
        aria-label={'Open original image: ' + label} title="Open original image">
        <img className="culture-thumbnail" src={src} alt={label} onError={() => setFailed(true)} loading="lazy" />
      </a>;
}

type LabPhoto = { id: string; record_id: string; code: string; name: string; kind: 'culture' | 'container';
  culture_type: import('./cultureTypes').CultureType | null; form: string | null };

export function LinkedLabPictures({ profileId }: { profileId: string }) {
  const [photos, setPhotos] = useState<LabPhoto[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    request<{ items: LabPhoto[] }>('reference/' + profileId + '/lab-photos', 'GET', undefined, controller.signal)
      .then(result => { if (!controller.signal.aborted) setPhotos(result.items); })
      .catch(error => { if (!controller.signal.aborted) setError(message(error)); });
    return () => controller.abort();
  }, [profileId]);

  return <section aria-label="Linked cycle photos">
    <h3>Linked cycle photos</h3>
    {error ? <p className="notice error" role="alert">{error}</p> : photos === null
      ? <p role="status">Loading linked photos…</p>
      : photos.length === 0 ? <p className="muted">No photos from linked records yet.</p>
      : <div className="culture-photo-grid">{photos.map(photo => {
          const original = '/api/v1/culture-photos/' + photo.id;
          const record = (photo.kind === 'container' ? '#/grows?container=' : '#/cultures?record=') + photo.record_id;
          return <figure className="reference-picture" key={photo.id}>
            <OriginalImage src={original + '?thumbnail=true'} original={original}
              label={'Photo from ' + photo.code} unavailable="Cycle photo unavailable" />
            <figcaption><IconLink href={record} label={photo.code + ' · ' + photo.name} photo={recordPhoto(photo)} caption /></figcaption>
          </figure>;
        })}</div>}
  </section>;
}

export function ReferencePicture({ photo, profileId, packageId }: {
  photo: ReferencePhoto; profileId: string; packageId: string | null;
}) {
  const url = packageId && !photo.local ? '/api/v1/reference-photos/' + packageId + '/' + photo.id
    : '/api/v1/reference-images/' + profileId + '/' + photo.id;
  return <figure className="reference-picture">
    <OriginalImage src={url} original={url} label={photo.caption} unavailable="Reference photo unavailable" />
    {(photo.credit || photo.license) && <figcaption>
      {['Encyclopedia photo', photo.credit, photo.license].filter(Boolean).join(' · ')}
    </figcaption>}
  </figure>;
}

export function LinkedReference({ library, id, name, picture = true }: {
  library: ReferenceLibrary | null;
  id: string;
  name: string | null;
  picture?: boolean;
}) {
  const profile = library?.items.find(item => item.id === id && item.available);
  const photo = profile?.photos[0];
  return <div className="linked-reference">
    {profile
      ? <IconLink href={encyclopediaLink(id)} label={profile.name} photo="reference-book" caption />
      : <span>{name || 'Linked encyclopedia entry'}{library && ' · Entry unavailable'}</span>}
    {!!profile?.aliases.length && <p className="muted">Aliases: {profile.aliases.join(', ')}</p>}
    {picture && profile && photo && <ReferencePicture key={photo.id} photo={photo} profileId={profile.id}
      packageId={profile.package_id} />}
  </div>;
}

export function referenceOption(profile: ReferenceProfile) {
  return profile.species_label ? profile.name + ' · ' + profile.species_label : profile.name;
}
