// The static page a server-rendered shell put on screen, and whether the app should keep it until its view is ready.
// Pure functions: no DOM access, so the node tests can import this file directly.
const BILL_ID = /^(HB|SB|HJR|SJR|HCR|SCR|HR|SR)[1-9]\d{0,4}$/;
const MEMBER_CODE = /^A\d{3,5}$/;
const ABOUT = new Set(['method', 'saving', 'data']);  // About pages with a static copy (view names).
const AGENCY_ID = /^[a-z0-9][a-z0-9-]{0,40}$/;
const TOPIC_SLUG = /^[a-z0-9][a-z0-9-]{0,79}$/;
const LAW_CODE = /^[A-Z]{2}$/;
// Views with one static page each, by view name ('all' is the explorer at /explorer).
const PAGES = new Set(['home', 'today', 'laws', 'priority', 'agencies', 'review', 'all', 'bills', 'counties', 'districts', 'articles']);
const RANGE = /^(HJR|SJR|HCR|SCR|HB|SB|HR|SR)-(1|[1-9]\d{0,2}00)$/;  // core/ranges.js RANGE_KEY.
const COUNTY = /^[a-z]+(?:-[a-z]+)*$/;  // core/counties.js COUNTY_SLUG.
const DISTRICT = /^(house|senate)-[1-9]\d{0,2}$/;  // core/districts.js DISTRICT_KEY.
const WEEK = /^20\d{2}-\d{2}-\d{2}$/;  // core/weeks.js: the week's Monday.

export function parseStaticView(value){
  const text=typeof value==='string'?value:'';
  const at=text.indexOf(':');
  if(at<0)return null;
  const kind=text.slice(0,at),key=text.slice(at+1);
  if(kind==='bill')return BILL_ID.test(key)?{kind,key}:null;
  if(kind==='member')return MEMBER_CODE.test(key)?{kind,key}:null;
  if(kind==='about')return ABOUT.has(key)?{kind,key}:null;
  if(kind==='page')return PAGES.has(key)?{kind,key}:null;
  if(kind==='agency')return AGENCY_ID.test(key)?{kind,key}:null;
  if(kind==='topic')return TOPIC_SLUG.test(key)?{kind,key}:null;
  if(kind==='code')return LAW_CODE.test(key)?{kind,key}:null;
  if(kind==='range')return RANGE.test(key)?{kind,key}:null;
  if(kind==='county')return COUNTY.test(key)?{kind,key}:null;
  if(kind==='district')return DISTRICT.test(key)?{kind,key}:null;
  if(kind==='article')return TOPIC_SLUG.test(key)?{kind,key}:null;  // The same shape as a topic's.
  if(kind==='guide')return TOPIC_SLUG.test(key)?{kind,key}:null;
  if(kind==='week')return WEEK.test(key)?{kind,key}:null;
  if(kind==='law'||kind==='chapter')return key?{kind,key}:null;
  return null;
}

export function staticMatches(sv,p){
  if(!sv||!p)return false;
  if(sv.kind==='bill')return p.bill===sv.key;
  if(sv.kind==='member')return p.member===sv.key;
  if(sv.kind==='about'||sv.kind==='page')return p.view===sv.key;
  if(sv.kind==='agency')return p.agency===sv.key;
  if(sv.kind==='topic')return p.topic===sv.key;
  if(sv.kind==='code')return p.view==='lawcode'&&p.lawCode===sv.key;
  if(sv.kind==='range')return p.view==='billrange'&&p.range===sv.key;
  if(sv.kind==='county')return p.view==='county'&&p.county===sv.key;
  if(sv.kind==='district')return p.view==='district'&&p.district===sv.key;
  if(sv.kind==='article')return p.view==='article'&&p.article===sv.key;
  if(sv.kind==='guide')return p.view==='guide'&&p.guide===sv.key;
  if(sv.kind==='week')return p.view==='week'&&p.week===sv.key;
  return p.statute===sv.key;
}

export function takeover(sv,{loaded,matches}){
  if(!sv)return 'none';
  if(!loaded)return 'keep';
  return 'replace';
}
