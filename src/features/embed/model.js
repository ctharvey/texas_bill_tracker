// "Embed or cite this bill": the status badge (live/badge/<ID>.svg, written by the data run, scripts/atlas/feeds/badges.py)
// and ready-to-paste snippets. Plain markup only: no script, cookie or iframe on the site that embeds it.
import {esc} from '../../core/dom.js';

export const SITE_ORIGIN = 'https://billatlas.org';
const BILL_ID = /^(HB|SB|HJR|SJR|HCR|SCR|HR|SR)[1-9]\d{0,4}$/;

// This page shows the badge from its own origin (its CSP allows no other); the snippets name billatlas.org.
export const badgePath = id => `/live/badge/${id}.svg`;
export const badgeUrl = id => `${SITE_ORIGIN}${badgePath(id)}`;
export const billPageUrl = id => `${SITE_ORIGIN}/bill/${id}`;

// The three snippets, or null for an id the badge folder never holds. number is the display form ("HB 1").
export function embedSnippets(bill) {
  const id = String(bill?.id || '');
  if (!BILL_ID.test(id)) return null;
  const number = String(bill.number || id.replace(/^([A-Z]+)/, '$1 '));
  const caption = String(bill.caption || bill.title || '').replace(/\s+/g, ' ').trim();
  const alt = `${number} status on Texas Bill Atlas`;
  const attr = s => s.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
  return {
    badge: badgeUrl(id),
    html: `<a href="${billPageUrl(id)}"><img src="${badgeUrl(id)}" alt="${attr(alt)}" height="20"></a>`,
    markdown: `[![${alt.replace(/[[\]]/g, '')}](${badgeUrl(id)})](${billPageUrl(id)})`,
    citation: `${number}${caption ? `, ${caption.replace(/\.$/, '')}` : ''}, 90th Texas Legislature, Regular Session (2027). Texas Bill Atlas, ${billPageUrl(id)}.`,
  };
}

export function embedSection(bill) {
  const s = embedSnippets(bill);
  if (!s) return '';
  const field = (key, label) => `<div class="embed-field"><label for="embed-${key}">${label}</label><textarea id="embed-${key}" readonly rows="2">${esc(s[key])}</textarea><button type="button" class="outline-button" data-copy-embed="${key}">Copy</button></div>`;
  return `<section class="drawer-section embed-section"><h3>Embed or cite this bill</h3><p>Show this bill's latest status on your own site or post. The badge updates with each data run and links back here.</p><p><img class="embed-badge" loading="lazy" src="${esc(badgePath(String(bill.id)))}" alt="${esc(`${bill.number} status`)}" height="20"></p>${field('html', 'HTML')}${field('markdown', 'Markdown')}${field('citation', 'Citation')}</section>`;
}
