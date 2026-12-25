// One bill in a list (#31): number, what it does, its caption, then a line of notes. Every list of bills uses it except
// the explorer and watchlist (their cards carry filters, companions and the watch button) and Home's news-style rows.
import {esc} from '../../core/dom.js';
import {billHref} from '../../core/links.js';
import {agencyName, realAgencies} from '../../core/labels.js';
import {lastActionInfo, openLinkHtml} from '../../taxonomy.js';

const AI_BADGE='<span class="ai-badge" title="Written by Luna, the AI model that reads each bill’s full text; not official.">AI</span>';
export const shortAgency=id=>agencyName(id).replace(/^Texas /,'').replace(/ Department of /,' · ');

// `action`: what happened, as text; without it the last action shows as a tag once the bill has moved past filing.
// `by` and `who`: HTML the caller has already escaped (member links). `places`: plain text. `agencies`: name up to two.
export function billRow(b,{action='',by='',who=[],places=[],agencies=false}={}){
  const brief=typeof b.headline==='string'&&b.headline?b.headline:'',last=action?null:lastActionInfo(b);
  const title=openLinkHtml(b.id,billHref(b.id),'bill-title-link',b.title);
  const tag=(text,kind='')=>`<span class="tag${kind&&` ${kind}`}">${esc(text)}</span>`;
  const meta=[action?`<span class="row-action">${esc(action)}</span>`:'',by?`<span class="row-by">by ${by}</span>`:'',
    ...who.map(w=>`<span class="row-who">${w}</span>`),...places.map(p=>tag(p,'row-place')),...b.topics.slice(0,3).map(t=>tag(t)),
    ...(agencies?realAgencies(b).slice(0,2).map(a=>tag(shortAgency(a.id),'agency')):[]),
    last&&last.label!=='Filed'?tag(last.label):''].join('');
  return `<article class="bill-row" data-bill-id="${esc(b.id)}"><p class="bill-row-head">${openLinkHtml(b.id,billHref(b.id),'bill-number',b.number)} ${brief?`<span class="bill-row-brief">${esc(brief)}</span> ${AI_BADGE}`:title}</p>`
    +`${brief?`<p class="bill-row-caption" title="${esc(b.title)}">${title}</p>`:''}${meta?`<div class="bill-row-meta">${meta}</div>`:''}</article>`;
}
// Rows in their frame; '' for none.
export const billRows=rows=>rows.length?`<div class="bill-rows">${rows.join('')}</div>`:'';
