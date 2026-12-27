// Issue guides (/guide/<slug>): the issue's bills grouped by what they would do. Reads only state and its guide, with no
// DOM, so the static build draws the same body as the app.
import {state} from '../../core/state.js';
import {esc} from '../../core/dom.js';
import {dateText} from '../../core/format.js';
import {billHref} from '../../core/links.js';
import {buildUrl} from '../../prefs.js';
import {topicSlug} from '../../core/routes.js';
import {POLICY_AREAS, lastActionInfo, memberNames} from '../../taxonomy.js';
import {guideBySlug, guideBills, guideWrittenByAi} from './model.js';

export const guideHref = slug => buildUrl('guide', {}, {guide: slug});

export const currentGuide = () => guideBySlug(state.guideSlug);

export const guideTitle = (guide = currentGuide()) => guide?.title || 'Guide not found.';

export const guideLinks = list => (Array.isArray(list) ? list : [])
  .map(g => `<a class="text-link" href="${esc(guideHref(g.slug))}">${esc(g.title)}</a>`);

const NOT_FOUND = '<div class="info-callout callout-warn" data-not-found>There is no guide at this address. <a class="text-link" href="/explorer" data-view="all">Open the Bill explorer</a>.</div>';

const AI_NOTE = '<p class="article-ai"><span class="ai-badge">AI</span> The groups and descriptions on this page were written by an AI model from each bill’s text. They are not official and can contain mistakes, so check the bill’s own text before relying on them.</p>';

const GITHUB_ISSUES = 'https://github.com/ctharvey/texas_bill_tracker/issues';

// "HB167" -> "HB 167", as the articles view writes a bill number it has no record for.
const billNumber = id => String(id).replace(/^([A-Z]+)(\d+)$/, '$1 $2');

// The policy area's own name for a topic slug, falling back to the slug itself.
const areaName = slug => POLICY_AREAS.find(area => topicSlug(area.name) === slug)?.name || slug;

// "Huffman and 22 others": a jointly authored bill can carry two dozen names, and the bill page lists them all.
function authorText(author) {
  const names = memberNames(author);
  return names.length < 3 ? names.join(' and ') : `${names[0]} and ${names.length - 1} others`;
}

// One bill's line: number, author, last action label and date, middle-dot separated; a bill outside the snapshot says so.
function billLine(id) {
  const b = state.bills.find(bill => bill.id === id);
  if (!b) return `<p class="guide-bill">${esc(billNumber(id))} (no current record)</p>`;
  const last = lastActionInfo(b), author = authorText(b.author);
  const parts = [
    `<a class="text-link" href="${esc(billHref(id))}">${esc(b.number || billNumber(id))}</a>`,
    author ? `by ${esc(author)}` : '',
    `${esc(last.label)}${last.date ? ` · ${esc(dateText(last.date))}` : ''}`,
  ].filter(Boolean);
  return `<p class="guide-bill">${parts.join(' · ')}</p>`;
}

function entryHtml(entry) {
  const lines = (Array.isArray(entry.bills) ? entry.bills : []).map(billLine).join('');
  return `<li>${lines}<p class="guide-says">${esc(entry.says)}</p></li>`;
}

function topicLine(guide) {
  const href = buildUrl('topic', {}, {topic: guide.topic});
  return `<p class="guide-topic">Topic: <a class="text-link" href="${esc(href)}">${esc(areaName(guide.topic))}</a></p>`;
}

// What the page covers, how fresh it is, and the bills left off on purpose.
function callout(guide) {
  const sentences = [
    `This page lists the bills the Texas Legislature files under the subject "${esc(guide.subject)}" as of ${esc(dateText(guide.reviewed))}.`,
    `Each description covers the bill as filed and was last checked that day; a bill can change after that.`,
    'The status beside each bill comes from the latest official data.',
  ];
  for (const entry of Array.isArray(guide.excluded) ? guide.excluded : [])
    sentences.push(`${esc(billNumber(entry.bill))} is left off: ${esc(entry.reason)}`);
  return `<div class="info-callout">${sentences.join(' ')}</div>`;
}

function groupHtml(group) {
  const entries = (Array.isArray(group.entries) ? group.entries : []).map(entryHtml).join('');
  return `<section class="guide-group"><h2>${esc(group.title)}</h2><p>${esc(group.about)}</p><ul class="guide-list">${entries}</ul></section>`;
}

function footHtml(guide) {
  const href = esc(buildUrl('topic', {}, {topic: guide.topic}));
  return `<p class="guide-foot">${guideBills(guide).length} bills listed. Missing one, or see a mistake? <a class="text-link" href="${GITHUB_ISSUES}" target="_blank" rel="noopener noreferrer">Tell us on GitHub</a>. <a class="text-link" href="${href}">See the topic page</a>.</p>`;
}

export function guideMarkup(guide = currentGuide()) {
  if (!guide) return NOT_FOUND;
  const groups = (Array.isArray(guide.groups) ? guide.groups : []).map(groupHtml).join('');
  return `${topicLine(guide)}${guideWrittenByAi(guide) ? AI_NOTE : ''}${callout(guide)}${groups}${footHtml(guide)}`;
}
