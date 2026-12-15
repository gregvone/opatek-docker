export type Health = { status: 'ok'; application: 'Opa TEK' };

export async function getHealth(signal?: AbortSignal): Promise<Health> {
  const response = await fetch('/api/v1/health', { signal, cache: 'no-store' });
  if (!response.ok) throw new Error('Server unavailable');
  const body: unknown = await response.json();
  if (!body || typeof body !== 'object' || !('status' in body) ||
      !('application' in body) || body.status !== 'ok' || body.application !== 'Opa TEK') {
    throw new Error('Unexpected server response');
  }
  return { status: 'ok', application: 'Opa TEK' };
}

export type StorageSummary = { status: 'ready'; schema_revision: string; record_count: number; deployment?: 'docker' };
export async function getStorage(signal?: AbortSignal): Promise<StorageSummary> {
  const response = await fetch('/api/v1/storage', { signal, cache: 'no-store' });
  if (!response.ok) throw new Error('Storage unavailable');
  const body = await response.json();
  if (body.status !== 'ready' || typeof body.schema_revision !== 'string' ||
      !Number.isInteger(body.record_count) || body.record_count < 0) throw new Error('Unexpected storage response');
  return body as StorageSummary;
}

export type Appearance = { sidebar_collapsed: boolean; revision: number };
export async function getSession(signal?: AbortSignal): Promise<string> {
  const response = await fetch('/api/v1/session', { signal, headers: { 'X-OpaTEK-Client': 'web' }, cache: 'no-store' });
  if (!response.ok) throw new Error('Session unavailable. Reload the page.');
  const body = await response.json();
  if (typeof body.csrf_token !== 'string') throw new Error('Unexpected session response');
  return body.csrf_token;
}
export async function appearanceRequest(token: string, value?: Appearance, signal?: AbortSignal): Promise<Appearance> {
  const response = await fetch('/api/v1/preferences/appearance', {
    method: value ? 'PUT' : 'GET', signal, cache: 'no-store',
    headers: { 'X-OpaTEK-Client': 'web', 'X-OpaTEK-CSRF': token, ...(value ? { 'Content-Type': 'application/json' } : {}) },
    body: value ? JSON.stringify(value) : undefined,
  });
  if (!response.ok) throw new Error(response.status === 409 ? 'This preference changed in another window. Reload preferences before saving.' : 'Could not save or load preferences. Check the local server, then reload preferences.');
  const body = await response.json();
  if (typeof body.sidebar_collapsed !== 'boolean' || !Number.isInteger(body.revision)) throw new Error('Unexpected preference response');
  return body;
}
