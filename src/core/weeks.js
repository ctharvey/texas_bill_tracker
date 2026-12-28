// Weekly pages (#65): /week/<Monday> (/week/2027-01-11). scripts/atlas/feeds/weeks.py names them the same way and writes
// live/weeks/<Monday>.json, which the app draws the page from. Pure: no DOM access.
const DAY = /^20\d{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$/;
export const WEEK_MATCH = '^/week/20[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$';
const utc = day => new Date(`${day}T12:00:00Z`);
// A week's key is its Monday. A date that is no Monday, or no date at all (2027-02-30), names no week.
export const isWeek = key => DAY.test(key || '') && utc(key).toISOString().slice(0, 10) === key && utc(key).getUTCDay() === 1;
export const weekPath = key => isWeek(key) ? `/week/${key}` : null;
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
// "Jan 11 to 17, 2027", "Nov 30 to Dec 6, 2026", "Dec 28, 2026 to Jan 3, 2027".
export function weekLabel(key) {
  if (!isWeek(key)) return null;
  const a = utc(key), b = new Date(a.getTime() + 6 * 86400000);
  const [m1, d1, y1, m2, d2, y2] = [a, b].flatMap(d => [d.getUTCMonth(), d.getUTCDate(), d.getUTCFullYear()]);
  if (y1 !== y2) return `${MONTHS[m1]} ${d1}, ${y1} to ${MONTHS[m2]} ${d2}, ${y2}`;
  return `${MONTHS[m1]} ${d1} to ${m1 === m2 ? '' : `${MONTHS[m2]} `}${d2}, ${y2}`;
}
