import { useRef, useState } from 'react';
import { download, message, request } from './client';

type Preview = {
  preview_id: string; sha256: string; created_at: string; schema_revision: string;
  record_count: number; setting_count: number; file_count: number; photo_count: number; bytes: number;
};

export function BackupRestore({ onRestored }: { onRestored: () => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [backupError, setBackupError] = useState('');
  const [backupNotice, setBackupNotice] = useState('');

  async function createBackup() {
    if (busy) return;
    setBusy(true); setBackupError(''); setBackupNotice('Preparing a complete workspace backup…');
    try {
      const stamp = new Date().toISOString().replaceAll(':', '-').replace(/\.\d{3}Z$/, 'Z');
      await download('backup/create', `opatek-backup-${stamp}.opatek.zip`);
      setBackupNotice('Backup downloaded to your device. Keep the .opatek.zip file somewhere safe.');
    } catch (issue) { setBackupNotice(''); setBackupError(message(issue)); }
    finally { setBusy(false); }
  }

  async function inspect() {
    const file = input.current?.files?.[0];
    if (!file) { setError('Choose an Opa TEK backup file first.'); return; }
    setBusy(true); setError(''); setNotice(''); setPreview(null);
    try {
      const result = await request<Preview>('backup/preview', 'POST', file, undefined, 10 * 60 * 1000);
      setPreview(result);
    } catch (issue) { setError(message(issue)); }
    finally { setBusy(false); }
  }

  async function restore() {
    if (!preview || busy) return;
    const date = new Date(preview.created_at).toLocaleString();
    if (!window.confirm(`Restore the backup from ${date} with ${preview.record_count} records? This replaces the current Docker workspace. Opa TEK keeps the previous data for recovery.`)) return;
    setBusy(true); setError(''); setNotice('Restoring and checking the backup…');
    try {
      const result = await request<{ restored: boolean; record_count: number }>('backup/restore', 'POST',
        { preview_id: preview.preview_id, sha256: preview.sha256 }, undefined, 10 * 60 * 1000);
      setPreview(null);
      setNotice(`Restore complete. ${result.record_count} records are now in this workspace.`);
      if (input.current) input.current.value = '';
      onRestored();
    } catch (issue) { setNotice(''); setError(message(issue)); }
    finally { setBusy(false); }
  }

  return <>
    <section aria-labelledby="backup-create-title">
      <h3 id="backup-create-title">Create a backup</h3>
      <p>Download a validated backup of your restorable workspace data, including saved records and settings, original photos, and reference packages. Runtime credentials are excluded. You can use this file to restore the workspace later.</p>
      <button type="button" disabled={busy} onClick={() => void createBackup()}>{busy ? 'Preparing backup…' : 'Download backup'}</button>
      {backupNotice && <p className="notice" role="status">{backupNotice}</p>}
      {backupError && <p className="notice error" role="alert">{backupError}</p>}
    </section>
    <section aria-labelledby="backup-restore-title">
      <h3 id="backup-restore-title">Restore a backup</h3>
      <p>Choose a standard Opa TEK <code>.opatek.zip</code> backup. Opa TEK validates it and shows its contents before you confirm. The original archive is not changed.</p>
      <label className="field">Backup file<input ref={input} type="file" accept=".zip,application/zip" disabled={busy} /></label>
      <div className="form-actions"><button type="button" disabled={busy} onClick={() => void inspect()}>
        {busy && !preview ? 'Checking backup…' : 'Preview backup'}
      </button></div>
      {preview && <div className="notice" role="group" aria-label="Backup preview">
        <h4>Backup preview</h4>
        <dl className="backup-preview">
          <dt>Created</dt><dd>{new Date(preview.created_at).toLocaleString()}</dd>
          <dt>Schema</dt><dd>{preview.schema_revision}</dd>
          <dt>Records</dt><dd>{preview.record_count}</dd>
          <dt>Settings</dt><dd>{preview.setting_count}</dd>
          <dt>Files</dt><dd>{preview.file_count}</dd>
          <dt>Original photos</dt><dd>{preview.photo_count}</dd>
        </dl>
        <p>This will replace the active Docker data. A safety copy or recoverable previous generation will be retained.</p>
        <button type="button" disabled={busy} onClick={() => void restore()}>{busy ? 'Restoring…' : 'Confirm restore'}</button>
      </div>}
      {error && <p className="notice error" role="alert">{error}</p>}
      {notice && <p className="notice" role="status">{notice}</p>}
    </section>
  </>;
}
