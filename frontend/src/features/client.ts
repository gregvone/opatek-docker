import { getSession } from '../api';

export async function request<T>(path: string, method = 'GET', body?: unknown, signal?: AbortSignal, timeoutMs = 10000): Promise<T> {
  const timeout = new AbortController();
  const timer = window.setTimeout(() => timeout.abort(), timeoutMs);
  const abort = () => timeout.abort(); signal?.addEventListener('abort', abort);
  try {
    const token = await getSession(timeout.signal);
    const file = body instanceof Blob;
    const response = await fetch('/api/v1/' + path, { method, signal: timeout.signal, cache: 'no-store',
      headers: { 'X-OpaTEK-Client': 'web', 'X-OpaTEK-CSRF': token, ...(body ? { 'Content-Type': file ? 'application/octet-stream' : 'application/json' } : {}) },
      body: file ? body : body ? JSON.stringify(body) : undefined });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      if (Array.isArray(error.detail)) throw new Error(error.detail.map((item: { loc: string[]; msg: string }) => item.loc.slice(1).join(' ') + ': ' + item.msg).join('. '));
      throw new Error(typeof error.detail === 'string' ? error.detail : 'The local server could not complete this request. Your draft is kept; try again.');
    }
    return await response.json() as T;
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw new Error('The request was interrupted. Your draft is kept. Retry the same save or reload the list to check its result.');
    throw error;
  } finally { window.clearTimeout(timer); signal?.removeEventListener('abort', abort); }
}

export async function download(path: string, filename: string, timeoutMs = 10 * 60 * 1000): Promise<void> {
  const timeout = new AbortController();
  const timer = window.setTimeout(() => timeout.abort(), timeoutMs);
  try {
    const token = await getSession(timeout.signal);
    const response = await fetch('/api/v1/' + path, { method: 'POST', signal: timeout.signal, cache: 'no-store',
      headers: { 'X-OpaTEK-Client': 'web', 'X-OpaTEK-CSRF': token, 'Content-Type': 'application/json' }, body: '{}' });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(typeof error.detail === 'string' ? error.detail : 'The local server could not create a backup. Try again.');
    }
    const url = URL.createObjectURL(await response.blob());
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = filename;
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw new Error('Backup creation timed out. Try again.');
    throw error;
  } finally { window.clearTimeout(timer); }
}

export type Strain = { characteristics: string; origin: string; has_picture: 0 | 1; id: string; code: string; name: string; species_label: string; notes: string; reference_id: string | null; reference_name: string | null; revision: number; culture_count: number; created_at: string; updated_at: string; history?: { revision: number; recorded_at: string; snapshot: { name: string; species_label: string; notes: string } }[] };
export type StrainDetail = Strain & {
  photos: { id: string; record_id: string; code: string; name: string; kind: 'container' | 'culture';
    culture_type: import('./cultureTypes').CultureType | null; form: string | null }[];
};
export const strainPictureUrl = (strain: Pick<Strain, 'id' | 'revision'>) => '/api/v1/collection/' + strain.id + '/picture?revision=' + strain.revision;
export type ReferencePhoto = { id: string; caption: string; local?: boolean; credit: string | null; license: string | null };
export type ReferenceProfile = { id: string; package_id: string | null; name: string; species_label: string; description: string; authored?: boolean; revision?: number; characteristics?: string; origins_and_habitat?: string; potency?: string; photos: ReferencePhoto[]; aliases: string[]; ambiguous_aliases: string[]; favorite: boolean; note: string; bookmark_revision: number; available: boolean; claims: { text: string; evidence: string; source_ids: string[] }[]; sources: { id: string; title: string; author: string | null; url: string | null; published_on: string | null }[] };
export type ReferencePackage = {
  package_id: string; content_version: string; synthetic_fixture: boolean;
  species_label?: string; release: number | null;
};
export type ReferenceLibrary = { packages: ReferencePackage[]; error: string | null; items: ReferenceProfile[] };
export const message = (error: unknown) => error instanceof Error ? error.message : 'The request could not be completed. Your draft is kept.';
