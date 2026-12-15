import { useState, type ComponentPropsWithoutRef, type DOMAttributes } from 'react';
import { createPortal } from 'react-dom';

import './photo-links.css';

export type LinkPhoto = 'plate' | 'liquid' | 'grain' | 'fruiting' | 'bench' | 'syringes' | 'spore-print' | 'slant'
  | 'recipe-book' | 'reference-book' | 'records' | 'inventory' | 'observation' | 'snooze' | 'dismiss' | 'mark-ready'
  | 'keep-growing' | 'camera' | 'settings' | 'conditions' | 'export' | 'lineage' | 'receive' | 'attention'
  | 'dark-box' | 'boom-room' | 'chill-box';

export function PhotoArtwork({ photo, className }: { photo: LinkPhoto; className: string }) {
  return <span className={['lab-photo', photo, className].join(' ')} data-photo={photo} aria-hidden="true" />;
}

type Props = Omit<ComponentPropsWithoutRef<'a'>, 'children' | 'aria-label' | 'title'> & {
  label: string;
  caption?: boolean;
  photo: LinkPhoto;
};

function usePhotoTooltip(label: string) {
  const [position, setPosition] = useState<{ x: number; y: number; above: boolean } | null>(null);
  const hide = () => setPosition(null);

  function show(control: HTMLElement) {
    const box = control.getBoundingClientRect();
    const margin = Math.min(126, window.innerWidth / 2);
    const x = Math.max(margin, Math.min(window.innerWidth - margin, box.left + box.width / 2));
    const above = window.innerHeight - box.bottom < 58;
    setPosition({ x, y: above ? box.top - 7 : box.bottom + 7, above });
  }

  const events: Pick<DOMAttributes<HTMLElement>,
    'onMouseEnter' | 'onMouseLeave' | 'onFocus' | 'onBlur' | 'onKeyDown'> = {
    onMouseEnter: event => show(event.currentTarget),
    onMouseLeave: event => { if (!event.currentTarget.matches(':focus-visible')) hide(); },
    onFocus: event => { if (event.currentTarget.matches(':focus-visible')) show(event.currentTarget); },
    onBlur: hide,
    onKeyDown: event => { if (event.key === 'Escape') hide(); },
  };
  const tooltip = position && createPortal(<span className={'link-tooltip' + (position.above ? ' above' : '')}
    aria-hidden="true" style={{ left: position.x, top: position.y }}>{label}</span>, document.body);

  return { events, hide, tooltip };
}

export function IconLink({ label, caption, photo, className, onClick, href, target, ...props }: Props) {
  const { events, hide, tooltip } = usePhotoTooltip(label);
  const link = <a {...props} {...events} href={href} target={target} aria-label={label}
    className={['icon-link', className].filter(Boolean).join(' ')}
    onClick={event => { hide(); onClick?.(event); }}>
    <PhotoArtwork photo={photo} className="icon-link-photo" />
  </a>;

  return <>
    {caption ? <span className="link-caption"><span>{label}</span>{link}</span> : link}
    {tooltip}
  </>;
}

type ButtonProps = Pick<ComponentPropsWithoutRef<'button'>, 'className' | 'disabled' | 'onClick'> & {
  label: string;
  photo: LinkPhoto;
};

export function PhotoButton({ label, photo, className, disabled, onClick }: ButtonProps) {
  const { events, hide, tooltip } = usePhotoTooltip(label);
  return <>
    <button {...events} type="button" className={className} aria-label={label} disabled={disabled}
      onClick={event => { hide(); onClick?.(event); }}>
      <PhotoArtwork photo={photo} className="photo-button-image" />
    </button>
    {tooltip}
  </>;
}
