// Articles: the list (/articles), one article (/articles/<slug>) and the "Articles" block on bill and member pages.
// An article's body (src/articles/<slug>.md) is fetched when its page opens and kept for the rest of the visit.
import {state} from '../../core/state.js';
import {esc} from '../../core/dom.js';
import {dateText} from '../../core/format.js';
import {timeoutSignal, httpError} from '../../core/net.js';
import {renderContent} from '../../core/router.js';
import {buildUrl} from '../../prefs.js';
import {billHref} from '../../core/links.js';
import {weekListMarkup} from '../week/view.js';
import {publishedArticles, articleBySlug, renderArticle, writtenByAi} from './model.js';

export const articleHref = slug => buildUrl('article', {}, {article: slug});

const bodies = new Map();  // slug -> rendered HTML, or null when the body could not be loaded.
const loading = new Set();
function loadBody(slug) {
  if (bodies.has(slug) || loading.has(slug)) return;
  loading.add(slug);
  fetch(new URL(`../../articles/${slug}.md`, import.meta.url), {cache: 'no-cache', signal: timeoutSignal(15000)})
    .then(r => { if (!r.ok) throw httpError(r); return r.text(); })
    .then(text => bodies.set(slug, renderArticle(text)))
    .catch(error => { bodies.set(slug, null); console.warn('Article unavailable', error.message); })
    .finally(() => { loading.delete(slug); if (state.view === 'article' && state.articleSlug === slug) renderContent(); });
}

// The headline of the article on screen, or null when the address names no article.
export const articleTitle = () => articleBySlug(state.articleSlug)?.title || null;
export const currentArticle = () => articleBySlug(state.articleSlug);

const billNumber = id => state.bills.find(b => b.id === id)?.number || id.replace(/^([A-Z]+)(\d+)$/, '$1 $2');
const billLinks = a => a.bills.map(id => `<a class="text-link" href="${esc(billHref(id))}">${esc(billNumber(id))}</a>`).join(', ');
const tagLine = a => a.tags?.length ? `<div class="drawer-pills">${a.tags.map(t => `<span class="tag">${esc(t)}</span>`).join('')}</div>` : '';

const aiBadge = a => writtenByAi(a) ? ' <span class="ai-badge" title="Written by an AI model; not official.">AI</span>' : '';
const aiNote = a => writtenByAi(a) ? '<p class="article-ai"><span class="ai-badge">AI</span> This article was written by an AI model. It is not official and can contain mistakes, so check the bill’s own text before relying on it.</p>' : '';

// One article as a row: headline, date and the bills it covers.
function articleRow(a) {
  return `<li class="article-row"><a class="article-row-title" href="${esc(articleHref(a.slug))}">${esc(a.title)}</a>${aiBadge(a)}<small>${esc(dateText(a.date))} · ${billLinks(a)}</small><p>${esc(a.summary)}</p></li>`;
}

// The block a bill or member page shows when articles cover it; empty when none do.
export function articleLinks(list, heading = 'Articles') {
  if (!list?.length) return '';
  return `<section class="drawer-section article-links" aria-label="${esc(heading)}"><h3>${esc(heading)}</h3><ul class="article-list">${list.map(articleRow).join('')}</ul></section>`;
}

export function articlesMarkup() {
  const list = publishedArticles();
  return `<div class="section-head"><div><div class="section-overline">ARTICLES</div><h2>${list.length} ${list.length === 1 ? 'article' : 'articles'}</h2></div><span class="subtitle">90th Legislature</span></div>
    ${list.length ? `<ul class="article-list">${list.map(articleRow).join('')}</ul>` : '<p class="review-empty">No articles yet.</p>'}${weekListMarkup()}`;
}

export function articleMarkup() {
  const a = currentArticle();
  if (!a) return `<div class="info-callout callout-warn" data-not-found>There is no article at this address. <a class="text-link" href="/articles" data-view="articles">See every article</a>.</div>`;
  if (!bodies.has(a.slug)) loadBody(a.slug);
  const body = bodies.get(a.slug);
  const text = body === undefined ? '<p class="near-hint">Loading…</p>'
    : body === null ? '<div class="info-callout callout-warn">This article could not be loaded right now. Try again later.</div>' : body;
  return `<article class="article-page"><p class="article-meta"><small>${esc(dateText(a.date))} · About ${billLinks(a)}</small></p>${aiNote(a)}${tagLine(a)}<p class="article-summary">${esc(a.summary)}</p><div class="article-body">${text}</div>
    <p class="article-foot"><a class="text-link" href="/articles" data-view="articles">← Every article</a></p></article>`;
}
