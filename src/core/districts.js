// District addresses (#39): /district/house/6 and /district/senate/18; the key is "house-6". scripts/atlas/feeds/
// districts.py names them the same way. Pure: no DOM access.
export const DISTRICT_COUNT = {house: 150, senate: 31};
export const DISTRICT_KEY = /^(house|senate)-([1-9]\d{0,2})$/;
// "house-6" -> ['house', 6], or null for a key that names no district (house-151, senate-0, house-06).
export function parseDistrict(key) {
  const m = DISTRICT_KEY.exec(String(key || ''));
  if (!m) return null;
  const n = Number(m[2]);
  return n <= DISTRICT_COUNT[m[1]] ? [m[1], n] : null;
}
export const districtKey = (chamber, n) => `${chamber}-${Number(n)}`;
export const districtPath = (chamber, n) => `/district/${chamber}/${Number(n)}`;
export const districtLabel = (chamber, n) => `Texas ${chamber === 'house' ? 'House' : 'Senate'} District ${Number(n)}`;
// The path's anchored pattern: House 1-150, Senate 1-31, no leading zero.
export const DISTRICT_MATCH = '^/district/(house/([1-9]|[1-9][0-9]|1[0-4][0-9]|150)|senate/([1-9]|[12][0-9]|3[01]))$';
