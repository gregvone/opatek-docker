// US volume uses the liquid gallon except for the explicitly labeled dry quart.
// Factors use grams and milliliters. See NIST Handbook 44, Appendix C.
export const units = {
  mg: { label: 'Milligrams (mg)', symbol: 'mg', family: 'mass', system: 'metric', factor: 0.001 },
  g: { label: 'Grams (g)', symbol: 'g', family: 'mass', system: 'metric', factor: 1 },
  kg: { label: 'Kilograms (kg)', symbol: 'kg', family: 'mass', system: 'metric', factor: 1000 },
  oz: { label: 'Ounces (oz)', symbol: 'oz', family: 'mass', system: 'us', factor: 453.59237 / 16 },
  lb: { label: 'Pounds (lb)', symbol: 'lb', family: 'mass', system: 'us', factor: 453.59237 },
  mL: { label: 'Milliliters (mL)', symbol: 'mL', family: 'volume', system: 'metric', factor: 1 },
  L: { label: 'Liters (L)', symbol: 'L', family: 'volume', system: 'metric', factor: 1000 },
  tsp: { label: 'US teaspoons (tsp)', symbol: 'tsp', family: 'volume', system: 'us', factor: 3785.411784 / 768 },
  tbsp: { label: 'US tablespoons (tbsp)', symbol: 'tbsp', family: 'volume', system: 'us', factor: 3785.411784 / 256 },
  fl_oz: { label: 'US fluid ounces (fl oz)', symbol: 'fl oz', family: 'volume', system: 'us', factor: 3785.411784 / 128 },
  cup: { label: 'US cups', symbol: 'cup', family: 'volume', system: 'us', factor: 3785.411784 / 16 },
  pt: { label: 'US liquid pints (pt)', symbol: 'pt', family: 'volume', system: 'us', factor: 3785.411784 / 8 },
  qt: { label: 'US liquid quarts (qt)', symbol: 'qt', family: 'volume', system: 'us', factor: 3785.411784 / 4 },
  gal: { label: 'US liquid gallons (gal)', symbol: 'gal', family: 'volume', system: 'us', factor: 3785.411784 },
  dry_qt: { label: 'US dry quarts', symbol: 'dry qt', family: 'volume', system: 'us', factor: 67.200625 * 16.387064 },
  each: { label: 'Count (each)', symbol: 'each', family: 'each', system: 'count', factor: 1 },
  brick: { label: 'Bricks', symbol: 'brick', family: 'brick', system: 'count', factor: 1 },
  bag: { label: 'Bags', symbol: 'bag', family: 'bag', system: 'count', factor: 1 },
  jar: { label: 'Jars', symbol: 'jar', family: 'jar', system: 'count', factor: 1 },
  plate: { label: 'Plates', symbol: 'plate', family: 'plate', system: 'count', factor: 1 },
} as const;

export type Unit = keyof typeof units;
export type UnitSystem = 'entered' | 'metric' | 'us';
export type Measurement = { amount: string; unit: Unit };
export type Ingredient = Measurement & { name: string; maximum: string | null };
export type RecipeMeasurements = { yield: Measurement; ingredients: Ingredient[] };

export const allUnits = Object.keys(units) as Unit[];

export function compatibleUnits(unit: Unit) {
  return allUnits.filter(option => units[option].family === units[unit].family);
}

export function convert(amount: number, from: Unit, into: Unit) {
  return from === into ? amount : amount * units[from].factor / units[into].factor;
}

export function preferredUnit(measurement: Measurement, system: UnitSystem): Unit {
  const { unit, amount } = measurement;
  const { family, system: current, factor } = units[unit];
  if (current === 'count' || system === 'entered' || system === current) return unit;
  const baseAmount = Number(amount) * factor;
  if (family === 'mass') {
    if (system === 'us') return baseAmount >= units.lb.factor ? 'lb' : 'oz';
    if (baseAmount >= 1000) return 'kg';
    return baseAmount >= 1 ? 'g' : 'mg';
  }
  if (system === 'us') return baseAmount >= units.qt.factor ? 'qt' : 'fl_oz';
  return baseAmount >= 1000 ? 'L' : 'mL';
}

const amountFormat = new Intl.NumberFormat(undefined, { maximumFractionDigits: 6 });
const smallAmountFormat = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 4 });

export function formatAmount(amount: number) {
  return (amount > 0 && amount < 0.000001 ? smallAmountFormat : amountFormat).format(amount);
}
