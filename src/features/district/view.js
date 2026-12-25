// District pages (#39): /districts and /district/<chamber>/<n>. The same page the data run writes
// (scripts/atlas/feeds/districts.py): who represents the district, the counties it covers, and that member's bills.
import {state} from '../../core/state.js';
import {esc} from '../../core/dom.js';
import {DISTRICT_COUNT, parseDistrict, districtPath, districtLabel} from '../../core/districts.js';
import {countyPath} from '../../core/counties.js';
import {membersFor} from '../../geo.js';
import {memberHref} from '../../core/links.js';
import {memberTitle, tenurePill} from '../members/names.js';
import {districtTables, memberData} from '../members/view.js';
import {followButton} from '../follows/view.js';
import {nearRow} from '../near/view.js';
import {billRows} from '../bills/row.js';
import {tenureTag, newestFirst} from '../../taxonomy.js';

const SHOWN=50;  // The rest are on the member page.
const head=(over,title,sub)=>`<div class="section-head"><div><div class="section-overline">${esc(over)}</div><h2>${esc(title)}</h2></div>${sub?`<span class="subtitle">${esc(sub)}</span>`:''}</div>`;

export const currentDistrict=()=>parseDistrict(state.districtKey);
export const districtTitle=()=>{const d=currentDistrict();return d?districtLabel(...d):null};
// The coded members serving a district (normally one).
export const districtMembers=(chamber,n)=>membersFor(state.roster,chamber,n).filter(m=>m.code).sort((a,b)=>a.code.localeCompare(b.code));
// [county, share of the county in the district], whole counties first, then by name.
export function districtCounties(tables,chamber,n){
  const counties=tables?.districts?.[chamber]?.[String(n)]?.counties||{};
  return Object.entries(counties).filter(([,s])=>typeof s==='number').sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0]));
}
// A member's bills, every role, newest action first: [{bill, notes: [role]}].
export function districtBills(m){
  return Object.entries(memberData(m)).flatMap(([role,rows])=>rows.map(r=>({bill:r.bill,notes:[role]})))
    .sort((a,b)=>newestFirst(a.bill,b.bill));
}
function memberMarkup(m){
  const bills=districtBills(m),more=bills.length>SHOWN?`<p class="near-hint"><a class="text-link" href="${esc(memberHref(m.code))}">All ${bills.length} of their bills →</a></p>`:'';
  return `<div class="info-callout member-profile"><div><strong><a class="text-link" href="${esc(memberHref(m.code))}">${esc(memberTitle(m))}</a></strong><p>${esc(m.party||'Party not recorded')}${tenureTag(m)?` · ${tenurePill(m)} ${esc(tenureTag(m).detail)}`:''}</p></div><div class="tools-row">${followButton(m)}</div></div>`
    +`<section class="near-group"><h3>Bills by ${esc(memberTitle(m))} <span class="near-count">${bills.length}</span></h3>${bills.length?`${billRows(bills.slice(0,SHOWN).map(r=>nearRow(r)))}${more}`:'<p class="review-empty">No bills by this member in this snapshot yet.</p>'}</section>`;
}
export function districtMarkup(){
  const d=currentDistrict();
  if(!d)return head('DISTRICT','No such Texas district','')+`<p class="review-empty" data-not-found>This address names no Texas House or Senate district. <a class="text-link" href="/districts">See every district</a>.</p>`;
  const [chamber,n]=d,label=districtLabel(chamber,n);
  if(!state.roster)return head('DISTRICT',label,'')+`<div class="info-callout callout-warn">The member roster could not be loaded, so who represents this district is not shown right now. Try again later.</div>`;
  const members=districtMembers(chamber,n),tables=districtTables();
  const counties=tables?districtCounties(tables,chamber,n):null;
  const countyList=counties===null?'<p class="near-hint">Loading the district’s counties…</p>'
    :counties.length?`<ul class="county-members">${counties.map(([c,s])=>`<li><a class="text-link" href="${esc(countyPath(c))}">${esc(c)} County</a>${s<0.999?` <small>(part: ${Math.round(s*100)}% of the county)</small>`:''}</li>`).join('')}</ul>`:'';
  return head('DISTRICT',label,'90th Legislature')
    +(members.length?members.map(memberMarkup).join(''):`<p class="review-empty">No member is listed for ${esc(label)} yet.</p>`)
    +(countyList?`<section class="near-group"><h3>Counties${counties?` <span class="near-count">${counties.length}</span>`:''}</h3>${countyList}</section>`:'')
    +`<p class="near-hint"><a class="text-link" href="/districts">All Texas House and Senate districts</a> · <a class="text-link" href="/near-you">Find your own district</a></p>`;
}
export function districtsMarkup(){
  const list=chamber=>{
    const rows=[];
    for(let n=1;n<=DISTRICT_COUNT[chamber];n++){
      const who=state.roster?districtMembers(chamber,n).map(m=>m.full_name||m.display_name).join(', '):'';
      rows.push(`<li><a class="text-link" href="${esc(districtPath(chamber,n))}">District ${n}</a>${who?`: ${esc(who)}`:''}</li>`);
    }
    return `<section class="near-group"><h3>${chamber==='house'?'Texas House':'Texas Senate'} <span class="near-count">${DISTRICT_COUNT[chamber]}</span></h3><ul class="district-list">${rows.join('')}</ul></section>`;
  };
  return head('DISTRICTS','Texas legislative districts','Who represents each, in the 90th Legislature')+list('house')+list('senate');
}
