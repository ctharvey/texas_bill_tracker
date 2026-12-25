// Articles (src/articles/): which ones cover a bill or a member, and the small Markdown subset their bodies use.
// Pure apart from the article list, so the node tests can import this file directly.
import {ARTICLES} from '../../articles/index.js';
import {billsByMember} from '../../geo.js';
import {esc} from '../../core/dom.js';

export const ARTICLE_SLUG = /^[a-z0-9][a-z0-9-]{0,79}$/;
const BILL_ID = /^(HB|SB|HJR|SJR|HCR|SCR|HR|SR)[1-9]\d{0,4}$/;
const MEMBER_CODE = /^A\d{3,5}$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;

// The problems with one list entry, as sentences; none means it can be published.
export function articleProblems(a) {
  const out = [];
  if (!ARTICLE_SLUG.test(a?.slug || '')) out.push('slug must be lower case letters, digits and hyphens');
  if (!String(a?.title || '').trim()) out.push('title is missing');
  if (!DAY.test(a?.date || '') || Number.isNaN(Date.parse(`${a.date}T12:00:00Z`))) out.push('date must be YYYY-MM-DD');
  if (!String(a?.summary || '').trim()) out.push('summary is missing');
  if (!Array.isArray(a?.bills) || !a.bills.length || !a.bills.every(id => BILL_ID.test(id))) out.push('bills must list bill IDs such as HB1285');
  if (a?.members !== undefined && !(Array.isArray(a.members) && a.members.every(c => MEMBER_CODE.test(c)))) out.push('members must list member codes such as A4965');
  if (a?.tags !== undefined && !(Array.isArray(a.tags) && a.tags.every(t => typeof t === 'string' && t.trim()))) out.push('tags must be words');
  if (a?.ai !== undefined && typeof a.ai !== 'boolean') out.push('ai must be true or false');
  return out;
}

// Marked as written by AI unless the entry says a person wrote it (ai: false), so the mark is never missed.
export const writtenByAi = a => a?.ai !== false;

// Newest first; entries with problems are left out, so one bad entry never breaks the bill and member pages.
export const publishedArticles = (list = ARTICLES) => list.filter(a => !articleProblems(a).length)
  .sort((x, y) => y.date.localeCompare(x.date) || x.title.localeCompare(y.title));

export const articleBySlug = (slug, list = ARTICLES) => publishedArticles(list).find(a => a.slug === slug) || null;

export const articlesForBill = (id, list = ARTICLES) => publishedArticles(list).filter(a => a.bills.includes(id));

// The articles on a member's page: those covering a bill the member authors, coauthors, sponsors or cosponsors, and
// those that name the member.
export function articlesForMember(member, bills, list = ARTICLES) {
  if (!member?.code) return [];
  const theirs = new Set(billsByMember(bills || [], member).map(({bill}) => bill.id));
  return publishedArticles(list).filter(a => (a.members || []).includes(member.code) || a.bills.some(id => theirs.has(id)));
}

// A link in an article: a path on this site ("/bill/HB1285") opens in place; an https address opens in a new tab.
// Anything else (javascript:, protocol-relative //host, http) is shown as plain text.
function link(text, href) {
  if (/^\/(?!\/)[A-Za-z0-9/_.~%#?=&-]*$/.test(href)) return `<a class="text-link" href="${esc(href)}">${text}</a>`;
  if (/^https:\/\/[^\s"'<>]+$/.test(href)) return `<a class="text-link" href="${esc(href)}" target="_blank" rel="noopener noreferrer">${text} ↗</a>`;
  return text;
}

// One line's inline marks: [text](href), **bold** and *italic*. Text is escaped first, so nothing in it becomes markup.
// Links are taken out of the line first: an asterisk in an address must not turn into a tag inside its href.
const marks = s => s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>').replace(/(^|[^*])\*([^*\s][^*]*)\*/g, '$1<em>$2</em>');
export function inline(text) {
  const links = [];
  const held = esc(text).replace(/\[([^\]]+)\]\(([^)\s]+)\)/g,
    (_, label, href) => `\u0000${links.push(link(marks(label), href.replace(/&amp;/g, '&'))) - 1}\u0000`);
  return marks(held).replace(/\u0000(\d+)\u0000/g, (_, i) => links[i] ?? '');
}

// An article body: "## " and "### " headings, "- " bullet lists and paragraphs separated by blank lines. Headings sit
// one level under the page's own title.
export function renderArticle(markdown) {
  const out = [];
  let para = [], items = [];
  const flush = () => {
    if (para.length) out.push(`<p>${inline(para.join(' '))}</p>`);
    if (items.length) out.push(`<ul>${items.map(i => `<li>${inline(i)}</li>`).join('')}</ul>`);
    para = []; items = [];
  };
  for (const raw of String(markdown || '').replace(/\r\n?/g, '\n').split('\n')) {
    const line = raw.trim();
    let m;
    if (!line) flush();
    else if ((m = /^(#{2,3})\s+(.+)$/.exec(line))) { flush(); out.push(`<h${m[1].length + 1}>${inline(m[2])}</h${m[1].length + 1}>`); }
    else if ((m = /^[-*]\s+(.+)$/.exec(line))) { if (para.length) flush(); items.push(m[1]); }
    else { if (items.length) flush(); para.push(line); }
  }
  flush();
  return out.join('');
}
