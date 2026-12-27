// Issue guides (src/guides/): every listed guide is valid, each kind of problem is reported, and the guide, bill and
// topic pages find the right guides and the bills still left off a guide.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {GUIDES} from '../src/guides/index.js';
import {guideProblems, guideWrittenByAi, publishedGuides, guideBySlug, guideBills, guidesForBill, guidesForTopic, unlistedBills} from '../src/features/guides/model.js';
import {POLICY_AREAS} from '../src/taxonomy.js';
import {topicSlug} from '../src/core/routes.js';
import {state} from '../src/core/state.js';
import {guideHref, currentGuide, guideTitle, guideMarkup, guideLinks} from '../src/features/guides/view.js';
import {parseLocation, buildUrl} from '../src/prefs.js';
import {parseStaticView, staticMatches} from '../src/core/static_page.js';
import {esc} from '../src/core/dom.js';
import {topicMarkup, agencyMarkup} from '../src/features/groups/view.js';

// A clean guide to change one field at a time, so each problem is checked on its own.
const good = () => ({
  slug: 'data-centers',
  title: 'Data center bills',
  summary: 'What the data center bills would do.',
  subject: 'Data Centers',
  topic: 'data-centers',
  reviewed: '2026-12-26',
  groups: [
    {title: 'Sales tax', about: 'Tax bills.', entries: [{bills: ['HB167', 'SB293'], says: 'Would repeal the exemption.'}]},
    {title: 'Water', about: 'Water bills.', entries: [{bills: ['HB529'], says: 'Would report water use.'}]},
  ],
  excluded: [{bill: 'HB702', reason: 'Not a data center bill.'}],
});

test('every guide in the real list is valid, lists each bill once, and names a real policy area', () => {
  assert.ok(GUIDES.length > 0);
  for (const g of GUIDES) {
    assert.deepEqual(guideProblems(g), [], g.slug);
    const bills = guideBills(g);
    assert.ok(bills.length > 0, g.slug);
    assert.equal(new Set(bills).size, bills.length, g.slug);
  }
  const topics = new Set(POLICY_AREAS.map(area => topicSlug(area.name)));
  for (const g of GUIDES) assert.ok(topics.has(g.topic), `${g.slug}: ${g.topic}`);
});

test('every line in the real guides says what a bill would do', () => {
  for (const g of GUIDES) for (const group of g.groups) for (const entry of group.entries)
    assert.ok(entry.says.startsWith('Would '), `${g.slug}: ${entry.says}`);
});

test('every kind of problem is reported, one counterexample at a time', () => {
  const cases = [
    [{slug: 'Bad Slug'}, 'slug must be lower case letters, digits and hyphens'],
    [{title: '  '}, 'title is missing'],
    [{summary: ''}, 'summary is missing'],
    [{subject: ''}, 'subject is missing'],
    [{topic: 'Data Centers'}, 'topic must be lower case letters, digits and hyphens'],
    [{reviewed: '2026-02-30'}, 'reviewed must be a real YYYY-MM-DD date'],
    [{reviewed: 'Dec 2'}, 'reviewed must be a real YYYY-MM-DD date'],
    [{groups: []}, 'groups must be a non-empty list'],
    [{groups: 'none'}, 'groups must be a non-empty list'],
    [{groups: [{...good().groups[0], title: ''}]}, 'group title is missing'],
    [{groups: [{...good().groups[0], about: ''}]}, 'group about is missing'],
    [{groups: [{...good().groups[0], entries: []}]}, 'group entries must be a non-empty list'],
    [{groups: [{...good().groups[0], entries: [{bills: [], says: 'Would x.'}]}]}, 'entry bills must list bill IDs such as HB1285'],
    [{groups: [{...good().groups[0], entries: [{bills: ['HB0'], says: 'Would x.'}]}]}, 'entry bills must list bill IDs such as HB1285'],
    [{groups: [{...good().groups[0], entries: [{bills: ['HB167'], says: ' '}]}]}, 'entry says is missing'],
    [{excluded: {bill: 'HB702', reason: 'x'}}, 'excluded must be a list of {bill, reason}'],
    [{excluded: [{bill: 'HB999'}]}, 'each excluded bill needs a bill ID and a reason'],
    [{excluded: [{bill: 'HB999', reason: 'Not a data center bill.'}]}, null],
    [{excluded: []}, null],
    [{excluded: [{bill: 'HB529', reason: 'Left off on purpose.'}]}, 'bill HB529 is both listed and excluded'],
    [{ai: 'no'}, 'ai must be true or false'],
    [{ai: false}, null],
  ];
  for (const [change, problem] of cases) {
    const found = guideProblems({...good(), ...change});
    assert.deepEqual(found, problem === null ? [] : [problem], JSON.stringify(change));
  }
});

test('a bill listed twice in one guide is reported, in one group or across two', () => {
  const twice = good();
  twice.groups[0].entries.push({bills: ['HB167'], says: 'Would repeat a bill.'});
  assert.deepEqual(guideProblems(twice), ['bill HB167 is listed more than once']);
  const across = good();
  across.groups[1].entries.push({bills: ['SB293'], says: 'Would repeat a bill in another group.'});
  assert.deepEqual(guideProblems(across), ['bill SB293 is listed more than once']);
});

test('garbage is reported as problems and never throws', () => {
  for (const bad of [null, undefined, 'nope', 7, [], {}]) {
    const found = guideProblems(bad);
    assert.ok(Array.isArray(found) && found.length > 0);
    assert.ok(found.every(p => typeof p === 'string'));
  }
  assert.ok(guideProblems({...good(), groups: [null]}).length > 0);
  assert.ok(guideProblems({...good(), groups: [{title: 'G', about: 'A', entries: [null]}]}).length > 0);
  assert.deepEqual(guideProblems({...good(), excluded: null}), ['excluded must be a list of {bill, reason}']);
});

test('guideBills lists the bills in page order', () => {
  assert.deepEqual(guideBills(good()), ['HB167', 'SB293', 'HB529']);
  assert.deepEqual(guideBills(null), []);
});

test('a guide is marked as written by AI unless its entry says a person wrote it', () => {
  assert.ok(guideWrittenByAi(good()));
  assert.ok(guideWrittenByAi({...good(), ai: true}));
  assert.equal(guideWrittenByAi({...good(), ai: false}), false);
  assert.ok(guideWrittenByAi({slug: 'x'}));
});

test('an entry with a problem is left out, and the others stay in list order', () => {
  const other = {...good(), slug: 'water', title: 'Water bills', topic: 'water',
    groups: [{title: 'Water', about: 'Water bills.', entries: [{bills: ['SB293'], says: 'Would share water data.'}]}], excluded: []};
  const list = [
    good(),
    {...good(), slug: 'Bad Slug'},
    other,
    {...good(), slug: 'no-groups', groups: []},
    {...good(), slug: 'bad-date', reviewed: '2026-02-30'},
  ];
  assert.deepEqual(publishedGuides(list).map(g => g.slug), ['data-centers', 'water']);
  assert.equal(guideBySlug('water', list), other);
  assert.equal(guideBySlug('no-groups', list), null);
  assert.equal(guideBySlug('Bad Slug', list), null);
  assert.equal(guideBySlug('nope', list), null);
});

test('guidesForBill finds the guides listing a bill, and guidesForTopic finds the guides on a topic', () => {
  const other = {...good(), slug: 'water', title: 'Water bills', topic: 'water',
    groups: [{title: 'Water', about: 'Water bills.', entries: [{bills: ['SB293'], says: 'Would share water data.'}]}], excluded: []};
  const list = [good(), other, {...good(), slug: 'Bad Slug'}];
  assert.deepEqual(guidesForBill('HB529', list).map(g => g.slug), ['data-centers']);
  assert.deepEqual(guidesForBill('SB293', list).map(g => g.slug), ['data-centers', 'water']);
  assert.deepEqual(guidesForBill('HB702', list), []);
  assert.deepEqual(guidesForBill('HB999', list), []);
  assert.deepEqual(guidesForTopic('water', list).map(g => g.slug), ['water']);
  assert.deepEqual(guidesForTopic('data-centers', list).map(g => g.slug), ['data-centers']);
  assert.deepEqual(guidesForTopic('energy', list), []);
});

test('the real guides are found by bill and by topic', () => {
  const g = GUIDES[0];
  for (const id of guideBills(g)) assert.ok(guidesForBill(id).includes(g), id);
  assert.deepEqual(guidesForTopic(g.topic), [g]);
  assert.equal(guideBySlug(g.slug), g);
});

test('unlistedBills names the bills that carry the subject but are neither listed nor excluded', () => {
  const g = good();
  const bills = [
    {id: 'HB167', subjects: ['Data Centers']},
    {id: 'HB702', subjects: ['Data Centers']},
    {id: 'HB900', subjects: ['Energy & utilities', 'Data Centers']},
    {id: 'HB901', subjects: null},
    {id: 'HB902', subjects: ['Data centers']},
    {id: 'HB903'},
    {id: 'SB293', subjects: ['Water']},
  ];
  assert.deepEqual(unlistedBills(g, bills), ['HB900']);
  assert.deepEqual(unlistedBills(g, []), []);
  assert.deepEqual(unlistedBills({subject: ''}, bills), []);
  assert.deepEqual(unlistedBills(g, [{id: 'HB1271', subjects: ['Data Centers']}, {id: 'HB1622', subjects: ['Data Centers']}]),
    ['HB1271', 'HB1622']);
});

// A bill record as state.bills holds it, with an author and a last action.
const bill = (id, number, extra = {}) => ({id, number, author: 'Smith', title: 'Relating to a test.', topics: [], agencies: [],
  last_action: '11/12/2026 H Referred to State Affairs', last_action_date: '2026-11-12', ...extra});

// Run fn with state.bills set to `bills`, then put the old list back.
function withBills(bills, fn) {
  const before = state.bills;
  state.bills = bills;
  try { return fn(); } finally { state.bills = before; }
}

test('the guide body links the bills in the snapshot, with author, status and date, and says when a bill is missing', () => {
  const g = {...good(), groups: [{title: 'Sales tax', about: 'Tax bills.', entries: [{bills: ['HB167', 'SB293'], says: 'Would repeal the exemption.'}]}]};
  const html = withBills([bill('HB167', 'HB 167')], () => guideMarkup(g));
  assert.match(html, /<a class="text-link" href="\/bill\/HB167">HB 167<\/a> · by Smith · Referred to committee · Nov 12, 2026/);
  assert.match(html, /<p class="guide-bill">SB 293 \(no current record\)<\/p>/);
  assert.doesNotMatch(html, /\/bill\/SB293/);
  assert.doesNotMatch(html, /SB 293[^<]*·/);
  assert.match(html, /Would repeal the exemption\./);
});

test('a bill with several authors names the first and counts the rest', () => {
  const g = {...good(), groups: [{title: 'Sales tax', about: 'Tax bills.', entries: [{bills: ['HB167'], says: 'Would repeal it.'}]}]};
  const line = author => withBills([bill('HB167', 'HB 167', {author})], () => guideMarkup(g));
  assert.match(line('Cook, David | King'), / · by Cook, David and King · /);
  assert.match(line('Huffman | Alvarado | Ashby'), / · by Huffman and 2 others · /);
});

test('the guide body links its topic page and each bill page, and escapes the guide list and bill records', () => {
  const g = {...good(), subject: 'Data <Centers>',
    groups: [{title: 'A & <b>B</b>', about: 'About <i>x</i>', entries: [{bills: ['HB167'], says: 'Would <script>alert(1)</script>.'}]}],
    excluded: [{bill: 'HB1', reason: '<b>left off</b>'}]};
  const html = withBills([bill('HB167', 'HB <167>', {author: '<b>Doe</b>'})], () => guideMarkup(g));
  assert.doesNotMatch(html, /<b>|<i>|<script>/);
  assert.match(html, /subject "Data &lt;Centers&gt;" as of /);
  assert.match(html, /&lt;b&gt;B&lt;\/b&gt;/);
  assert.match(html, /by &lt;b&gt;Doe&lt;\/b&gt;/);
  assert.match(html, /&lt;b&gt;left off&lt;\/b&gt;/);
  assert.match(html, /<a class="text-link" href="\/topic\/data-centers">Data centers<\/a>/);
});

test('the real guide lists each of its 30 bills once, with its review date, subject and AI note', () => {
  const g = GUIDES[0], ids = guideBills(g);
  assert.equal(ids.length, 30);
  const html = withBills([], () => guideMarkup(g));
  for (const id of ids) {
    const number = id.replace(/^([A-Z]+)(\d+)$/, '$1 $2');
    assert.equal(html.match(new RegExp(`\\b${number}\\b`, 'g'))?.length, 1, number);
  }
  assert.equal(html.match(/\(no current record\)/g).length, 30);
  assert.match(html, /as of Dec 26, 2026\./);
  assert.match(html, /files under the subject "Data Centers" as of /);
  assert.match(html, /<p class="article-ai"><span class="ai-badge">AI<\/span> The groups and descriptions on this page were written by an AI model/);
  assert.match(html, /30 bills listed\./);
  assert.match(html, /<a class="text-link" href="\/topic\/data-centers">See the topic page<\/a>/);
});

test('a guide a person wrote carries no AI note', () => {
  const html = withBills([], () => guideMarkup({...GUIDES[0], ai: false}));
  assert.doesNotMatch(html, /ai-badge|article-ai|written by an AI model/);
});

test('the callout names each bill left off the guide and why', () => {
  const html = withBills([], () => guideMarkup(good()));
  assert.match(html, /HB 702 is left off: Not a data center bill\./);
  const none = withBills([], () => guideMarkup({...good(), excluded: undefined}));
  assert.doesNotMatch(none, /is left off/);
});

test('currentGuide and guideTitle read the guide at state.guideSlug', () => {
  const before = state.guideSlug;
  try {
    state.guideSlug = 'data-centers';
    assert.equal(currentGuide(), GUIDES[0]);
    assert.equal(guideTitle(), GUIDES[0].title);
    assert.equal(guideTitle(good()), 'Data center bills');
    state.guideSlug = 'nope';
    assert.equal(currentGuide(), null);
    assert.equal(guideTitle(), 'Guide not found.');
  } finally { state.guideSlug = before; }
});

test('an unknown guide slug is marked not found', () => {
  const before = state.guideSlug;
  try {
    state.guideSlug = 'nope';
    const html = guideMarkup();
    assert.match(html, /\sdata-not-found[\s>]/);
    assert.match(html, /There is no guide at this address\./);
    assert.match(html, /href="\/explorer"/);
  } finally { state.guideSlug = before; }
});

test('guideLinks makes one link per guide and escapes its title', () => {
  assert.deepEqual(guideLinks([{slug: 'a', title: 'A <b> & "c"'}]), ['<a class="text-link" href="/guide/a">A &lt;b&gt; &amp; &quot;c&quot;</a>']);
  assert.equal(guideHref('data-centers'), '/guide/data-centers');
  assert.ok(guideLinks(publishedGuides()).some(link => link === `<a class="text-link" href="/guide/data-centers">${GUIDES[0].title}</a>`));
  assert.deepEqual(guideLinks([]), []);
});

test('a guide address round trips, and an upper-case path lower-cases the slug', () => {
  const p = parseLocation('/guide/data-centers', '');
  assert.equal(p.view, 'guide');
  assert.equal(p.guide, 'data-centers');
  assert.equal(buildUrl('guide', {}, {guide: p.guide}), '/guide/data-centers');
  assert.equal(parseLocation('/guide/Data-Centers', '').guide, 'data-centers');
  assert.equal(parseLocation('/guide/Data-Centers/', '').view, 'guide');
});

test('the app passes the open guide to both address writers, so its address survives a redraw', () => {
  const source = readFileSync(new URL('../src/core/location.js', import.meta.url), 'utf8');
  for (const name of ['currentHash', 'currentUrl']) {
    const body = source.slice(source.indexOf(`function ${name}(`)).split('\n}')[0];
    assert.ok(body.includes('guide:state.guideSlug'), name);
  }
});

test('a static guide page is taken over only by the guide it was built for', () => {
  const guide = parseStaticView('guide:data-centers');
  assert.deepEqual(guide, {kind: 'guide', key: 'data-centers'});
  assert.equal(staticMatches(guide, parseLocation('/guide/data-centers', '')), true);
  assert.equal(staticMatches(guide, parseLocation('/guide/water', '')), false);
  assert.equal(staticMatches(guide, parseLocation('/articles/data-centers', '')), false);
});

test('guidePages draws each published guide and sitePages writes them last', async () => {
  const {guidePages, sitePages} = await import('../scripts/build_agent.mjs');
  const bills = [bill('HB167', 'HB 167'), bill('SB293', 'SB 293'), bill('HB529', 'HB 529')];
  const pages = guidePages({bills, snapshot: {generated_at: '2026-11-10T12:00:00Z'}}, [good()]);
  assert.equal(pages.length, 1);
  const p = pages[0];
  assert.equal(p.slug, 'data-centers');
  assert.equal(p.title, 'Data center bills');
  assert.equal(p.summary, 'What the data center bills would do.');
  assert.deepEqual(p.topic, {slug: 'data-centers', name: 'Data centers'});
  assert.deepEqual(p.bills, ['HB167', 'SB293', 'HB529']);
  assert.match(p.html, /<a class="text-link" href="\/bill\/HB167">HB 167<\/a>/);
  assert.match(p.html, /href="\/topic\/data-centers">Data centers<\/a>/);
  assert.match(p.html, /3 bills listed\./);
  const data = JSON.parse(sitePages(bills, '2026-11-10T12:00:00Z', [], [], [], pages));
  assert.deepEqual(data.guides, pages);
  assert.equal(Object.keys(data).at(-1), 'guides');
  assert.deepEqual(JSON.parse(sitePages(bills, null)).guides, []);
});

test('guidePages warns about bills its subject carries but it leaves off, and about a guide with problems', async () => {
  const {guidePages} = await import('../scripts/build_agent.mjs');
  const bills = [bill('HB167', 'HB 167', {subjects: ['Data Centers']}),
    bill('HB702', 'HB 702', {subjects: ['Data Centers']}),
    bill('HB900', 'HB 900', {subjects: ['Data Centers']}),
    bill('HB901', 'HB 901', {subjects: ['Data Centers']})];
  const warnings = [], warn = console.warn;
  console.warn = (...args) => warnings.push(args.join(' '));
  try {
    const pages = guidePages({bills, snapshot: {generated_at: '2026-11-10T12:00:00Z'}},
      [good(), {...good(), slug: 'bad-guide', summary: ''}]);
    assert.deepEqual(pages.map(p => p.slug), ['data-centers']);
    assert.ok(warnings.includes('Guide data-centers: 2 bills carry the subject "Data Centers" and are not listed: HB900, HB901'));
    assert.ok(warnings.some(w => w.startsWith('Guide bad-guide skipped: ') && w.includes('summary is missing')));
  } finally { console.warn = warn; }
  const one = [], saved = console.warn;
  console.warn = (...args) => one.push(args.join(' '));
  try { guidePages({bills: bills.slice(0, 3), snapshot: {generated_at: '2026-11-10T12:00:00Z'}}, [good()]); }
  finally { console.warn = saved; }
  assert.deepEqual(one, ['Guide data-centers: 1 bill carries the subject "Data Centers" and is not listed: HB900']);
});

test('guidePages restores the state it sets and skips a guide it cannot draw', async () => {
  const {guidePages} = await import('../scripts/build_agent.mjs');
  const keys = ['bills', 'guideSlug', 'sharedMode', 'sharedList', 'sharedSyncKey'];
  const original = Object.fromEntries(keys.map(k => [k, state[k]]));
  const warnings = [], warn = console.warn;
  console.warn = (...args) => warnings.push(args.join(' '));
  try {
    state.sharedMode = 'link'; state.sharedList = ['HB900']; state.sharedSyncKey = 'viewkey';
    state.guideSlug = 'kept';
    const set = Object.fromEntries(keys.map(k => [k, state[k]]));
    const pages = guidePages({bills: [], snapshot: {generated_at: '2026-11-10T12:00:00Z'}}, [good()]);
    assert.equal(pages.length, 1);
    assert.doesNotMatch(pages[0].html, /list=|sync=/);
    const broken = {get id() { throw new Error('bad bill'); }};
    assert.deepEqual(guidePages({bills: [broken], snapshot: {generated_at: '2026-11-10T12:00:00Z'}}, [good()]), []);
    for (const key of keys) assert.deepEqual(state[key], set[key]);
    assert.ok(warnings.some(w => w.includes('bad bill')));
  } finally { console.warn = warn; Object.assign(state, original); }
});

// The app bill page links the guides listing it; the topic page links the guides on its topic, and neither an
// unlisted bill, another topic nor an agency page links one.
const appBill = (id, extra = {}) => ({id, number: id.replace(/^([A-Z]+)(\d+)$/, '$1 $2'), title: 'Relating to a test.',
  caption: 'Relating to a test.', chamber: 'House', status: 'Filed', author: 'Smith', authors: ['Smith'], coauthors: [],
  sponsors: [], cosponsors: [], topics: [], agencies: [], impacts: [], subjects: [], filed_at: '2026-11-12',
  last_action: '11/12/2026 H Referred to State Affairs', last_action_date: '2026-11-12', ...extra});

test('the bill and topic pages link a listed bill and its topic to the guide, and no others', async () => {
  const g = GUIDES[0], listed = guideBills(g)[0], unlisted = ['HB1', 'SB1'].find(id => !guideBills(g).includes(id));
  const guideLink = `<p class="guide-link">Part of the guide <a class="text-link" href="/guide/${g.slug}">${esc(g.title)}</a></p>`;
  const before = {bills: state.bills, topicSlug: state.topicSlug, agencyId: state.agencyId};
  try {
    state.bills = [];
    state.topicSlug = g.topic;
    const topic = topicMarkup();
    assert.ok(topic.includes(`<p class="guide-link">Guide: <a class="text-link" href="/guide/${g.slug}">${esc(g.title)}</a>. ${esc(g.summary)}</p>`));
    assert.ok(topic.indexOf('<div class="section-head">') < topic.indexOf('class="guide-link"'));
    assert.ok(topic.indexOf('class="guide-link"') < topic.indexOf('All of them in the Bill explorer'));
    state.topicSlug = topicSlug(POLICY_AREAS.find(a => topicSlug(a.name) !== g.topic).name);
    assert.doesNotMatch(topicMarkup(), /class="guide-link"|\/guide\//);
    state.agencyId = 'tceq';
    assert.doesNotMatch(agencyMarkup(), /class="guide-link"|\/guide\//);
  } finally { Object.assign(state, before); }

  class El {
    constructor(tag) { this.tag = tag; this.children = []; this.className = ''; this._text = ''; this._html = ''; this.hidden = false;
      this.style = {}; this.dataset = {}; this.classList = {add() {}, remove() {}, toggle() {}}; }
    set textContent(v) { this._text = String(v); this.children = []; }
    get textContent() { return this._text + this.children.map(c => c.textContent || '').join(''); }
    set innerHTML(v) { this._html = String(v); this.children = []; }
    get innerHTML() { return this._html; }
    append(...items) { this.children.push(...items); }
    prepend(...items) { this.children.unshift(...items); }
    replaceChildren(...items) { this.children = items; this._text = ''; this._html = ''; }
    addEventListener() {} setAttribute() {} removeAttribute() {} remove() {} focus() {} click() {}
    querySelector() { return null; } querySelectorAll() { return []; } insertAdjacentHTML() {}
    getBoundingClientRect() { return {height: 0}; }
  }
  const page = new El('main');
  const ids = new Map([['#bill-page', page], ...['#bill-g-text', '#bill-g-history', '#bill-page-title', '#drawer-statutes', '#drawer-brackets']
    .map(selector => [selector, new El('div')])]);
  const realDocument = globalThis.document, realFetch = globalThis.fetch;
  globalThis.document = {createElement: tag => new El(tag), createTextNode: text => ({textContent: String(text)}),
    head: new El('head'), body: new El('body'), fonts: {ready: Promise.resolve()}, activeElement: null,
    querySelector: selector => ids.get(selector) || null, querySelectorAll: () => []};
  globalThis.fetch = () => new Promise(() => {});  // Never settles: no stage, art or text load changes the page here.
  const saved = {bills: state.bills, openBill: state.openBill, watch: state.watch, statutes: state.statutes, brackets: state.brackets};
  try {
    const {fillBillPage} = await import('../src/features/bill/page.js');
    Object.assign(state, {watch: new Set(), statutes: null, brackets: {bills: {}, places: {}}});
    state.bills = [appBill(listed)];
    state.openBill = listed;
    fillBillPage();
    assert.ok(page.innerHTML.includes(guideLink));
    assert.ok(page.innerHTML.indexOf('id="bill-h-overview"') < page.innerHTML.indexOf(guideLink));
    state.bills = [appBill(unlisted)];
    state.openBill = unlisted;
    fillBillPage();
    assert.doesNotMatch(page.innerHTML, /class="guide-link"|Part of the guide|\/guide\//);
  } finally {
    globalThis.document = realDocument; globalThis.fetch = realFetch; Object.assign(state, saved);
  }
});
