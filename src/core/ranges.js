// Bill-number ranges (#59): /bills lists each bill type's ranges, /bills/<type>/<start> the bills in one range of 100.
// scripts/atlas/feeds/ranges.py names them the same way (tests/fixtures/bill_ranges.json). Pure: no DOM access.
export const BILL_TYPES = [['HB', 'House bills'], ['SB', 'Senate bills'], ['HJR', 'House joint resolutions'],
  ['SJR', 'Senate joint resolutions'], ['HCR', 'House concurrent resolutions'], ['SCR', 'Senate concurrent resolutions'],
  ['HR', 'House resolutions'], ['SR', 'Senate resolutions']];
export const TYPE_NAME = Object.fromEntries(BILL_TYPES);
export const RANGE_SIZE = 100;
const SPLIT = /^(HJR|SJR|HCR|SCR|HB|SB|HR|SR)([1-9]\d{0,4})$/;
// A range key: "HB-1000" (HB 1000-1099), "HB-1" (HB 1-99).
export const RANGE_KEY = /^(HJR|SJR|HCR|SCR|HB|SB|HR|SR)-(1|[1-9]\d{0,2}00)$/;

export const rangeStart = n => n < RANGE_SIZE ? 1 : Math.floor(n / RANGE_SIZE) * RANGE_SIZE;
export const rangeEnd = start => start === 1 ? RANGE_SIZE - 1 : start + RANGE_SIZE - 1;

// "HB1042" -> "HB-1000"; null for anything that is not a bill id.
export function rangeKey(billId) {
  const m = SPLIT.exec(String(billId || ''));
  return m ? `${m[1]}-${rangeStart(Number(m[2]))}` : null;
}
// "HB-1000" -> "/bills/hb/1000"; null for an invalid key.
export function rangePath(key) {
  const m = RANGE_KEY.exec(String(key || ''));
  return m ? `/bills/${m[1].toLowerCase()}/${m[2]}` : null;
}
// "HB-1000" -> "HB 1000–1099".
export function rangeLabel(key) {
  const m = RANGE_KEY.exec(String(key || ''));
  return m ? `${m[1]} ${m[2]}–${rangeEnd(Number(m[2]))}` : null;
}
const number = id => Number(SPLIT.exec(id)?.[2] || 0);

// The bills in one range, lowest number first.
export function rangeBills(bills, key) {
  if (!RANGE_KEY.test(String(key || ''))) return [];
  return (bills || []).filter(b => rangeKey(b?.id) === key).sort((a, b) => number(a.id) - number(b.id));
}

// Range key -> bill count, in index order (type order, then number).
export function rangeCounts(bills) {
  const counts = new Map();
  for (const b of bills || []) {
    const key = rangeKey(b?.id);
    if (key) counts.set(key, (counts.get(key) || 0) + 1);
  }
  const order = Object.fromEntries(BILL_TYPES.map(([t], i) => [t, i]));
  return new Map([...counts].sort(([a], [b]) => {
    const [ta, sa] = a.split('-'), [tb, sb] = b.split('-');
    return order[ta] - order[tb] || Number(sa) - Number(sb);
  }));
}
