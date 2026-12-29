// Every view's address (SEO chunk 2). One table for reading and writing paths, kept as data so the gateway's list
// (chunk 3) and the sitemap (chunk 7) can be checked against it. `indexable` is for the canonical and robots meta:
// personal views and the filterable explorer are not. Names pending the roadmap's open question 1. `ownCanonical`: a view
// that is not indexed but has a static page of its own (#56) names its own path as canonical instead of the home page.
// `description` is the meta description of a view with none of its own (core/head.js; home keeps index.html's).
export const ROUTES = [
  {view: 'home', path: '/', indexable: true},
  {view: 'today', path: '/today', indexable: true, description: 'Every Texas bill with a recorded action today in the 90th Legislature, grouped by topic, from the official legislative record: filings, hearings and votes.'},
  {view: 'all', path: '/explorer', indexable: false, ownCanonical: true, filters: true, description: 'Search and filter every bill filed in the 90th Texas Legislature by topic, agency, chamber, party and stage.'},
  {view: 'local', path: '/near-you', indexable: false, description: 'Find your Texas House and Senate members and the bills tied to your districts and county.'},
  {view: 'watchlist', path: '/watchlist', indexable: false, filters: true, description: 'Your watchlist of Texas bills, saved in this browser.'},
  {view: 'following', path: '/following', indexable: false, description: 'The legislators, laws and searches you follow, saved in this browser.'},
  {view: 'agencies', path: '/agencies', indexable: true, description: 'Texas state agencies and the bills in the 90th Legislature that could affect each one.'},
  {view: 'laws', path: '/law', indexable: true, description: 'The codes of Texas law, every chapter of each, and the chapters bills in the 90th Legislature would change.'},
  {view: 'priority', path: '/priority-bills', indexable: true, title: 'Texas priority bills, 2027 session', description: 'Priority bills of the Texas Lieutenant Governor and House Speaker, and the Governor’s emergency items, for the 90th Legislature in 2027.'},
  {view: 'bills', path: '/bills', indexable: true, description: 'Every bill and resolution filed in the 90th Texas Legislature, by number, in pages of 100.'},
  {view: 'districts', path: '/districts', indexable: true, title: 'Texas House and Senate districts: who represents each', description: 'Every Texas House and Senate district, who represents it in the 90th Legislature, and the bills they filed.'},
  {view: 'counties', path: '/counties', indexable: true, description: 'Every Texas county, the bills in the 90th Legislature that name it or reach it by population, and its legislators.'},
  {view: 'articles', path: '/articles', indexable: true, description: 'Short, plain-language articles on Texas bills in the 90th Legislature, each linked to the bills it covers.'},
  {view: 'transcripts', path: '/transcripts', indexable: false, description: 'Senate committee hearing transcripts from the 90th Legislature, with the official recording and searchable text.'},
  {view: 'review', path: '/review', indexable: false, ownCanonical: true, description: 'How far the full-text reviews of Texas bills have progressed, and what they found.'},
  {view: 'method', path: '/about/method', indexable: true, description: 'How Texas Bill Atlas reads the official record, tags bills by policy and agency, and shows hearing progress and author prominence, with no passage odds.'},
  {view: 'data', path: '/about/data', indexable: true, description: 'The official sources behind Texas Bill Atlas, from the Texas Legislative Council bulk files to the member roster, how fresh each is, and how to import lists.'},
  {view: 'saving', path: '/about/saving', indexable: true, description: 'How Texas Bill Atlas saves your watchlist and follows on your device without an account, email or name, and how share and sync links work across devices.'},
  {view: 'export', path: '/about/export', indexable: false, description: 'Download or import your saved Texas Bill Atlas lists.'},
  // Views with a key in the path; `pattern` documents the shape and `match` is the server's test for the canonical
  // form the app writes (prefs.js parses more leniently).
  {view: 'bill', pattern: '/bill/<ID>', match: '^/bill/(HB|SB|HJR|SJR|HCR|SCR|HR|SR)[1-9][0-9]{0,4}$', indexable: true, description: 'A Texas bill in the 90th Legislature: its official history, text, the laws it changes and the agencies it affects.'},
  {view: 'statute', pattern: '/law/<CODE>/<section or chapter>, /law/CN/<article>/<section>', match: '^/law/(?:[A-Z]{2}/[0-9]+[A-Z]?(\\.[0-9]+[A-Z]?)*|CN/[0-9]{1,2}/[0-9]+[A-Za-z]?(-[A-Za-z0-9]+)*)$', indexable: true, description: 'A part of Texas law and the bills in the 90th Legislature that would change it.'},
  {view: 'lawcode', pattern: '/law/<CODE>', match: '^/law/[A-Z]{2}$', indexable: true, description: 'Every chapter of a Texas code, with the chapters bills in the 90th Legislature would change.'},
  {view: 'agency', pattern: '/agency/<id>', match: '^/agency/[a-z0-9][a-z0-9-]{0,40}$', indexable: true, description: 'A Texas state agency and the bills in the 90th Legislature that could affect it.'},
  {view: 'topic', pattern: '/topic/<slug>', match: '^/topic/[a-z0-9][a-z0-9-]{0,79}$', indexable: true, description: 'A policy topic and the Texas bills in the 90th Legislature about it.'},
  {view: 'billrange', pattern: '/bills/<type>/<start>', match: '^/bills/(hb|sb|hjr|sjr|hcr|scr|hr|sr)/(1|[1-9][0-9]{0,2}00)$', indexable: true, description: 'Texas bills in the 90th Legislature numbered in one range of 100, with each bill\u2019s caption and last action.'},
  {view: 'county', pattern: '/county/<slug>', match: '^/county/[a-z]+(-[a-z]+)*$', indexable: true, description: 'A Texas county: the bills in the 90th Legislature that name it or reach it by population, and its legislators.'},
  {view: 'district', pattern: '/district/<chamber>/<n>', match: '^/district/(house/([1-9]|[1-9][0-9]|1[0-4][0-9]|150)|senate/([1-9]|[12][0-9]|3[01]))$', indexable: true, description: 'A Texas House or Senate district: who represents it in the 90th Legislature, the counties it covers, and their bills.'},
  {view: 'week', pattern: '/week/<Monday>', match: '^/week/20[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$', indexable: true, description: 'One week at the Texas Legislature: every bill filed and every bill that moved, grouped by topic.'},
  {view: 'article', pattern: '/articles/<slug>', match: '^/articles/[a-z0-9][a-z0-9-]{0,79}$', indexable: true, description: 'A plain-language article on Texas bills in the 90th Legislature, with links to each bill it covers.'},
  {view: 'guide', pattern: '/guide/<slug>', match: '^/guide/[a-z0-9][a-z0-9-]{0,79}$', indexable: true, description: 'Every Texas bill in the 90th Legislature on one issue, grouped by what it would do.'},
  {view: 'transcript', pattern: '/transcript/<vid>', match: '^/transcript/[0-9]{1,9}$', indexable: false, description: 'A Senate committee hearing transcript from the 90th Legislature: searchable text timed to the official recording.'},
  {view: 'member', pattern: '/member/<code>/<name-slug>', match: '^/member/A[0-9]{3,5}(/[a-z0-9-]{1,60})?$', indexable: true, description: 'A member of the 90th Texas Legislature and the bills they filed.'},
];

const BY_PATH = new Map(ROUTES.filter(r => r.path).map(r => [r.path, r]));
const BY_VIEW = new Map(ROUTES.map(r => [r.view, r]));

// The fixed-path route for a pathname ("/today/" and "/index.html" included), or null.
export function routeForPath(pathname) {
  const path = String(pathname || '');
  if (path === '/index.html') return BY_PATH.get('/');
  return BY_PATH.get(path.length > 1 ? path.replace(/\/$/, '') : path) || null;
}

export const routeForView = view => BY_VIEW.get(view) || null;

// A readable path segment from a name, accents dropped ("Jose Menendez" -> "jose-menendez"). Only for readability: the
// code is the key.
export function slugify(text) {
  return String(text || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
    .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 60).replace(/-+$/, '');
}

// A topic's path segment ("Energy & utilities" -> "energy-and-utilities"), as the agent edition names its topic pages.
// Published in addresses, so it must not change; scripts/build_feeds.py does not recompute it (it reads the agent's list).
export const topicSlug = text => String(text || '').toLowerCase().replace(/&/g, ' and ').replace(/[^a-z0-9]+/g, '-')
  .replace(/^-+|-+$/g, '').slice(0, 80);

// The canonical address, robots and description for a view at `url` (what buildUrl wrote). A personal or filterable
// view, a shared list, a keyed view without its key and a not-found view (`missing`: its key names nothing) point at
// the home page and are not indexed; the explorer and review pages (`ownCanonical`) are not indexed either but name
// their own path, as their static pages do, whatever filters the address carries.
const SITE = 'https://billatlas.org';
export function pageMeta(view, url, shared = false, missing = false) {
  const route = routeForView(view);
  const usable = !String(url).startsWith('/#') && !shared && !missing;
  const indexable = Boolean(route?.indexable) && usable;
  const canonical = indexable ? SITE + String(url).split(/[?#]/)[0] : usable && route?.ownCanonical ? SITE + route.path : `${SITE}/`;
  return {canonical, robots: indexable ? null : 'noindex, follow', description: route?.description || null};
}

// The route list the deploy publishes as /routes.json (public/routes.json, written by scripts/routes_json.mjs): the
// gateway's matchers and the E2E server are checked against it. Every route has `match`, an anchored RE2-compatible
// pattern for the canonical path.
export function routeList() {
  return {format: 'texas-bill-atlas-routes-v1', routes: ROUTES.map(({view, path, pattern, match, indexable}) => ({view,
    path: path || pattern, match: match || `^${path.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}$`, indexable}))};
}
