// County pages (#63): /counties and /county/<slug>. The same lists the data run writes (scripts/atlas/feeds/counties.py):
// bills that name the county or a city in it, bills whose own population limits reach it, and its legislators.
import {state} from '../../core/state.js';
import {esc} from '../../core/dom.js';
import {countyBySlug, countyPath} from '../../core/counties.js';
import {districtPath} from '../../core/districts.js';
import {countyDistricts, membersFor, gazetteer, areaReasons} from '../../geo.js';
import {newestFirst} from '../../taxonomy.js';
import {memberHref} from '../../core/links.js';
import {memberTitle} from '../members/names.js';
import {districtTables} from '../members/view.js';
import {nearRow} from '../near/view.js';
import {loadBrackets} from '../brackets/view.js';
import {bracketTest} from '../brackets/model.js';
import {renderContent} from '../../core/router.js';

const BRACKET_STATUS=['new','changed'];  // The bill's own limits, not quoted or struck law.
const head=(over,title,sub)=>`<div class="section-head"><div><div class="section-overline">${esc(over)}</div><h2>${esc(title)}</h2></div>${sub?`<span class="subtitle">${esc(sub)}</span>`:''}</div>`;
const plural=(n,word)=>`${n} ${word}${n===1?'':'s'}`;

// The county on screen, by its slug, once the district tables are here.
export function currentCounty(){
  const t=districtTables();
  return t?countyBySlug(Object.keys(t.counties||{}),state.countySlug):null;
}
export const countyTitle=()=>{const c=currentCounty();return c?`${c} County`:null};

// Bill id -> the test, for the bill's own county limits that list this county (40 or fewer counties).
export function countyBrackets(county,brackets){
  const out=new Map(),want=`${county} County`;
  for(const [id,entry] of Object.entries(brackets?.bills||{})){
    for(const c of Array.isArray(entry?.c)?entry.c:[]){
      if(!c||!BRACKET_STATUS.includes(c.s)||c.k!=='county'||c.rel||c.census||!Array.isArray(c.p))continue;
      if(c.p.some(g=>brackets.places?.[g]?.[0]===want)&&!out.has(id))out.set(id,bracketTest(c.t));
    }
  }
  return out;
}
export function countyData(county,tables){
  const area={counties:[county],exact:true},gaz=gazetteer(tables);
  const named=state.bills.map(bill=>({bill,notes:(areaReasons(bill,area,gaz)||[]).map(r=>r.text)})).filter(x=>x.notes.length);
  const tests=state.brackets?countyBrackets(county,state.brackets):new Map();
  const caught=state.bills.filter(b=>tests.has(b.id)).map(bill=>({bill,notes:[]}));
  const order=(a,b)=>newestFirst(a.bill,b.bill);
  return {named:named.sort(order),caught:caught.sort(order),tests};
}
function membersMarkup(county,tables){
  const d=countyDistricts(tables,county);
  if(!d)return '';
  const rows=[];
  for(const chamber of ['house','senate'])for(const {district,share} of d[chamber])for(const m of membersFor(state.roster,chamber,district)){
    const name=m.code?`<a class="text-link" href="${esc(memberHref(m.code))}">${esc(memberTitle(m))}</a>`:esc(memberTitle(m));
    rows.push(`<li>${name}, <a class="text-link" href="${esc(districtPath(chamber,district))}">${chamber==='house'?'House':'Senate'} District ${esc(district)}</a>${share<0.999?` <small>(${Math.round(share*100)}% of the county)</small>`:''}</li>`);
  }
  return rows.length?`<section class="near-group"><h3>Legislators</h3><ul class="county-members">${rows.join('')}</ul></section>`:'';
}
export function countyMarkup(){
  const tables=districtTables();
  if(!tables)return head('COUNTY','Loading the county…','');
  const county=currentCounty();
  if(!county)return head('COUNTY','No such Texas county','')+`<p class="review-empty" data-not-found>This address names no Texas county. <a class="text-link" href="/counties">See every county</a>.</p>`;
  if(!state.brackets)loadBrackets().then(()=>{if(state.view==='county')renderContent()});
  const d=countyData(county,tables),label=`${county} County`;
  const rows=list=>list.length?`<div class="near-rows">${list.map(r=>nearRow(r,{area:{counties:[county]}})).join('')}</div>`:'';
  const caught=d.caught.map(r=>({bill:r.bill,notes:[`Counties with a population ${/^between /i.test(d.tests.get(r.bill.id))?'':'of '}${d.tests.get(r.bill.id)}`]}));
  return head('COUNTY',label,'Texas House and Senate, 90th Legislature')
    +membersMarkup(county,tables)
    +`<section class="near-group"><h3>Bills that name ${esc(label)} <span class="near-count">${d.named.length}</span></h3>${rows(d.named)||`<p class="review-empty">No bill names ${esc(label)} or a city in it yet.</p>`}</section>`
    +`<section class="near-group"><h3>Bills aimed at counties of its size <span class="near-count">${d.caught.length}</span></h3><p>Texas often aims a law at certain counties by population. These bills add or change a population limit that ${esc(label)} meets under the 2020 Census.</p>${state.brackets?rows(caught)||'<p class="review-empty">None yet.</p>':'<p class="review-empty">Loading the population limits…</p>'}</section>`
    +`<p class="near-hint"><a class="text-link" href="/counties">All Texas counties</a> · <a class="text-link" href="/near-you">Find your own legislators</a></p>`;
}
export function countiesMarkup(){
  const tables=districtTables();
  if(!tables)return head('COUNTIES','Loading the counties…','');
  const gaz=gazetteer(tables);
  const names=Object.keys(tables.counties||{}).sort();
  const counts=new Map(names.map(n=>[n,0]));
  for(const bill of state.bills){
    for(const r of areaReasons(bill,{counties:names,exact:false},gaz)||[])if(r.county)counts.set(r.county,counts.get(r.county)+1);
  }
  return head('COUNTIES','Texas counties','Bills that name each county, and its legislators')
    +`<ul class="county-list">${names.map(n=>`<li><a class="text-link" href="${esc(countyPath(n))}">${esc(n)} County</a>${counts.get(n)?` <small>(${plural(counts.get(n),'bill')})</small>`:''}</li>`).join('')}</ul>`;
}
