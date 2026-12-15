import { useId, useRef } from 'react';

export function DeletePhoto({ src, alt, disabled, onDelete }: {
  src: string;
  alt: string;
  disabled: boolean;
  onDelete: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const heading = useId();

  return <>
    <button type="button" className="secondary" disabled={disabled}
      onClick={() => dialog.current?.showModal()}>Delete photo</button>
    <dialog ref={dialog} className="panel photo-delete-dialog" aria-labelledby={heading}>
      <h3 id={heading}>Delete this photo?</h3>
      <img className="culture-thumbnail" src={src} alt={alt} loading="lazy" />
      <p>The photo will be removed from Opa TEK.</p>
      <form method="dialog" className="form-actions">
        <button type="submit" className="secondary" autoFocus>Cancel</button>
        <button type="button" disabled={disabled} onClick={() => {
          dialog.current?.close();
          onDelete();
        }}>Delete photo</button>
      </form>
    </dialog>
  </>;
}
