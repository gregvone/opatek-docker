export type Stock = { id: string; name: string; unit: 'each' | 'g' | 'mL'; balance: string };
export type Equipment = { id: string; name: string; notes: string; allocation_id: string | null; allocation_reason: string | null };
export type StockAmount = { stock_id: string; quantity: string };
export type MaterialList = { id: string; revision: number; name: string; items: StockAmount[] };
export type InventoryCatalog = { stock: Stock[]; equipment: Equipment[]; lists: MaterialList[] };
export type RegistrationInventory = {
  items: StockAmount[];
  equipment_ids: string[];
  material_list?: { id: string; revision: number };
};
export type InventoryPreview = {
  already_recorded: boolean;
  stock: { id: string; name: string; unit: string; quantity: string; balance: string; remaining: string }[];
  equipment: string[];
};
export type InventoryActivity = {
  id: string;
  kind: 'adjustment' | 'allocation' | 'release' | 'registration' | 'correction';
  recorded_at: string;
  reason: string;
  reverses_id: string | null;
  corrected_by: string | null;
  list_name: string | null;
  list_revision: number | null;
  movements: { name: string; unit: string; delta: string }[];
  equipment: { name: string; action: 'Allocated' | 'Released' }[];
  cultures: { id: string; code: string; culture_type: import('./cultureTypes').CultureType; form: string }[];
};
export type InventoryHistory = { items: InventoryActivity[]; next_offset: number | null };
