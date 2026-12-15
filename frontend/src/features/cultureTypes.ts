export const cultureTypes = {
  agar: 'Agar',
  liquid: 'Liquid Culture',
  spores: 'Spore Prints',
  slant: 'Culture Slants',
  spawn: 'Spawn Bags / Containers',
} as const;

export type CultureType = keyof typeof cultureTypes;
export const cultureRoutes = {
  agar: 'agar', liquid: 'liquid-culture', spores: 'spore-prints', slant: 'culture-slants', spawn: 'spawn',
} as const;
export const cultureRoute = (type: CultureType) => '#/' + cultureRoutes[type];

export const summaryCultureTypes = {
  agar: cultureTypes.agar,
  liquid: 'Liquid Culture Jars',
  syringes: 'Syringes',
  spawn: cultureTypes.spawn,
  spores: cultureTypes.spores,
} as const;
export type SummaryCultureType = keyof typeof summaryCultureTypes;
export type CultureSummaryStatus = 'growing' | 'ready';

export function summaryCultureType(value: string | null): SummaryCultureType | undefined {
  return (Object.keys(summaryCultureTypes) as SummaryCultureType[]).find(type => type === value);
}

export type LiquidForm = 'jar' | 'syringe';
export const syringeLabels = { culture: 'Liquid culture syringe', spores: 'Spore syringe' } as const;
export const liquidRoute = (form: LiquidForm) => '#/liquid-' + (form === 'jar' ? 'jars' : 'syringes');

export type CulturePreset = Exclude<CultureType, 'spores'>;
export const lifecycleLabels = {
  saved: 'Saved', registered: 'Registered', growing: 'Growing', testing: 'Testing', pinning: 'Pinning', fruiting: 'Fruiting', ready: 'Ready', stored: 'Stored',
  available: 'Available', consumed: 'Consumed', completed: 'Completed', discarded: 'Discarded',
} as const;
export type Lifecycle = keyof typeof lifecycleLabels;

export type Culture = {
  id: string;
  kind: 'culture';
  code: string;
  name: string;
  strain_id: string;
  strain_name: string;
  reference_id: string | null;
  reference_name: string | null;
  inventory_activity_id: string | null;
  inventory_correction_id: string | null;
  culture_type: CultureType;
  form: string;
  acquired_on: string;
  origin: string;
  supplier: string;
  location: string;
  notes: string;
  archived_at: string | null;
  lifecycle: Lifecycle;
  revision: number;
  last_observed_on: string | null;
  cover_id: string | null;
  recipe_id: string | null;
  recipe_name: string | null;
  syringe_content: keyof typeof syringeLabels | null;
  capacity_ml: number | null;
  remaining_ml: number | null;
  flush_id: string | null;
  flush_sequence: number | null;
  flush_container_id: string | null;
  flush_container_code: string | null;
  review_required?: number;
  is_test_plate?: number;
  needs_retest?: number;
  test_locked?: number;
  deleted_source_count?: number;
};

export function materialLabel(item: Culture) {
  if (item.culture_type === 'slant') return 'Culture slant';
  return item.syringe_content ? syringeLabels[item.syringe_content] : cultureTypes[item.culture_type];
}
