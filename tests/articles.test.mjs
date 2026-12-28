// Articles (src/articles/): every listed article has a body and every body is listed, links in bodies go somewhere
// real, the Markdown subset escapes what it does not understand, and bill and member pages find the right articles.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync, readdirSync} from 'node:fs';
import {ARTICLES} from '../src/articles/index.js';
import {articleProblems, publishedArticles, articleBySlug, articlesForBill, articlesForMember, renderArticle, inline, writtenByAi} from '../src/features/articles/model.js';
import {articleLinks, articleMarkup} from '../src/features/articles/view.js';
import {state} from '../src/core/state.js';
import {pageMeta, routeForView} from '../src/core/routes.js';
import {articleHead} from '../src/core/head.js';
import {isAppPath} from '../src/prefs.js';

const DIR = new URL('../src/articles/', import.meta.url);
const body = slug => readFileSync(new URL(`${slug}.md`, DIR), 'utf8');
const roster = JSON.parse(readFileSync(new URL('../data/members.json', import.meta.url), 'utf8'));
const codes = new Set(Object.values(roster.members).map(m => m.code));

test('every article is valid, has a unique slug and its own body, and every body is listed', () => {
  assert.ok(ARTICLES.length > 0);
  for (const a of ARTICLES) assert.deepEqual(articleProblems(a), [], a.slug);
  const slugs = ARTICLES.map(a => a.slug);
  assert.equal(new Set(slugs).size, slugs.length);
  const files = readdirSync(DIR).filter(name => name.endsWith('.md')).map(name => name.slice(0, -3));
  assert.deepEqual([...files].sort(), [...slugs].sort());
  for (const a of ARTICLES) {
    assert.ok(body(a.slug).trim().length > 200, a.slug);
    assert.ok(a.title.length <= 100 && a.summary.length <= 300, a.slug);
    for (const code of a.members || []) assert.ok(codes.has(code), `${a.slug}: ${code}`);
  }
});

test("links in article bodies are the site's own pages or https addresses, and member links name a real member", () => {
  for (const a of ARTICLES) {
    for (const [, href] of body(a.slug).matchAll(/\]\(([^)\s]+)\)/g)) {
      if (href.startsWith('https://')) continue;
      assert.ok(isAppPath(href.split(/[?#]/)[0]), `${a.slug}: ${href}`);
      const member = /^\/member\/(A\d{3,5})/.exec(href);
      if (member) assert.ok(codes.has(member[1]), `${a.slug}: ${href}`);
      const bill = /^\/bill\/(\w+)/.exec(href);
      if (bill) assert.ok(a.bills.includes(bill[1]), `${a.slug} links ${bill[1]} but does not list it in bills`);
    }
  }
});

test('an entry with a problem is left out, and the list is newest first', () => {
  const list = [
    {slug: 'old', title: 'Old', date: '2026-01-01', summary: 'S', bills: ['HB1']},
    {slug: 'new', title: 'New', date: '2026-12-01', summary: 'S', bills: ['SB2'], members: ['A1234']},
    {slug: 'Bad Slug', title: 'X', date: '2026-12-02', summary: 'S', bills: ['HB1']},
    {slug: 'no-bills', title: 'X', date: '2026-12-02', summary: 'S', bills: []},
    {slug: 'bad-date', title: 'X', date: 'Dec 2', summary: 'S', bills: ['HB1']},
    {slug: 'bad-member', title: 'X', date: '2026-12-02', summary: 'S', bills: ['HB1'], members: ['Ochoa']},
  ];
  assert.deepEqual(publishedArticles(list).map(a => a.slug), ['new', 'old']);
  assert.equal(articleBySlug('bad-date', list), null);
  assert.deepEqual(articlesForBill('HB1', list).map(a => a.slug), ['old']);
  assert.deepEqual(articlesForBill('HB2', list), []);
});

test("a member's page lists articles on bills they author, coauthor, sponsor or cosponsor, and articles naming them", () => {
  const list = [
    {slug: 'authored', title: 'A', date: '2026-12-03', summary: 'S', bills: ['HB1']},
    {slug: 'sponsored', title: 'B', date: '2026-12-02', summary: 'S', bills: ['SB2']},
    {slug: 'named', title: 'C', date: '2026-12-01', summary: 'S', bills: ['HB9'], members: ['A1000']},
    {slug: 'other', title: 'D', date: '2026-11-30', summary: 'S', bills: ['HB3']},
  ];
  const me = {code: 'A1000', chamber: 'house'}, senator = {code: 'A1000', chamber: 'senate'};
  const bills = [
    {id: 'HB1', people: {authors: [{member: me}]}},
    {id: 'SB2', people: {cosponsors: [{member: me}]}},
    {id: 'HB3', people: {authors: [{member: {code: 'A2000', chamber: 'house'}}]}},
  ];
  assert.deepEqual(articlesForMember(me, bills, list).map(a => a.slug), ['authored', 'sponsored', 'named']);
  // A same-code entry of the other chamber is not the member's bill (geo.billsByMember), but an article naming the code is.
  assert.deepEqual(articlesForMember(senator, bills, list).map(a => a.slug), ['named']);
  assert.deepEqual(articlesForMember(null, bills, list), []);
});

test('the HB 1285 article is on its bill and on its author', () => {
  assert.deepEqual(articlesForBill('HB1285').map(a => a.slug), ['hb1285-flood-disclosures-home-sales']);
  const ochoa = {code: 'A4965', chamber: 'house'};
  const bills = [{id: 'HB1285', people: {authors: [{member: ochoa}]}}];
  assert.deepEqual(articlesForMember(ochoa, bills).map(a => a.slug), ['hb1285-flood-disclosures-home-sales']);
});

test('the Markdown subset: headings, lists, paragraphs and links; anything else stays text', () => {
  assert.equal(renderArticle('One\ntwo.\n\n## Head\n- a\n- **b**\n\nThree *it*.'),
    '<p>One two.</p><h3>Head</h3><ul><li>a</li><li><strong>b</strong></li></ul><p>Three <em>it</em>.</p>');
  assert.equal(renderArticle('### Sub'), '<h4>Sub</h4>');
  assert.equal(inline('[HB 5](/bill/HB5)'), '<a class="text-link" href="/bill/HB5">HB 5</a>');
  assert.equal(inline('[TLO](https://capitol.texas.gov/x?a=1&b=2)'),
    '<a class="text-link" href="https://capitol.texas.gov/x?a=1&amp;b=2" target="_blank" rel="noopener noreferrer">TLO ↗</a>');
  // Asterisks in an address stay in the address; marks inside and around a link still work.
  assert.equal(inline('[a](https://x.org/*b*c) *d*'), '<a class="text-link" href="https://x.org/*b*c" target="_blank" rel="noopener noreferrer">a ↗</a> <em>d</em>');
  assert.equal(inline('**[HB *5*](/bill/HB5)**'), '<strong><a class="text-link" href="/bill/HB5">HB <em>5</em></a></strong>');
  assert.doesNotMatch(inline('[x](javascript:alert(1))'), /<a/);
  for (const bad of ['javascript:void0', '//evil.example/x', 'http://plain.example', 'data:text/html,x'])
    assert.equal(inline(`[x](${bad})`), 'x', bad);
  const hostile = renderArticle('<script>alert(1)</script> "q" & <b onclick=x>');
  assert.doesNotMatch(hostile, /<script|<b |onclick=x>/);
  assert.match(hostile, /&lt;script&gt;/);
  assert.equal(renderArticle(''), '');
});

test('articles have their own routes, title and description; an unknown slug is marked not found', async () => {
  assert.equal(routeForView('articles').path, '/articles');
  assert.equal(pageMeta('article', '/articles/hb1285-flood-disclosures-home-sales').canonical, 'https://billatlas.org/articles/hb1285-flood-disclosures-home-sales');
  assert.equal(pageMeta('article', '/articles/zzz', false, true).robots, 'noindex, follow');
  const a = articleBySlug('hb1285-flood-disclosures-home-sales');
  const head = articleHead(a.title, a.summary);
  assert.equal(head.title, a.title);
  assert.equal(head.description, a.summary);
  const {articleMarkup, articlesMarkup, articleLinks} = await import('../src/features/articles/view.js');
  Object.assign(state, {bills: [], articleSlug: 'zzz'});
  assert.match(articleMarkup(), /\sdata-not-found[\s>]/);
  assert.match(articlesMarkup(), /\/articles\/hb1285-flood-disclosures-home-sales/);
  assert.equal(articleLinks([]), '');
  assert.match(articleLinks(articlesForBill('HB1285'), 'Articles about this bill'), /<h3>Articles about this bill<\/h3>.*href="\/articles\/hb1285-flood-disclosures-home-sales"/);
});

test('an article is marked as written by AI, in lists and on its page, unless its entry says a person wrote it', () => {
  const a = ARTICLES[0], person = {...a, ai: false};
  assert.ok(writtenByAi(a) && writtenByAi({...a, ai: true}) && !writtenByAi(person));
  assert.deepEqual(articleProblems(person), []);
  assert.deepEqual(articleProblems({...a, ai: 'no'}), ['ai must be true or false']);
  assert.match(articleLinks([a]), /class="ai-badge"/);
  assert.doesNotMatch(articleLinks([person]), /ai-badge/);
  const before = state.articleSlug, fetched = globalThis.fetch;
  globalThis.fetch = async () => ({ok: true, text: async () => 'Body.'});
  try { state.articleSlug = a.slug; assert.match(articleMarkup(), /This article was written by an AI model\./); }
  finally { state.articleSlug = before; globalThis.fetch = fetched; }
});

test('the agent build lists every article with its drawn body; one it cannot read is left out', async () => {
  const {articlePages} = await import('../scripts/build_agent.mjs');
  const pages = articlePages(), a = pages.find(p => p.slug === 'hb1285-flood-disclosures-home-sales');
  assert.equal(pages.length, publishedArticles().length);
  assert.equal(a.ai, true);
  assert.deepEqual(a.bills, ['HB1285']);
  assert.match(a.html, /^<p>.*<h3>/s);
  const warn = console.warn; console.warn = () => {};
  try { assert.deepEqual(articlePages(() => { throw Error('gone'); }), []); } finally { console.warn = warn; }
});
