// The /priority-bills page: the leadership priority lists of the session this site tracks, and of the last session for
// reference. The lists themselves are hand-edited data (lists.js); this file only draws them. A bill of the tracked
// session links to its page here once it is in the snapshot; a past session's bill links to its official history.
import {state} from '../../core/state.js';
import {esc} from '../../core/dom.js';
import {dateText} from '../../core/format.js';
import {billHref} from '../../core/links.js';
import {todayDay} from '../../core/labels.js';
import {LIST_KINDS, LIST_INFO, PRIORITY_SESSIONS} from './lists.js';

const number = id => String(id).replace(/^([A-Z]+)(\d+)$/, '$1 $2');
const filed = id => state.bills.some(b => b.id === id);
const historyUrl = (session, id) => `https://capitol.texas.gov/BillLookup/History.aspx?LegSess=${session}&Bill=${encodeURIComponent(id)}`;
const external = (url, text) => `<a class="text-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${text}</a>`;

// One item: the bill number (linked when there is a page for it) beside the announcement's own words.
function itemMarkup(item, session, current) {
  if (!item.bill) return `<li>${esc(item.label)}</li>`;
  const label = esc(number(item.bill));
  const bill = !current ? external(historyUrl(session.session, item.bill), label)
    : filed(item.bill) ? `<a class="text-link" href="${esc(billHref(item.bill))}">${label}</a>` : label;
  const waiting = current && !filed(item.bill) ? ' <small>(not filed yet)</small>' : '';
  return `<li class="priority-bill"><strong>${bill}</strong><span>${esc(item.label)}${waiting}</span></li>`;
}

const sourcesMarkup = sources => `<div class="priority-sources"><span>${sources.length > 1 ? 'Sources' : 'Source'}</span><ul>${sources.map(s =>
  `<li>${external(s.url, esc(s.title))} (${esc(dateText(s.date))})</li>`).join('')}</ul></div>`;

// Bills carry their own number, so only a list of subjects is counted by the browser.
function itemsMarkup(list, session, current) {
  const numbered = list.items.some(i => i.bill);
  return `<ol class="priority-items${numbered ? ' priority-bills' : ''}"${numbered ? ' role="list"' : ''}>${list.items.map(i => itemMarkup(i, session, current)).join('')}</ol>`;
}

// What each list is gets explained once, under the tracked session. While none is announced the callout above says so,
// so the "Not yet announced" label appears only once some lists are out and others are not.
function listMarkup(kind, list, session, current, waiting) {
  const info = LIST_INFO[kind];
  const announced = Boolean(list?.announced && list.items.length);
  const status = announced ? `Announced ${esc(dateText(list.announced))}` : waiting ? '' : 'Not yet announced';
  const about = current ? `<p>${esc(info.about)}</p>` : '';
  const body = announced ? itemsMarkup(list, session, current) + sourcesMarkup(list.sources) : `<p>${esc(info.timing)}</p>`;
  return `<article class="priority-list" data-list="${kind}" data-announced="${announced}"><header><h3>${esc(info.name)}</h3>${status ? `<span class="priority-status">${status}</span>` : ''}</header>${about}${body}</article>`;
}

// Why SB 1 or HB 1 may not have a page yet: the lowest numbers are often held for leadership priorities.
function lowNumbersMarkup() {
  const line = id => filed(id) ? `<a class="text-link" href="${esc(billHref(id))}">${number(id)}</a> is filed` : `${number(id)} is not filed yet`;
  return `<div class="info-callout priority-note"><strong>Why isn’t SB 1 or HB 1 here yet?</strong> The lowest bill numbers are often held back for leadership priorities and filed once those are named, so they can appear well after other bills. Right now ${line('SB1')} and ${line('HB1')}.</div>`;
}

export function priorityMarkup() {
  const [current, ...past] = PRIORITY_SESSIONS;
  const waiting = LIST_KINDS.every(k => !current.lists[k]?.announced);
  const intro = waiting
    ? `<div class="info-callout callout-warn" data-priority-state="not-announced"><strong>The ${esc(String(current.year))} lists have not been announced yet.</strong> The ${esc(current.name)} ${todayDay() < current.opens ? 'opens' : 'opened'} on ${esc(dateText(current.opens))}. Each list is added here when it is announced, with a link to the official announcement, and each bill links to its page once it is filed.</div>`
    : '';
  const lists = session => `<div class="priority-lists">${LIST_KINDS.filter(k => session.lists[k] !== null)
    .map(k => listMarkup(k, session.lists[k], session, session === current, waiting)).join('')}</div>`;
  const earlier = past.map(s => `<div class="section-head priority-past"><div><div class="section-overline">LAST SESSION</div><h2>${esc(s.name)} · ${esc(String(s.year))}</h2></div><span class="subtitle">For reference. Bill numbers link to the official history.</span></div>${lists(s)}`).join('');
  return `<div class="section-head"><div><div class="section-overline">LEADERSHIP PRIORITIES</div><h2>${esc(current.name)} · ${esc(String(current.year))}</h2></div></div>${intro}${lists(current)}${lowNumbersMarkup()}${earlier}`;
}
