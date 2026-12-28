// Compact bill rows (home) and topic colours (Today's topic bar and dots). A colour is a reading aid only: the
// topic's name is always in the text next to it.
import {SINE_DIE} from '../easter/model.js';

// One hue per policy area, 15 degrees apart. The topics seen most often (local government, public safety,
// education, transportation, state spending, criminal justice) sit far apart on the wheel.
export const TOPIC_HUES = {
  'Medicaid': 5, 'Criminal justice': 20, 'Taxes': 35, 'Public safety': 50, 'Housing & property': 65,
  'Civil rights': 80, 'Elections': 95, 'Agriculture': 110, 'Parks & conservation': 125, 'Environment & water': 140,
  'Local government': 155, 'Energy & utilities': 170, 'Data centers': 185, 'Transportation': 200,
  'Technology & privacy': 215, 'Government operations': 230, 'Education': 245, 'School choice': 260,
  'Labor & workforce': 275, 'Business regulation': 290, 'Economic development': 305, 'Immigration': 320,
  'State spending': 335, 'Healthcare': 350,
  'Family law': 312, // added after the wheel was full (#17), between Economic development and Immigration
};

export const topicHue = topic => typeof topic === 'string' && Object.hasOwn(TOPIC_HUES, topic) ? TOPIC_HUES[topic] : null;

// The row's one line of text: Luna's plain-language summary when there is one, else the caption without its
// "Relating to" opening.
export function plainTitle(bill) {
  if (typeof bill?.headline === 'string' && bill.headline.trim()) return bill.headline.trim();
  const title = String(bill?.title || '').trim().replace(/^relating to\s+(the\s+)?/i, '');
  return title ? title[0].toUpperCase() + title.slice(1) : '';
}

// The Legislature's own subject terms as a short line above a row ("Education: school districts · Elections:
// school district"): structured terms only (the all-caps ones are index names), grouped by their first level, at most
// `max` groups. A "General" sub-level adds nothing and is dropped. '' when the bill has none.
export function subjectKicker(subjects, max = 2) {
  const groups = new Map();
  for (const s of Array.isArray(subjects) ? subjects : []) {
    if (typeof s !== 'string' || s.toUpperCase() === s) continue;
    const [top, ...rest] = s.split('--').map(x => x.trim()).filter(Boolean);
    if (!top) continue;
    if (!groups.has(top)) groups.set(top, new Set());
    for (const level of rest) if (level.toLowerCase() !== 'general') groups.get(top).add(level.toLowerCase());
  }
  return [...groups].slice(0, max).map(([top, levels]) => (levels.size ? `${top}: ${[...levels].join(', ')}` : top)).join(' · ');
}

// The newspaper party marker after an author's name: 'R' or 'D', '' for any other or unknown party.
export const partyLetter = party => (party === 'Republican' ? 'R' : party === 'Democratic' ? 'D' : '');

// The 90th regular session's fixed dates (Tex. Const. art. III, secs. 5 and 24; TLC "Dates of Interest"): it convenes
// on the second Tuesday of January, the 60th day is the last day to file most bills, and it ends on the 140th day.
export const SESSION_START = '2027-01-12';
export const MILESTONES = [
  {date: SESSION_START, label: '90th regular session convenes'},
  {date: '2027-03-12', label: 'Last day to file bills (60th day)'},
  {date: SINE_DIE, label: 'Session ends sine die (140th day)'},
];

// The page heading's line under the date on `day` (YYYY-MM-DD).
export const sessionLabel = day => (day < SESSION_START ? 'PREFILING OPEN' : day <= SINE_DIE ? 'IN SESSION' : 'SESSION ENDED');

// The milestone the home card shows on `day` (YYYY-MM-DD): the first not yet past, or the last once all have passed.
export function nextMilestone(day, milestones = MILESTONES) {
  return milestones.find(m => m.date >= day) ?? milestones[milestones.length - 1];
}

// Whole days from `day` (YYYY-MM-DD) until `target` (YYYY-MM-DD); 0 once it has passed or for a bad date.
export function daysUntil(day, target) {
  const a = Date.parse(`${day}T00:00:00Z`), b = Date.parse(`${target}T00:00:00Z`);
  return Number.isFinite(a) && Number.isFinite(b) ? Math.max(0, Math.round((b - a) / 864e5)) : 0;
}
