// Bills by number (/bills) and one range of 100 (/bills/hb/1000): every bill reachable by its number (#59).
import {state} from '../../core/state.js';
import {esc} from '../../core/dom.js';
import {nearRow} from '../near/view.js';
import {BILL_TYPES, TYPE_NAME, RANGE_KEY, rangeBills, rangeCounts, rangeEnd, rangeLabel, rangePath} from '../../core/ranges.js';

const head = (kind, title) => `<div class="section-head"><div><div class="section-overline">${kind}</div><h2>${esc(title)}</h2></div><span class="subtitle">90th Legislature</span></div>`;

// The range on screen as "HB 1000–1099", or null when the address names none.
export const rangeTitle = () => RANGE_KEY.test(state.billRange || '') ? rangeLabel(state.billRange) : null;

export function billsIndexMarkup() {
  const counts = rangeCounts(state.bills);
  if (!counts.size) return `${head('BY NUMBER', 'Bills by number')}<p class="review-empty">No bills in this snapshot yet.</p>`;
  const groups = BILL_TYPES.map(([type, name]) => {
    const keys = [...counts.keys()].filter(k => k.startsWith(`${type}-`));
    if (!keys.length) return '';
    const total = keys.reduce((n, k) => n + counts.get(k), 0);
    return `<section class="today-group range-type" id="${type.toLowerCase()}"><h3>${esc(name)} <span class="subtitle">${total}</span></h3><ul class="range-list">${keys.map(k => `<li><a class="text-link" href="${esc(rangePath(k))}">${esc(rangeLabel(k))}</a> <span class="subtitle">${counts.get(k)}</span></li>`).join('')}</ul></section>`;
  }).join('');
  return `${head('BY NUMBER', 'Bills by number')}<p class="near-hint">Every bill and resolution in this snapshot, by number, in pages of 100.</p>${groups}`;
}

export function rangeMarkup() {
  const key = state.billRange;
  if (!RANGE_KEY.test(key || '')) return `${head('BY NUMBER', 'Range not found')}<div class="info-callout callout-warn" data-not-found>This address names no range of bill numbers. See <a class="text-link" href="/bills" data-view="bills">all bills by number</a>.</div>`;
  const [type, start] = key.split('-'), rows = rangeBills(state.bills, key);
  const keys = [...rangeCounts(state.bills).keys()].filter(k => k.startsWith(`${type}-`)), at = keys.indexOf(key);
  const nav = [at > 0 ? `<a class="text-link" href="${esc(rangePath(keys[at - 1]))}">Previous: ${esc(rangeLabel(keys[at - 1]))}</a>` : '',
    at >= 0 && at < keys.length - 1 ? `<a class="text-link" href="${esc(rangePath(keys[at + 1]))}">Next: ${esc(rangeLabel(keys[at + 1]))}</a>` : '',
    '<a class="text-link" href="/bills" data-view="bills">All bills by number</a>'].filter(Boolean).join(' · ');
  const noun = rows.length === 1 ? TYPE_NAME[type].slice(0, -1) : TYPE_NAME[type];
  const lead = `${rows.length} ${noun} numbered ${start} to ${rangeEnd(Number(start))} in this snapshot.`;
  return `${head(TYPE_NAME[type].toUpperCase(), rangeLabel(key))}<p class="near-hint">${esc(lead)}</p>${rows.length ? `<section class="today-group">${rows.map(bill => nearRow({bill, notes: []})).join('')}</section>` : '<p class="review-empty">No bills in this range yet.</p>'}<p class="near-hint">${nav}</p>`;
}
