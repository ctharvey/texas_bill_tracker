// The page head the app writes after in-app moves (SEO chunk 6), in the format scripts/page_head.py and
// scripts/build_feeds.py give the static pages: tests/fixtures/page_heads.json holds cases both sides must produce.
// The static head is the indexed one, so the app leaves the head of the page it took over alone (holdHead) until the
// reader moves to another address. Pure apart from writeHead, so the node tests can import this file directly.

export const SITE_NAME = 'Texas Bill Atlas';
// The brand after a page's own title, which already says "Texas" (issue #55); scripts/page_head.py TITLE_BRAND.
export const TITLE_BRAND = 'Bill Atlas';
export const SESSION_YEAR = '2027';  // The 90th Legislature's regular session (build_feeds SESSION_YEAR).
// index.html's <title> and description, which are home's head (tests/head.test.mjs keeps them equal).
export const HOME_TITLE = `Texas Bill Tracker and Bill Lookup, ${SESSION_YEAR} Session · ${TITLE_BRAND}`;
export const HOME_DESCRIPTION = 'An independent, source-linked tracker for Texas\'s 90th Legislature, with policy and agency impacts and transparent advancement signals.';
export const SITE_CARD = 'https://billatlas.org/social-card.png';
const TITLE_MAX = 70, DESCRIPTION_MAX = 200;  // build_feeds SHARE_TITLE_MAX, SHARE_DESCRIPTION_MAX.
const SMALL_WORDS = new Set(['of', 'and', 'the', 'for', 'to', 'in', 'by', 'or', 'a', 'an', 'on', 'with', 'under', 'from', 'as', 'at']);

const squash = text => String(text ?? '').split(/\s+/).filter(Boolean).join(' ');

// build_feeds.clip: cut at a word before `limit`, with an ellipsis.
export function clip(text, limit) {
  const s = squash(text);
  if (s.length <= limit) return s;
  const head = s.slice(0, limit - 1), space = head.lastIndexOf(' ');
  return (space > 0 ? head.slice(0, space) : head).replace(/[ ,;:]+$/, '') + '…';
}

// build_feeds.title_case: "OFFENSES AGAINST THE PERSON" -> "Offenses Against the Person".
export const titleCase = heading => squash(heading).split(' ').filter(Boolean)
  .map((w, i) => i && SMALL_WORDS.has(w.toLowerCase()) ? w.toLowerCase()
    : w.replace(/[A-Za-z]+/g, m => m[0].toUpperCase() + m.slice(1).toLowerCase())).join(' ');

export const fullTitle = title => `${title} · ${TITLE_BRAND}`;

// build_feeds.bill_subject: "Relating to a mental health leave policy." -> "Mental health leave policy".
export function billSubject(caption) {
  const s = squash(caption).replace(/^relating to\s+(?:(?:a|an|the)\s+)?/i, '').replace(/\.+$/, '').trim();
  return s ? s[0].toUpperCase() + s.slice(1) : 'No caption available';
}
// build_feeds.sentence_case: "ASSAULT BY THE STATE OF TEXAS" -> "Assault by the state of Texas". Words with no vowel
// ("DPS") and Roman numerals ("IV") keep their capitals; a heading already in mixed case is left as it is.
const KEEP_CAPS = /^(?:[^AEIOUY]+|(?=[IVX]{2})X{0,3}(?:IX|IV|V?I{0,3}))$/;
export function sentenceCase(heading) {
  const s = squash(heading);
  if (!s || /[a-z]/.test(s)) return s;
  return s.replace(/[A-Z]+(?:['\u2019][A-Z]+)*/g, w => KEEP_CAPS.test(w) ? w : w.toLowerCase())
    .replace(/\bunited states\b/g, 'United States').replace(/\btexas\b/g, 'Texas')
    .replace(/[a-z]/, c => c.toUpperCase());
}
const withTexas = label => label.startsWith('Texas ') ? label : `Texas ${label}`;

// build_feeds DESCRIPTION_MAX, DESCRIPTION_MIN: what search results show, and the length below which a line reads as thin.
const META_MAX = 160, META_MIN = 120;
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
// share._long_date: "2026-11-09" -> "Nov 9, 2026"; anything else -> "".
function longDate(value) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value ?? ''));
  return m && +m[2] >= 1 && +m[2] <= 12 ? `${MONTHS[m[2] - 1]} ${+m[3]}, ${m[1]}` : '';
}

// share.bill_description: "HB 5 by Rep. Smith · Filed Nov 12, 2026. AI summary: ..."; facts drop out, stage first, when
// the line would not fit, and a short AI line is followed by the official caption.
export function billDescription(number, caption, headline, {authors = [], status = '', filed_at = ''} = {}) {
  const names = [...new Set((authors || []).map(squash).filter(Boolean))], house = number.startsWith('H');
  const by = !names.length ? '' : names.length === 1 ? ` by ${house ? 'Rep.' : 'Sen.'} ${names[0]}`
    : names.length === 2 ? ` by ${house ? 'Reps.' : 'Sens.'} ${names[0]} and ${names[1]}`
    : ` by ${house ? 'Rep.' : 'Sen.'} ${names[0]} and ${names.length - 1} others`;
  const st = squash(status), filed = longDate(filed_at);
  const stage = st === 'Filed' && filed ? `${st} ${filed}` : st;
  const core = headline ? `AI summary: ${squash(headline)}` : caption;
  const candidates = [stage ? `${number}${by} · ${stage}. ${core}` : '', `${number}${by}. ${core}`, `${number}. ${core}`]
    .map(squash).filter(Boolean);
  let text = candidates.find(t => t.length <= META_MAX) ?? clip(candidates.at(-1), META_MAX);
  if (headline && text.length < META_MIN && META_MAX - text.length - 1 >= 40)
    text += ' ' + clip(`Official caption: ${caption}`, META_MAX - text.length - 1);
  return clip(text, META_MAX);
}

// Each returns {title, description} (description null: the caller keeps the route's).
export function billHead(number, caption, headline, facts = {}) {
  const c = squash(caption) || 'No caption available';
  return {title: clip(`Texas ${number} (${SESSION_YEAR}): ${billSubject(c)}`, TITLE_MAX), description: billDescription(number, c, headline, facts)};
}
// "Rep. Sheryl Cole, Texas House District 46" (build_feeds.member_page).
export function memberHead(name, chamber, district) {
  const where = chamber === 'house' ? 'Texas House' : 'Texas Senate', d = String(district ?? '').trim();
  return {title: clip(`${name}, ${where}${d ? ` District ${d}` : ''}`, TITLE_MAX), description: null};
}
export function groupHead(kind, name) {
  return {title: kind === 'topic' ? `${name}: Texas bills` : clip(`${name}: Texas bills that could affect it`, TITLE_MAX), description: null};
}
// A section: `heading` is the index's heading ("CERTAIN PERSONS INELIGIBLE"), as build_feeds.law_page uses it.
export function lawHead(codeName, code, number, heading) {
  // The Constitution: number is "<article>.<section>" and the label is its citation ("Tex. Const. art. 8, § 1-b").
  const label = code === 'CN' ? `Tex. Const. art. ${number.split('.')[0]}, § ${number.split('.').slice(1).join('.')}`
    : `${codeName} ${code === 'CR' ? 'Art.' : '§'} ${number}`;
  const name = sentenceCase(squash(heading).replace(/\.+$/, '').trim()), shown = code === 'CN' ? label.replace('Tex. Const.', 'Texas Constitution') : withTexas(label);
  return {title: clip(name ? `${shown}: ${name}` : shown, TITLE_MAX), description: null};
}
export function chapterHead(codeName, chapter, heading, word = 'Chapter') {
  const label = withTexas(word === 'Article' ? `${codeName}, Article ${chapter}` : `${codeName} ${word} ${chapter}`), name = titleCase(heading);
  return {title: clip(name ? `${label}: ${name}` : label, TITLE_MAX), description: null};
}
// The code index and a code's chapter list (build_feeds.law_codes_page, law_code_page).
export const lawsHead = () => ({title: 'Texas law: the codes', description: null});
export const lawCodeHead = codeName => ({title: clip(`${codeName.startsWith('Texas ') ? codeName : `Texas ${codeName}`}: every ${codeName.startsWith('Texas ') ? 'article' : 'chapter'}`, TITLE_MAX), description: null});
// Bills by number (build_feeds ranges.index_page, range_page).
export const billsHead = () => ({title: 'Texas bills by number', description: null});
export const rangeHead = (label, typeName) => ({title: clip(`${label}: Texas ${typeName}`, TITLE_MAX), description: null});
// County pages (build_feeds counties.index_page, county_page).
export const countiesHead = () => ({title: 'Texas counties: bills and legislators', description: null});
export const countyHead = label => ({title: clip(`${label}, Texas: bills and legislators`, TITLE_MAX), description: null});
// District pages (build_feeds districts.index_page, district_page).
export const districtsHead = () => ({title: 'Texas House and Senate districts: who represents each', description: null});
export const districtHead = label => ({title: clip(`${label}: who represents it and their bills`, TITLE_MAX), description: null});
// Weekly pages (build_feeds weeks.week_page).
export const weekHead = label => ({title: clip(`Texas bills filed and moved: ${label}`, TITLE_MAX), description: null});
// An article: its headline, and its summary as the description.
export const articleHead = (title, summary) => ({title: clip(title, TITLE_MAX), description: summary ? clip(summary, DESCRIPTION_MAX) : null});
// About pages and Today: the page heading without its full stop.
export const headingHead = heading => ({title: String(heading || '').replace(/\.+$/, ''), description: null});

// The head stays the static page's while the reader is at the address it was served for.
export const holdHead = (heldPath, url) => heldPath !== null && new URL(url, 'https://billatlas.org').pathname === heldPath;

// Title, description, canonical, robots, og and twitter. og:url is the canonical; the card is the site's (a bill's own
// card version is only known to the static page).
export function writeHead(doc, {title, description, canonical, robots}) {
  const meta = (attr, key, content) => {
    let el = doc.querySelector(`meta[${attr}="${key}"]`);
    if (content === null) { el?.remove(); return; }
    if (!el) { el = doc.createElement('meta'); el.setAttribute(attr, key); doc.head.append(el); }
    el.setAttribute('content', content);
  };
  doc.title = title === HOME_TITLE ? title : fullTitle(title);
  const link = doc.querySelector('link[rel="canonical"]');
  if (link) link.href = canonical;
  meta('name', 'robots', robots);
  for (const [attr, key, value] of [['name', 'description', description], ['property', 'og:title', title],
    ['property', 'og:description', description], ['property', 'og:url', canonical], ['property', 'og:image', SITE_CARD],
    ['property', 'og:image:alt', SITE_NAME], ['name', 'twitter:title', title], ['name', 'twitter:description', description],
    ['name', 'twitter:image', SITE_CARD]])
    if (value !== null) meta(attr, key, value);
}
