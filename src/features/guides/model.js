// Issue guides (src/guides/): what each guide lists, the pages it belongs on, and the checks its entry must pass.
// Pure apart from the guide list, so the node tests can import this file directly.
import {GUIDES} from '../../guides/index.js';

export const GUIDE_SLUG = /^[a-z0-9][a-z0-9-]{0,79}$/;
const BILL_ID = /^(HB|SB|HJR|SJR|HCR|SCR|HR|SR)[1-9]\d{0,4}$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;

const hasText = value => typeof value === 'string' && value.trim().length > 0;
const billId = value => typeof value === 'string' && BILL_ID.test(value);

// YYYY-MM-DD naming a real day: Date rolls 2026-02-30 over to March, so the parsed day has to come back the same.
function realDay(value) {
  if (typeof value !== 'string' || !DAY.test(value)) return false;
  const day = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(day.getTime()) && day.toISOString().slice(0, 10) === value;
}

// One group's problems, as sentences; the bills its entries list go into `listed` for the guide's own checks.
function groupProblems(group, listed) {
  const out = [];
  if (!hasText(group?.title)) out.push('group title is missing');
  if (!hasText(group?.about)) out.push('group about is missing');
  const entries = Array.isArray(group?.entries) ? group.entries : [];
  if (!entries.length) out.push('group entries must be a non-empty list');
  for (const entry of entries) {
    if (Array.isArray(entry?.bills) && entry.bills.length && entry.bills.every(billId)) listed.push(...entry.bills);
    else out.push('entry bills must list bill IDs such as HB1285');
    if (!hasText(entry?.says)) out.push('entry says is missing');
  }
  return out;
}

// The bills a guide excludes on purpose, and their problems; `out` collects the sentences.
function readExcluded(excluded, out) {
  const ids = new Set();
  if (excluded === undefined) return ids;
  if (!Array.isArray(excluded)) {
    out.push('excluded must be a list of {bill, reason}');
    return ids;
  }
  for (const entry of excluded) {
    if (!billId(entry?.bill) || !hasText(entry?.reason)) out.push('each excluded bill needs a bill ID and a reason');
    else ids.add(entry.bill);
  }
  return ids;
}

// The problems with one guide, as sentences; none means it can be published.
export function guideProblems(g) {
  const out = [];
  if (!GUIDE_SLUG.test(g?.slug || '')) out.push('slug must be lower case letters, digits and hyphens');
  if (!hasText(g?.title)) out.push('title is missing');
  if (!hasText(g?.summary)) out.push('summary is missing');
  if (!hasText(g?.subject)) out.push('subject is missing');
  if (!GUIDE_SLUG.test(g?.topic || '')) out.push('topic must be lower case letters, digits and hyphens');
  if (!realDay(g?.reviewed)) out.push('reviewed must be a real YYYY-MM-DD date');
  if (g?.ai !== undefined && typeof g.ai !== 'boolean') out.push('ai must be true or false');
  const groups = Array.isArray(g?.groups) ? g.groups : [];
  if (!groups.length) out.push('groups must be a non-empty list');
  const listed = [];
  for (const group of groups) out.push(...groupProblems(group, listed));
  const excluded = readExcluded(g?.excluded, out);
  const seen = new Set(), twice = new Set();
  for (const id of listed) (seen.has(id) ? twice : seen).add(id);
  for (const id of twice) out.push(`bill ${id} is listed more than once`);
  for (const id of excluded) if (seen.has(id)) out.push(`bill ${id} is both listed and excluded`);
  return out;
}

// Marked as written by AI unless the entry says a person wrote it (ai: false), so the mark is never missed.
export const guideWrittenByAi = g => g?.ai !== false;

// The guides that can be published, in list order; an entry with problems is left out, so one bad guide never breaks
// the pages that link to guides.
export const publishedGuides = (list = GUIDES) => list.filter(g => !guideProblems(g).length);

export const guideBySlug = (slug, list = GUIDES) => publishedGuides(list).find(g => g.slug === slug) || null;

// The bills a guide lists, in page order: groups, then entries, then bills.
export function guideBills(g) {
  const out = [];
  for (const group of Array.isArray(g?.groups) ? g.groups : [])
    for (const entry of Array.isArray(group?.entries) ? group.entries : [])
      if (Array.isArray(entry?.bills)) out.push(...entry.bills);
  return out;
}

// The published guides listing a bill; a bill the guide excludes is not one of them.
export const guidesForBill = (id, list = GUIDES) => publishedGuides(list).filter(g => guideBills(g).includes(id));

export const guidesForTopic = (topicSlug, list = GUIDES) => publishedGuides(list).filter(g => g.topic === topicSlug);

// The bills that carry the guide's subject heading but are neither listed nor excluded: bills for a person to add,
// never bills the build adds itself.
export function unlistedBills(g, bills) {
  if (!hasText(g?.subject)) return [];
  const known = new Set([...guideBills(g), ...(Array.isArray(g?.excluded) ? g.excluded.map(e => e?.bill).filter(Boolean) : [])]);
  return (Array.isArray(bills) ? bills : [])
    .filter(b => Array.isArray(b?.subjects) && b.subjects.includes(g.subject) && !known.has(b.id))
    .map(b => b.id);
}
