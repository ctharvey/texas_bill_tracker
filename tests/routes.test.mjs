import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {ROUTES, routeForPath, routeForView, slugify, pageMeta, routeList} from '../src/core/routes.js';
import {VIEWS, FILTER_DEFAULTS, parseHash, parseLocation, buildUrl, isAppPath, shareListUrl, syncLinkUrl} from '../src/prefs.js';

// Splits a built address the way the browser does, then reads it back.
function reread(url) {
  const u = new URL(url, 'https://billatlas.org');
  return parseLocation(u.pathname, u.hash, u.search);
}

const KEYS = {bill: {bill: 'HB5'}, statute: {statute: 'PE 46.06'}, member: {member: 'A4395'}, agency: {agency: 'tceq'}, topic: {topic: 'energy-and-utilities'}, lawcode: {lawCode: 'PE'}, billrange: {range: 'HB-1000'}, county: {county: 'fort-bend'}, week: {week: '2027-01-11'}, district: {district: 'house-6'}, article: {article: 'hb1285-flood-disclosures-home-sales'}, guide: {guide: 'data-centers'}, transcript: {transcript: '123'}};

test('every view has exactly one route, and fixed paths are unique', () => {
  assert.deepEqual([...ROUTES.map(r => r.view)].sort(), [...VIEWS].sort());
  const paths = ROUTES.filter(r => r.path).map(r => r.path);
  assert.equal(new Set(paths).size, paths.length);
  for (const r of ROUTES) assert.equal(typeof r.indexable, 'boolean', r.view);
  assert.equal(routeForPath('/today/').view, 'today');
  assert.equal(routeForPath('/index.html').view, 'home');
  assert.equal(routeForPath('/nope'), null);
  assert.equal(routeForView('nope'), null);
});

test('every view round-trips through its path', () => {
  for (const view of VIEWS) {
    const url = buildUrl(view, {}, KEYS[view] || {});
    assert.ok(!url.includes('#'), `${view}: ${url}`);
    const p = reread(url);
    assert.equal(p.view, view, url);
    if (KEYS[view]) assert.equal(p[Object.keys(KEYS[view])[0]], Object.values(KEYS[view])[0], url);
  }
  assert.equal(buildUrl('all', {}), '/explorer');
  assert.equal(buildUrl('local', {}), '/near-you');
  assert.equal(buildUrl('method', {}), '/about/method');
  assert.equal(buildUrl('home', {}), '/');
  assert.equal(buildUrl('nope', {}), '/explorer');  // An unknown view is the explorer, as when reading.
});

test('every filter round-trips in the query string of the explorer and the watchlist, defaults left out', () => {
  const filters = {query: 'clean water & "air"', topic: 'Water', area: 'houston', agency: 'tceq', chamber: 'House', party: 'R',
    stage: 'Heard', action: 'Passed', outlook: 'Scheduled', sort: 'latest', onlyWatch: true, companion: true};
  assert.deepEqual(Object.keys(filters).sort(), Object.keys(FILTER_DEFAULTS).sort());
  for (const view of ['all', 'watchlist']) {
    const url = buildUrl(view, filters);
    assert.match(url, /^\/(explorer|watchlist)\?/);
    assert.deepEqual(reread(url).filters, filters, url);
  }
  assert.equal(buildUrl('all', {...FILTER_DEFAULTS, topic: 'Water'}), '/explorer?topic=Water');
  assert.equal(buildUrl('all', {onlyWatch: false, companion: true}), '/explorer?companion=1');
  // Views without filters never write them, and a query on them is ignored.
  assert.equal(buildUrl('today', {topic: 'Water'}), '/today');
  assert.deepEqual(parseLocation('/today', '', '?topic=Water'), parseHash('#today'));
  assert.equal(parseLocation('/explorer', '', '?sort=__proto__').filters.sort, undefined);
});

test('a key in the path: bills, sections, chapters and members', () => {
  assert.equal(buildUrl('statute', {}, {statute: 'PE 46'}), '/law/PE/46');
  assert.deepEqual([reread('/law/pe/12a').view, reread('/law/pe/12a').statute], ['statute', 'PE 12A']);
  assert.equal(buildUrl('member', {}, {member: 'A4395', slug: 'Kyle Alders'}), '/member/A4395/kyle-alders');
  for (const path of ['/member/A4395', '/member/A4395/', '/member/a4395/kyle-alders', '/member/A4395/wrong-name'])
    assert.equal(parseLocation(path, '').member, 'A4395', path);
  // A route's shape with a bad key is the explorer; a path that is no route reads its fragment, as before.
  for (const path of ['/member/B1234', '/bill/HB0', '/law/PE/123456789']) assert.equal(parseLocation(path, '').view, 'all', path);
  for (const path of ['/member/B12', '/member/A4395/x/y', '/nope']) assert.deepEqual(parseLocation(path, '#today'), parseHash('#today'), path);
  // A keyed view without its key keeps the old form, which opens the explorer.
  assert.equal(buildUrl('member', {}, {member: null}), '/#member');
});

test('an article has its own path, and a bad slug is the explorer', () => {
  assert.equal(buildUrl('articles', {}), '/articles');
  assert.equal(buildUrl('article', {}, {article: 'hb1285-flood-disclosures-home-sales'}), '/articles/hb1285-flood-disclosures-home-sales');
  assert.equal(reread('/articles/HB1285-Flood').article, 'hb1285-flood');
  assert.equal(reread('/articles/').view, 'articles');
  assert.equal(parseLocation('/', '#article?slug=hb1285-flood').article, 'hb1285-flood');
  assert.equal(buildUrl('article', {}, {article: null}), '/#article');
  for (const path of ['/articles/x/y', '/articles/-bad']) assert.deepEqual(parseLocation(path, '#today'), parseHash('#today'), path);
  assert.ok(isAppPath('/articles') && isAppPath('/articles/hb1285-flood'));
});

test('slugs are plain lowercase words joined by dashes', () => {
  assert.equal(slugify('Jos\u00e9 Men\u00e9ndez'), 'jose-menendez');
  assert.equal(slugify("  O'Brien, Jr. "), 'o-brien-jr');
  assert.equal(slugify(''), '');
  assert.equal(slugify(null), '');
  assert.ok(slugify('a'.repeat(100)).length <= 60);
});

test('every old #view link opens the same view as its path', () => {
  const old = {home: '', today: '#today', all: '#all?topic=Water&sort=latest', local: '#local', watchlist: '#watchlist?party=D',
    following: '#following', agencies: '#agencies', review: '#review', method: '#method', saving: '#saving', export: '#export',
    data: '#data', bill: '#bill?id=hb5', statute: '#statute?law=PE&sec=46.06', member: '#member?code=A4395', agency: '#agency?id=tceq', topic: '#topic?slug=energy-and-utilities',
    laws: '#laws', lawcode: '#lawcode?law=PE', priority: '#priority', bills: '#bills', billrange: '#billrange?type=HB&start=1000', counties: '#counties', county: '#county?county=fort-bend', districts: '#districts', district: '#district?district=senate-18', week: '#week?week=2027-01-11', articles: '#articles', article: '#article?slug=hb1285-flood-disclosures-home-sales', guide: '#guide?slug=data-centers', transcript: '#transcript?transcript=123', transcripts: '#transcripts'};
  assert.deepEqual(Object.keys(old).sort(), [...VIEWS].sort());
  for (const [view, hash] of Object.entries(old)) {
    const p = parseLocation('/', hash);
    assert.equal(p.view, view, hash);
    const url = buildUrl(p.view, p.filters, {bill: p.bill, statute: p.statute, member: p.member, agency: p.agency, topic: p.topic, lawCode: p.lawCode, range: p.range, county: p.county, district: p.district, week: p.week, article: p.article, guide: p.guide, transcript: p.transcript});
    assert.ok(!url.startsWith('/#'), `${hash} -> ${url}`);
    assert.deepEqual(reread(url), p, `${hash} -> ${url}`);
  }
  assert.equal(parseLocation('/', '#chapter?law=PE&ch=46').statute, 'PE 46');
  assert.equal(parseLocation('/', '#?query=water').view, 'all');
});

test('a shared list, an open bill and a sync key stay in the fragment, never the path or query', () => {
  const sync = 'abcdefghijklmnopqrstuv';
  for (const view of VIEWS) {
    const url = buildUrl(view, {topic: 'Water'}, {...(KEYS[view] || {}), list: ['HB5', 'SB2'], sync, ...(view === 'bill' ? {} : {bill: 'HB7'})});
    const [beforeFragment] = url.split('#');
    assert.ok(!beforeFragment.includes(sync) && !beforeFragment.includes('list=') && !beforeFragment.includes('bill=HB7'), url);
    const p = reread(url);
    assert.deepEqual([p.list, p.sync], [['HB5', 'SB2'], sync], url);
  }
  assert.equal(buildUrl('all', {}, {sync}), `/explorer#sync=${sync}`);
  assert.equal(buildUrl('home', {}, {list: ['HB5']}), '/#list=HB5');
  assert.deepEqual(reread('/#list=HB5').list, ['HB5']);
  assert.equal(reread('/#list=HB5').view, 'home');
  // A sync key or list in the query (never written) is not read: only the fragment carries them.
  assert.equal(parseLocation('/explorer', '', `?sync=${sync}&list=HB5`).sync, null);
  assert.equal(parseLocation('/explorer', '', `?sync=${sync}&list=HB5`).list, null);
});

test('#move is left alone: at the root it reads as it always has, and on a path it never changes the view', () => {
  assert.deepEqual(parseLocation('/', '#move'), parseHash('#move'));
  assert.deepEqual(parseLocation('/today', '#move'), parseHash('#today'));
  assert.deepEqual(parseLocation('/bill/HB5', '#move').bill, 'HB5');
});

test("only the app's own paths open in place; files and unknown paths are left to the browser", () => {
  for (const view of VIEWS) assert.ok(isAppPath(buildUrl(view, {}, KEYS[view] || {}).split(/[?#]/)[0]), view);
  for (const path of ['/law/PE/46', '/law/PE', '/law', '/member/A4395/kyle-alders', '/today/'])
    assert.ok(isAppPath(path), path);
  for (const path of ['/live/feeds/HB1.xml', '/live/sitemap.xml', '/app.css', '/agent/', '/nope', '/bill/', '/law/PEN', '/law/PE/x'])
    assert.ok(!isAppPath(path), path);
});

test('canonical, robots and description come from the route table', () => {
  const site = 'https://billatlas.org';
  assert.deepEqual(pageMeta('today', '/today'), {canonical: `${site}/today`, robots: null, description: routeForView('today').description});
  assert.equal(pageMeta('bill', '/bill/HB5#list=HB5,SB2').canonical, `${site}/bill/HB5`);
  assert.equal(pageMeta('statute', '/law/PE/46').canonical, `${site}/law/PE/46`);
  assert.equal(pageMeta('member', '/member/A4395/kyle-alders').canonical, `${site}/member/A4395/kyle-alders`);
  assert.equal(pageMeta('home', '/').description, null);  // index.html's own description stays.
  // Personal and filterable views, shared lists and keyless views: the home page, not indexed.
  for (const [view, url, shared] of [['all', '/explorer#list=HB5', true], ['watchlist', '/watchlist'], ['following', '/following'],
    ['local', '/near-you'], ['export', '/about/export'], ['bill', '/#bill'], ['today', '/today#list=HB5', true]])
    assert.deepEqual([pageMeta(view, url, shared).canonical, pageMeta(view, url, shared).robots], [`${site}/`, 'noindex, follow'], url);
  // The explorer and review pages (#56): not indexed, but their own canonical, filters or not, as their static pages say.
  for (const [view, url, path] of [['all', '/explorer', '/explorer'], ['all', '/explorer?topic=Water&chamber=Senate', '/explorer'],
    ['review', '/review', '/review']])
    assert.deepEqual([pageMeta(view, url).canonical, pageMeta(view, url).robots], [site + path, 'noindex, follow'], url);
  for (const r of ROUTES) if (r.view !== 'home') assert.ok(r.description && r.description.length <= 160, r.view);
});

test('copied share and sync links are paths, with the list or key in the fragment', () => {
  const origin = 'https://billatlas.org', key = 'abcdefghijklmnopqrstuv';
  assert.equal(shareListUrl(origin, new Set(['HB5', 'sb 2', 'HB5', 'bogus'])), `${origin}/explorer#list=HB5,SB2`);
  assert.equal(shareListUrl(origin, []), `${origin}/explorer`);
  assert.equal(syncLinkUrl(origin, key), `${origin}/watchlist#sync=${key}`);
  for (const bad of ['', null, 'short', `${key}x`, 'abc/def?ghijklmnopqrstu']) assert.equal(syncLinkUrl(origin, bad), null, bad);
  const shared = reread(shareListUrl(origin, ['HB5', 'SB2']));
  assert.deepEqual([shared.view, shared.list], ['all', ['HB5', 'SB2']]);
  const synced = reread(syncLinkUrl(origin, key));
  assert.deepEqual([synced.view, synced.sync], ['watchlist', key]);
});

test('links copied before paths open exactly what the new links open', () => {
  const origin = 'https://billatlas.org', key = 'abcdefghijklmnopqrstuv';
  assert.deepEqual(parseLocation('/', '#all?list=HB5,SB2'), reread(shareListUrl(origin, ['HB5', 'SB2'])));
  assert.deepEqual(parseLocation('/', `#watchlist?sync=${key}`), reread(syncLinkUrl(origin, key)));
  // On arrival the address is rewritten from state: a shared list stays in the fragment, and a sync key is only kept
  // when it is a view-only list on screen (location.currentUrl), so an edit key never stays in the address bar.
  const p = parseLocation('/', '#all?list=HB5,SB2');
  assert.equal(buildUrl(p.view, p.filters, {list: p.list}), '/explorer#list=HB5,SB2');
  const s = parseLocation('/', `#watchlist?sync=${key}`);
  assert.equal(buildUrl(s.view, s.filters, {}), '/watchlist');
});

test('an old #view fragment on a fixed path is an old link; on a keyed path it is ignored', () => {
  assert.deepEqual(parseLocation('/explorer', '#all?query=wage'), parseHash('#all?query=wage'));
  assert.deepEqual(parseLocation('/today', '#watchlist'), parseHash('#watchlist'));
  assert.deepEqual(parseLocation('/about/method', '#?query=x'), parseHash('#?query=x'));
  assert.deepEqual(parseLocation('/explorer', '#chapter?law=PE&ch=46'), parseHash('#chapter?law=PE&ch=46'));
  // Context and anything else stay with the path's own view.
  assert.equal(parseLocation('/explorer', '#list=HB5', '?topic=Water').filters.topic, 'Water');
  assert.equal(parseLocation('/today', '#main-content').view, 'today');
  assert.equal(parseLocation('/bill/HB5', '#all?topic=Water').bill, 'HB5');
  assert.equal(parseLocation('/law/PE/46.06', '#today').statute, 'PE 46.06');
});

test('public/routes.json is the route table, and each route matches exactly the paths the app writes for it', () => {
  const published = JSON.parse(readFileSync(new URL('../public/routes.json', import.meta.url), 'utf8'));
  assert.deepEqual(published, routeList(), 'run: node scripts/routes_json.mjs');
  const matchers = published.routes.map(r => [r.view, new RegExp(r.match)]);
  const samples = {bill: [{bill: 'HB5'}, {bill: 'SJR12'}], statute: [{statute: 'PE 46.06'}, {statute: 'PE 46'}, {statute: 'ED 30A.151'}],
    member: [{member: 'A4285', slug: 'Suleman Lalani'}, {member: 'A4285'}], agency: [{agency: 'tceq'}], topic: [{topic: 'energy-and-utilities'}], lawcode: [{lawCode: 'PE'}],
    billrange: [{range: 'HB-1000'}, {range: 'HB-1'}, {range: 'SJR-100'}], county: [{county: 'harris'}, {county: 'fort-bend'}],
    week: [{week: '2026-11-09'}, {week: '2027-01-11'}, {week: '2027-05-31'}],
    district: [{district: 'house-1'}, {district: 'house-150'}, {district: 'house-99'}, {district: 'senate-31'}, {district: 'senate-9'}],
    article: [{article: 'hb1285-flood-disclosures-home-sales'}, {article: 'a'}], guide: [{guide: 'data-centers'}, {guide: 'a'}],
    transcript: [{transcript: '123'}, {transcript: '9'}]};
  for (const view of VIEWS) for (const options of samples[view] || [{}]) {
    const path = buildUrl(view, {}, options).split(/[?#]/)[0];
    assert.deepEqual(matchers.filter(([, re]) => re.test(path)).map(([v]) => v), [view], path);
  }
  for (const path of ['/nope', '/bill/HB0', '/bill/hb5', '/law/PEN/1', '/member/B1234', '/today/x', '/live/bills.json', '/explorer/', '/law/pe', '/law/PEN', '/law/',
    '/bills/hb/1050', '/bills/HB/1000', '/bills/xb/100', '/bills/hb/0', '/bills/hb/', '/bills/',
    '/county/', '/county/Harris', '/county/fort--bend', '/county/harris/x',
    '/district/house/0', '/district/house/151', '/district/house/06', '/district/senate/32', '/district/house', '/district/House/6', '/districts/', '/week', '/week/2027-1-11', '/week/2027-13-01', '/week/2027-01-11/', '/articles/', '/articles/Upper', '/articles/-x'])
    assert.deepEqual(matchers.filter(([, re]) => re.test(path)).map(([v]) => v), [], path);
});
