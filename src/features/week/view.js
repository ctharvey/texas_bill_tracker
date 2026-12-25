// Weekly pages (#65): /week/<Monday> and the "Week by week" list on the Articles page. The data run writes what each
// week holds (live/weeks/, scripts/atlas/feeds/weeks.py); the bills themselves come from the snapshot.
import {state} from '../../core/state.js';
import {esc} from '../../core/dom.js';
import {timeoutSignal, httpError} from '../../core/net.js';
import {renderContent} from '../../core/router.js';
import {billHref} from '../../core/links.js';
import {isWeek, weekPath, weekLabel} from '../../core/weeks.js';
import {shortDate} from '../../core/format.js';
import {nearRow} from '../near/view.js';

const SHOWN = 30;  // Under each topic; "Show 30 more" (app.js group-more) adds the rest.
const loads = new Map();  // file name -> 'loading', its data, or null when it could not be read.
const validGroups = (groups, ok) => Array.isArray(groups) && groups.every(g => Array.isArray(g) && typeof g[0] === 'string' && Array.isArray(g[1]) && g[1].every(ok));
export const validWeek = d => d?.format === 'texas-bill-week-v1' && isWeek(d.week)
  && validGroups(d.filed, r => typeof r === 'string') && validGroups(d.moved, r => Array.isArray(r) && r.length === 3 && r.every(x => typeof x === 'string'));
export const validWeeks = d => d?.format === 'texas-bill-weeks-v1' && Array.isArray(d.weeks);
function load(name, valid, views) {
  if (loads.has(name)) return loads.get(name);
  loads.set(name, 'loading');
  fetch(`./live/weeks/${name}.json`, {cache: 'no-cache', signal: timeoutSignal(15000)})
    .then(r => { if (r.status === 404) return undefined; if (!r.ok) throw httpError(r); return r.json(); })
    .then(d => { if (d !== undefined && !valid(d)) throw Error('Unrecognized week file'); loads.set(name, d === undefined ? 'missing' : d); })
    .catch(error => { loads.set(name, null); console.warn('Weekly pages unavailable', error.message); })
    .finally(() => { if (views.includes(state.view)) renderContent(); });
  return 'loading';
}
const head = (title, sub = '') => `<div class="section-head"><div><div class="section-overline">WEEK BY WEEK</div><h2>${esc(title)}</h2></div>${sub ? `<span class="subtitle">${esc(sub)}</span>` : ''}</div>`;
const plural = (n, one, many) => `${n.toLocaleString()} ${n === 1 ? one : many}`;
export const weekTitle = () => { const label = weekLabel(state.weekKey); return label ? `Texas bills, ${label}` : null; };

export function weekMarkup() {
  const key = state.weekKey, all = '<a class="text-link" href="/articles" data-view="articles">Articles and every week</a>';
  const none = text => `${head('No such week')}<div class="info-callout callout-warn" data-not-found>${text} See ${all}.</div>`;
  if (!isWeek(key)) return none('This address names no week. A week’s address is its Monday, such as /week/2027-01-11.');
  const d = load(key, validWeek, ['week']);
  if (d === 'missing') return none('No bill was filed or moved in this week.');
  if (d === 'loading') return `${head(weekLabel(key))}<p class="near-hint">Loading the week’s bills…</p>`;
  if (!d) return `${head(weekLabel(key))}<div class="info-callout callout-warn">This week’s bills could not be loaded right now. Try again later.</div>`;
  const byId = new Map(state.bills.map(b => [b.id, b]));
  const section = (kind, title, groups) => {
    if (!groups.length) return '';
    const part = ([topic, rows], i) => {
      const open = state.groupShow?.[`${key}-${kind}-${i}`], limit = open || SHOWN;
      const row = r => {
        const [id, text, day] = Array.isArray(r) ? r : [r];
        const bill = byId.get(id);
        // Moved bills say what happened, in the action's own words.
        return bill ? nearRow({bill, notes: text ? [`${text}, ${shortDate(day)}`] : []}) : `<p class="near-hint"><a class="text-link" href="${esc(billHref(id))}">${esc(id)}</a></p>`;
      };
      return `<h4>${esc(topic)} <span class="near-count">${rows.length}</span></h4><div class="near-rows">${rows.slice(0, limit).map(row).join('')}</div>${rows.length > limit ? `<button class="outline-button" data-group-more="${esc(`${key}-${kind}-${i}`)}">Show 30 more · showing ${limit} of ${rows.length}</button>` : ''}`;
    };
    return `<section class="near-group week-${kind}"><h3>${title} <span class="near-count">${groups.reduce((n, g) => n + g[1].length, 0).toLocaleString()}</span></h3>${groups.map(part).join('')}</section>`;
  };
  const nav = [d.previous && isWeek(d.previous) ? `<a class="text-link" href="${esc(weekPath(d.previous))}">← The week before</a>` : '',
    d.next && isWeek(d.next) ? `<a class="text-link" href="${esc(weekPath(d.next))}">The week after →</a>` : '', all].filter(Boolean).join(' · ');
  return `${head(weekLabel(key), d.open ? 'So far this week' : '90th Legislature')}<p class="near-hint">${plural(d.filed_count || 0, 'bill was', 'bills were')} filed${d.moved_count ? ` and ${d.moved_count.toLocaleString()} moved forward` : ''} ${d.open ? 'so far this week' : 'this week'}, from the official record. Topics come from Luna’s reviews where a bill has one (Luna is an AI model and can be wrong) and from caption rules otherwise.</p>
    ${section('moved', 'Moved forward', d.moved)}${section('filed', 'Filed', d.filed)}<p class="near-hint">${nav}</p>`;
}

// The Articles page's list of weeks, newest first; empty until the list is here, or when there is none.
export function weekListMarkup() {
  const d = load('index', validWeeks, ['articles']);
  if (!d || typeof d !== 'object') return '';
  const rows = d.weeks.filter(w => Array.isArray(w) && isWeek(w[0]));
  if (!rows.length) return '';
  return `<section class="near-group week-list" aria-label="Week by week"><h3>Week by week <span class="near-count">${rows.length}</span></h3><p class="near-hint">Every bill filed and every bill that moved, one page for each week.</p><ul class="article-list">${rows.map(([week, , filed, moved]) => `<li class="article-row"><a class="article-row-title" href="${esc(weekPath(week))}">${esc(weekLabel(week))}</a><small>${plural(Number(filed) || 0, 'bill', 'bills')} filed${Number(moved) ? ` · ${Number(moved).toLocaleString()} moved forward` : ''}</small></li>`).join('')}</ul></section>`;
}
