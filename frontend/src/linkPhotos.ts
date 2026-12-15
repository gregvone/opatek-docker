import type { LinkPhoto } from './IconLink';
import type { CultureType, SummaryCultureType } from './features/cultureTypes';

const culturePhotos = {
  agar: 'plate',
  liquid: 'liquid',
  syringes: 'syringes',
  spores: 'spore-print',
  slant: 'slant',
  spawn: 'grain',
} as const satisfies Record<SummaryCultureType | CultureType, LinkPhoto>;

const recordKinds: Partial<Record<string, LinkPhoto>> = {
  container: 'fruiting',
  inventory: 'inventory',
  personal_strain: 'reference-book',
};

const recordPrefixes: Partial<Record<string, LinkPhoto>> = {
  AG: 'plate',
  LC: 'liquid',
  SP: 'spore-print',
  SL: 'slant',
  SB: 'grain',
  FC: 'fruiting',
  ST: 'reference-book',
};

export const culturePhoto = (type: SummaryCultureType | CultureType): LinkPhoto => culturePhotos[type];

export function recordPhoto(record: {
  code?: string | null;
  kind?: string;
  culture_type?: CultureType | null;
  form?: string | null;
  syringe_content?: string | null;
  is_syringe?: number | boolean | null;
}): LinkPhoto {
  if (record.syringe_content || record.is_syringe || record.form?.toLowerCase() === 'syringe') return 'syringes';
  if (record.culture_type) return culturePhoto(record.culture_type);
  return (record.kind && recordKinds[record.kind]) || (record.code && recordPrefixes[record.code.split('-')[0]]) || 'records';
}
