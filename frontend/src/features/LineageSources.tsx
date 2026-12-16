import { materialLabel, lifecycleLabels, type Culture, type CultureType, type LiquidForm } from './cultureTypes';

export type SourceLink = { source_id: string; certainty: 'confirmed' | 'possible'; evidence: string };
export const blankSource: SourceLink = { source_id: '', certainty: 'confirmed', evidence: '' };

export function eligibleSource(culture: Culture) {
  return !culture.archived_at && !['completed', 'consumed', 'discarded'].includes(culture.lifecycle)
    && !culture.review_required && !culture.test_locked && !(culture.syringe_content && culture.remaining_ml === 0);
}

type CreationDestination = CultureType | 'container';

export const creationSourceInstructions: Record<CreationDestination, string> = {
  agar: 'Choose Ready agar, an available test plate, Ready liquid culture, or a Saved spore print.',
  liquid: 'For jars, choose Ready agar, a Ready liquid culture syringe, or a Saved culture slant. Syringes are received from outside the lab.',
  spawn: 'Choose a Ready liquid culture jar or syringe with measured volume, or a Ready agar plate.',
  spores: 'Choose a saved source record.',
  slant: 'Choose a Ready agar culture.',
  container: 'Choose a Ready spawn bag or jar.',
};

export function eligibleCreationSource(culture: Culture, destination: CreationDestination, liquidForm?: LiquidForm) {
  if (!eligibleSource(culture) || culture.syringe_content === 'spores') return false;
  if (culture.is_test_plate) return destination === 'agar';
  const { lifecycle, culture_type: type, form } = culture;
  if (destination === 'spores') return false;
  if (destination === 'slant') return type === 'agar' && lifecycle === 'ready';
  if (type === 'slant') return destination === 'liquid' && liquidForm !== 'syringe' && lifecycle === 'saved';
  if (destination === 'agar' && type === 'spores') return lifecycle === 'saved';
  if (lifecycle !== 'ready') return false;
  if (destination === 'liquid' && liquidForm === 'syringe') return false;
  if (destination === 'container') {
    return type === 'spawn' && ['bag', 'jar', 'spawn bag', 'spawn jar'].includes(form.toLowerCase());
  }
  const measuredLiquid = type === 'liquid' && (culture.remaining_ml ?? 0) > 0;
  if (destination === 'spawn') return (type === 'agar' && ['plate', 'agar plate'].includes(form.toLowerCase()))
    || (type === 'liquid' && measuredLiquid && ['jar', 'syringe'].includes(form.toLowerCase()));
  if (destination === 'liquid') {
    if (liquidForm === 'syringe') return measuredLiquid && form.toLowerCase() === 'jar';
    return type === 'agar' || (measuredLiquid && form.toLowerCase() === 'syringe');
  }
  return measuredLiquid || type === 'agar';
}

export function sourceOption(item: Culture) {
  return [item.code, item.name, item.strain_name, materialLabel(item), lifecycleLabels[item.lifecycle]].join(' · ');
}

export function SourceFields({ id, link, options, onChange }: {
  id: string;
  link: SourceLink;
  options: Culture[];
  onChange: (link: SourceLink) => void;
}) {
  return <div className="lineage-source-fields">
    <div className="form-grid">
      <div className="field"><label htmlFor={id + '-culture'}>Source culture</label>
        <select id={id + '-culture'} required value={link.source_id}
          onChange={event => onChange({ ...link, source_id: event.target.value })}>
          <option value="">Choose a source culture</option>
          {link.source_id && !options.some(culture => culture.id === link.source_id)
            && <option value={link.source_id}>Previously selected source</option>}
          {options.map(culture => <option key={culture.id} value={culture.id}>
            {culture.code} · {culture.name} · {materialLabel(culture)} · {lifecycleLabels[culture.lifecycle]}
          </option>)}
        </select>
      </div>
      <div className="field"><label htmlFor={id + '-certainty'}>Certainty</label>
        <select id={id + '-certainty'} value={link.certainty}
          onChange={event => onChange({ ...link, certainty: event.target.value as SourceLink['certainty'] })}>
          <option value="confirmed">Confirmed</option><option value="possible">Possible</option>
        </select>
      </div>
    </div>
    <div className="field"><label htmlFor={id + '-evidence'}>Evidence note (optional)</label>
      <textarea id={id + '-evidence'} rows={2} maxLength={2000} value={link.evidence}
        onChange={event => onChange({ ...link, evidence: event.target.value })} />
    </div>
  </div>;
}
