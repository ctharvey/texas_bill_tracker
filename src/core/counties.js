// County addresses (#63): "Fort Bend" -> /county/fort-bend. scripts/atlas/feeds/counties.py names them the same way;
// tests/fixtures/counties.json holds cases both sides must produce.
export const COUNTY_SLUG = /^[a-z]+(?:-[a-z]+)*$/;
export const countySlug = name => String(name || '').toLowerCase().replace(/[^a-z]+/g, '-').replace(/^-+|-+$/g, '');
export const countyPath = name => `/county/${countySlug(name)}`;
// The county a slug names in the district tables' county list, or null.
export const countyBySlug = (names, slug) => (names || []).find(n => countySlug(n) === slug) || null;
