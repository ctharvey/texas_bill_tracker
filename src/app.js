import {homeMarkup, refreshHome, todayRow} from './features/home/view.js';
import {sessionLabel} from './features/home/rows.js';
import {reviewParts, reviewLookupHtml, reviewMarkup} from './features/review/view.js';
import {companionsOf} from './features/companions/view.js';
import {todayMarkup} from './features/today/view.js';
import {validSchedule} from './features/hearings/model.js';
import {memberTitle} from './features/members/names.js';
import {saveNear, nearLocate, nearAddress, nearMarkup} from './features/near/view.js';
import {memberMarkup} from './features/members/view.js';
import {agencyMarkup, topicMarkup, groupTitle} from './features/groups/view.js';
import {followButton} from './features/follows/view.js';
import {followingMarkup} from './features/searches/view.js';
import {handleSaveClick, importWatchlist} from './features/watchlist/actions.js';
import {MOVE_FROM, renderMoveBanner, startMove, receiveArrivingMove, movePreviousKey} from './features/move/flow.js';
import {cardVersions, fillBillPage} from './features/bill/page.js';
import {listStore, sync, toggleFollow, changeSearch, saveCurrentSearch, toggleLawFollow, changeWatch, setupSync, openSyncLink} from './features/sync/lists.js';
import {exportCsv} from './features/explorer/csv.js';
import {importFile} from './features/explorer/import.js';
import {options} from './features/explorer/controls.js';
import {agenciesMarkup, filterAgencyCards, showAgencyChoices, hideAgencyChoices, setAgencySort, pickAgency, handleAgencyKeydown} from './features/agencies/view.js';
import {clearFilter, explorerMarkup, drawResults, PREVIEW_WIDE, preview, showPreview, closePreview, stepPreview, showMoreLaws, toggleLawChanged, setLawCode} from './features/explorer/view.js';
import {statuteLabel, isChapterKey, chapterWord, LAW_CODE_NAMES} from './features/statutes/model.js';
import {HOME_TITLE, HOME_DESCRIPTION, billHead, memberHead, groupHead, lawHead, chapterHead, headingHead, lawsHead, lawCodeHead, billsHead, rangeHead, countiesHead, countyHead, districtsHead, districtHead, weekHead, articleHead} from './core/head.js';
import {loadStatutes, statuteMarkup} from './features/statutes/view.js';
import {lawsMarkup, lawCodeMarkup, lawCodeTitle} from './features/lawcodes/view.js';
import {articlesMarkup, articleMarkup, articleTitle, currentArticle} from './features/articles/view.js';
import {guideMarkup, guideTitle, currentGuide} from './features/guides/view.js';
import {transcriptsMarkup, transcriptMarkup, currentTranscript, afterTranscriptMarkup, setTranscriptQuery, clearTranscriptSearch, showTranscriptContext, noteTranscriptView} from './features/transcripts/view.js';
import {transcriptTitle} from './features/transcripts/model.js';
import {stageFiles} from './features/stages/view.js';
import {priorityMarkup} from './features/priority/view.js';
import {billsIndexMarkup, rangeMarkup, rangeTitle} from './features/ranges/view.js';
import {TYPE_NAME} from './core/ranges.js';
import {routeForView} from './core/routes.js';
import {countiesMarkup, countyMarkup, countyTitle} from './features/county/view.js';
import {districtsMarkup, districtMarkup, districtTitle} from './features/district/view.js';
import {weekMarkup, weekTitle} from './features/week/view.js';
import {weekLabel} from './core/weeks.js';
import {exportMarkup} from './features/export/view.js';
import {methodMarkup} from './features/pages/method.js';
import {savingMarkup} from './features/pages/saving.js';
import {dataMarkup} from './features/pages/data.js';
import {ABOUT_HEADINGS, PAGE_HEADINGS} from './features/pages/headings.js';
import {setupDisclaimer} from './features/pages/dialogs.js';
import {copyForAi, copyPageForAi} from './features/ai/view.js';
import {setupThemePicker, setupModePicker, savedTheme} from './features/theme/view.js';
import {setupEasterEggs} from './features/easter/view.js';
import {state, runtime} from './core/state.js';
import {parseStaticView, staticMatches, takeover} from './core/static_page.js';
import {stampText} from './core/format.js';
import {$, esc, toast} from './core/dom.js';
import {copyText, download} from './core/copy.js';
import {SORTS, todayDay} from './core/labels.js';
import {lastPath, goTo, navigate, FILTERED_VIEWS, switchFilters, applyLocation, openBillPage, leaveBillPage, persistState, refreshHead} from './core/location.js';
import {timeoutSignal, loadShardedMap, httpError} from './core/net.js';
import {registerView, setFallbackView, viewHeading, renderView, setRenderContent, setExplorerHooks, setSyncHooks} from './core/router.js';
import {onClick, clickOn, dispatchClick} from './core/dispatch.js';
import {STORAGE_OK, readJson, loadSaved} from './core/storage.js';
import {FILTER_DEFAULTS, parseHash, buildHash, pickFilters, sameFilters, cleanFilters, profileFile, parseProfileFile, cleanFollows, MAX_FOLLOWS,
  cleanSearches, newSearchId, searchName, searchFitsSync, MAX_SEARCHES, parseLocation, buildUrl, shareUrl, isAppPath, syncLinkUrl, nextScope} from './prefs.js';
import {heldFile, heldCount, previousLinks} from './core/move.js';
import {NEAR_KEY, cleanNear, countyDistricts, memberByCode} from './geo.js';
import {applyLunaTags, applyLunaExtras, isListedAgency, attachMembers, reviewProgress, assessHearing, snapshotAgeHours, normalizeBill, cardClickOpens, activityOn} from './taxonomy.js';

setRenderContent(renderContent);  // features redraw through core/router.js's renderContent
setExplorerHooks({renderResults,persistState});
setSyncHooks({renderOverview,refreshHome,renderMoveBanner,setView});
loadSaved();

const normalized=normalizeBill;

// The live snapshots first (the smaller bills-app.json, then bills.json), the bundled copy last. A timeout on
// bills-app.json means the server is slow: skip bills.json and go straight to the bundled copy.
async function loadSnapshot(fetchImpl=fetch, normalize=normalized, signal=timeoutSignal, httpErr=httpError){
  const sources=[['./live/bills-app.json',15000],['./live/bills.json',15000],['./data/bills.json',7500]];
  for(let i=0;i<sources.length;i++){
    const [path,ms]=sources[i], live=path.startsWith('./live/');
    try{
      const response=await fetchImpl(path,{cache:'no-cache',signal:signal(ms)});
      if(!response.ok)throw httpErr(response);
      const candidate=await response.json();
      if(candidate.session!=='90R'||!Array.isArray(candidate.bills)||!candidate.bills.length)throw Error('Invalid bill snapshot');
      if(live&&(candidate.data_mode!=='official-ftp'||candidate.bills.length<1000))throw Error('Live snapshot failed validation');
      const bills=candidate.bills.map(raw=>normalize(raw,candidate.author_profiles)).filter(Boolean);
      if(!bills.length)throw Error('No valid bills in snapshot');
      return {data:candidate,bills,label:live?'Live server snapshot':'Bundled fallback snapshot'};
    }catch(error){
      console.warn(`Bill source unavailable: ${path}`,error.message);
      if(i===0&&(error?.name==='TimeoutError'||error?.name==='AbortError'))i++;  // straight to the bundled copy
    }
  }
  return null;
}

async function init(){
  // Which static page a server-rendered shell put on screen, if any; it stays until this app's view is ready.
  runtime.staticView=parseStaticView($('#dynamic-content')?.dataset.staticView);
  registerViews();
  registerClicks();
  // A move window answers its opener at once (the opener times out otherwise) and applies once the app is ready.
  const arrivingMove=Boolean(MOVE_FROM)&&location.hash==='#move';
  if(arrivingMove)try{history.replaceState(null,'',location.pathname+location.search)}catch{}
  let booted;const bootReady=new Promise(r=>{booted=r});
  if(arrivingMove)receiveArrivingMove(bootReady);
  const now=new Date();
  $('.day-box').textContent=new Intl.DateTimeFormat('en-US',{day:'2-digit',timeZone:'America/Chicago'}).format(now);
  $('.heading-date strong').textContent=new Intl.DateTimeFormat('en-US',{month:'short',year:'numeric',timeZone:'America/Chicago'}).format(now).toUpperCase();
  $('.heading-date small').textContent=sessionLabel(todayDay());
  let lunaReady=null;
  try {
    // Bills, the roster and the review status load together; Luna's files (about 1 MB) follow the bills and are
    // applied after the first render, so a slow phone sees the bills first instead of waiting for everything.
    const rosterReady=loadRoster(),statusReady=loadReviewStatus();
    loadSchedule().then(applySchedule);
    // The server's hourly live snapshot is preferred; the bundled copy is the fallback.
    const loaded=await loadSnapshot();
    if(!loaded)throw Error('Unable to load bill snapshot');
    const {data,bills:loadedBills,label}=loaded;
    data.loaded_from=label;
    state.lunaPending=true;
    lunaReady=fetchLuna().then(luna=>({luna,base:loadedBills}));
    state.roster=await rosterReady;
    await statusReady;
    state.meta=data;
    state.bills=state.roster?loadedBills.map(b=>attachMembers(b,state.roster)):loadedBills;
  }catch(error){
    state.meta={data_mode:'unavailable',coverage_note:'The current dataset could not be loaded. Use Data & imports to load a local CSV or JSON file.'};
  }
  document.addEventListener('click',dispatchClick);
  document.addEventListener('change',handleChange);
  document.addEventListener('input',handleInput);
  document.addEventListener('submit',e=>{if(e.target.id==='near-address-form'){e.preventDefault();nearAddress($('#near-address')?.value)}
    if(e.target.id==='home-search-form'){e.preventDefault();goTo(buildHash('all',{query:$('#home-search').value.trim()}))}
    if(e.target.id==='review-lookup-form'){e.preventDefault();const id=$('#review-lookup-result [data-open]')?.dataset.open;if(id)openBillPage(id,true)}
    const form=e.target.closest?.('[data-search-rename-form]');
    if(form){e.preventDefault();const s=state.searches.find(x=>x.id===form.dataset.searchRenameForm),name=form.elements.name.value.trim().slice(0,80);
      if(s&&name&&name!==s.name)changeSearch('save-search',{...s,name});state.renamingSearch=null;renderContent()}});
  document.addEventListener('focusin',event=>{
    if(event.target.id==='filter-agency')showAgencyChoices('');
  });
  document.addEventListener('toggle',e=>{if(e.target.id==='more-filters')state.moreFiltersOpen=e.target.open;if(e.target.id==='watch-save')state.watchSaveOpen=e.target.open;if(e.target.id==='watch-filters')state.watchFiltersOpen=e.target.open},true);
  document.addEventListener('click',e=>{const m=$('#share-menu');if(m?.open&&(!m.contains(e.target)||e.target.closest('.share-panel button')))setTimeout(()=>{m.open=false})});
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape'&&preview.id&&!$('#bill-preview')?.hidden){closePreview();return}
    if(event.key==='Escape'&&$('.sidebar').classList.contains('nav-open')){setNavOpen(false);$('#nav-more').focus()}
    if(event.target.id==='filter-agency'&&handleAgencyKeydown(event))return;
  });
  // A sync link pasted into an open tab arrives as a hash change, not a page load.
  window.addEventListener('hashchange',()=>{const key=applyLocation(false);if(key)openSyncLink(key)});
  // Back and Forward between paths (or queries) fire popstate but not hashchange.
  window.addEventListener('popstate',()=>{if(location.pathname+location.search===lastPath)return;const key=applyLocation(false);if(key)openSyncLink(key)});
  // With <base href="/">, a fragment-only link on a bill page points at the site root: a view link goes through
  // goTo, and an in-page anchor (the skip link) stays on this page.
  document.addEventListener('click',e=>{
    if(e.defaultPrevented||e.button||e.ctrlKey||e.metaKey||e.shiftKey||e.altKey||location.pathname==='/')return;
    const a=e.target.closest?.('a[href^="#"]');if(!a)return;
    const href=a.getAttribute('href'),target=href.length>1&&!href.includes('?')?document.getElementById(href.slice(1)):null;
    e.preventDefault();
    if(target){target.tabIndex=target.tabIndex<0?-1:target.tabIndex;target.focus();target.scrollIntoView();return}
    goTo(href);
  });
  // A link to one of the app's own paths opens in place; a modified click, a new-tab link or a file is left alone.
  document.addEventListener('click',e=>{
    if(e.defaultPrevented||e.button||e.ctrlKey||e.metaKey||e.shiftKey||e.altKey)return;
    const a=e.target.closest?.('a[href^="/"]');if(!a||a.target||a.hasAttribute('download'))return;
    const u=new URL(a.href);if(u.origin!==location.origin||!isAppPath(u.pathname))return;
    e.preventDefault();
    const key=navigate(u.pathname+u.search+u.hash);if(key)openSyncLink(key);
  });
  state.near=cleanNear(readJson(NEAR_KEY),null);
  const located=parseLocation(location.pathname,location.hash,location.search),staticHere=staticMatches(runtime.staticView,located);
  const decision=takeover(runtime.staticView,{loaded:state.meta?.data_mode!=='unavailable',matches:staticHere});
  runtime.keepStatic=decision==='keep';
  // Kept for good (the data did not load): show the saved copy that styles.css holds back while the app loads.
  if(runtime.keepStatic)$('#dynamic-content').dataset.staticKept='';
  // The static page's head is the indexed one: kept while the reader stays at its address (core/head.js).
  runtime.headPath=staticHere?location.pathname:null;
  // A matching static page keeps the reader's place on the first draw; a non-matching one still scrolls to the top.
  runtime.keepScroll=decision!=='none'&&staticHere;
  const syncKey=applyLocation(true);
  viewReady=true;
  setupDisclaimer();
  setupThemePicker(id=>{if(sync.linked?.mode==='edit')sync.record('theme',id)});
  setupModePicker();
  setupEasterEggs();
  setupSync(syncKey);
  booted();if(!arrivingMove)renderMoveBanner();
  if(state.bills.length)loadStatutes();
  if(lunaReady){const snapshot=state.bills;lunaReady.then(({luna,base})=>applyLuna(luna,base,snapshot))}
  // Keep the progress view current while it is open; other views never refetch.
  setInterval(async()=>{
    if(state.view!=='review'||document.visibilityState!=='visible')return;
    const before=state.reviewStatus?.updated_at;await loadReviewStatus();
    if(state.view==='review'&&state.reviewStatus?.updated_at!==before){
      const open=[...document.querySelectorAll('.review-group')].map(d=>d.open);
      const box=$('#review-lookup'),typed=box?.value||'',focused=document.activeElement===box,caret=box?.selectionStart??null;
      renderOverview();renderContent();
      document.querySelectorAll('.review-group').forEach((d,i)=>{if(i<open.length)d.open=open[i]});
      const again=$('#review-lookup');
      if(again&&typed){again.value=typed;$('#review-lookup-result').innerHTML=reviewLookupHtml(typed)}
      if(again&&focused){again.focus();if(caret!==null)again.setSelectionRange(caret,caret)}
    }
  },60000);
}

// ---- The address and remembered filters: src/core/location.js ----
// ---- Moving saved data from the old address: src/features/move/flow.js ----
async function loadRoster(){
  for(const url of ['./live/members.json','./data/members.json']){
    try{
      const response=await fetch(url,{cache:'no-cache',signal:timeoutSignal(7500)});
      if(!response.ok)throw httpError(response);
      const roster=await response.json();
      if(roster?.format!=='texas-bill-members-v1'||!roster.members||typeof roster.members!=='object'||Array.isArray(roster.members))throw Error('Unrecognized roster format');
      return roster;
    }catch(error){console.warn(`Member roster unavailable: ${url}`,error.message)}
  }
  return null;
}
// Today's hearings and floor calendars. Nothing waits on this file, so it arrives after the first render.
async function loadSchedule(){
  try{
    const response=await fetch('./live/today.json',{cache:'no-cache',signal:timeoutSignal(15000)});
    if(!response.ok)throw httpError(response);
    const schedule=validSchedule(await response.json());
    if(!schedule)throw Error('Unrecognized schedule format');
    return schedule;
  }catch(error){console.warn('Hearing schedule unavailable: ./live/today.json',error.message);return null}
}
// The schedule arrives after the first render: redraw Today or Home, at the same scroll position, when one is up.
function applySchedule(schedule){
  if(!schedule)return;
  state.schedule=schedule;
  if(!viewReady||(state.view!=='home'&&state.view!=='today'))return;
  const y=window.scrollY;
  if(state.view==='home')refreshHome();else renderContent();
  if(y)window.scrollTo({top:y,behavior:'instant'});
}
// Luna's tags, extras, related bills, audit and updates, fetched together. Nothing waits on them, so the limit is
// longer than the bills' 7.5 seconds were: a slow phone gets Luna's data late rather than not at all.
async function fetchLuna(){
  const isMap=o=>o&&typeof o==='object'&&!Array.isArray(o);
  const load=async(name,format,valid)=>{
    try{
      const response=await fetch(`./live/luna/${name}.json`,{cache:'no-cache',signal:timeoutSignal(20000)});
      if(!response.ok)throw httpError(response);
      const body=await response.json();
      if(body?.format!==format||!valid(body))throw Error(`Unrecognized ${name} format`);
      return body;
    }catch(error){console.warn(`Luna ${name} unavailable`,error.message);return null}
  };
  const sharded=(name,format)=>loadShardedMap('./live/luna',name,format).catch(error=>{
    console.warn(`Luna ${name} shards unavailable`,error.message);return load(name,format,x=>isMap(x.bills))});
  const [tags,extras,related,audit,updates]=await Promise.all([
    sharded('tags','texas-bill-luna-tags-v1'),
    sharded('extras','texas-bill-luna-extras-v1'),
    load('related','texas-bill-related-v1',x=>isMap(x.bills)),
    load('audit','texas-bill-luna-audit-v1',x=>true),
    load('updates','texas-bill-luna-updates-v1',x=>Array.isArray(x.updates))]);
  return {tags,extras,related,audit,updates};
}
// Rebuild the bills from the loaded snapshot in the original order (tags, extras, then members) and redraw.
// A local import that replaced the snapshot meanwhile is kept: imported rows never carried Luna's data.
function applyLuna({tags,extras,related,audit,updates},base,snapshot){
  state.lunaPending=false;
  state.luna=tags?{...tags,agencies:Object.fromEntries(Object.entries(isPlainMap(tags.agencies)?tags.agencies:{}).filter(([id])=>isListedAgency(id)))}:null;
  state.related=related;state.audit=audit;state.lunaUpdates=updates;
  if(state.bills===snapshot){
    let bills=base;
    if(tags)bills=bills.map(b=>Object.hasOwn(tags.bills,b.id)&&isPlainMap(tags.bills[b.id])?applyLunaTags(b,tags.bills[b.id],state.luna.agencies):b);
    if(extras)bills=bills.map(b=>Object.hasOwn(extras.bills,b.id)?applyLunaExtras(b,extras.bills[b.id]):b);
    if(state.roster)bills=bills.map(b=>attachMembers(b,state.roster));
    state.bills=bills;
  }
  const y=window.scrollY,key=focusKey();
  renderNotice();renderOverview();
  // Someone typing a search keeps the box they are typing in; only the results redraw.
  // Redrawing an open bill page reuses its stage files already in flight instead of asking for them again.
  stageFiles.reuse=true;
  try{if(document.activeElement?.id==='bill-search'&&FILTERED_VIEWS.has(state.view))renderResults();else renderContent()}finally{stageFiles.reuse=false}
  // A redrawn bill page focuses its heading; put focus back where the reader had it.
  if(key&&document.activeElement?.id==='bill-page-title')document.querySelector(key)?.focus({preventScroll:true});
  if(y)window.scrollTo({top:y,behavior:'instant'});
}
const isPlainMap=o=>Boolean(o)&&typeof o==='object'&&!Array.isArray(o);
async function loadReviewStatus(){
  try{
    // The edge cache keeps this file for minutes whatever the origin says; a 15-second bucket in the query keeps the
    // live run view fresh while still letting the edge share one copy per bucket.
    const response=await fetch(`./live/luna/status.json?t=${Math.floor(Date.now()/15000)}`,{cache:'no-cache',signal:timeoutSignal(7500)});
    if(!response.ok)throw httpError(response);
    const status=await response.json();
    if(status?.format!=='texas-bill-luna-status-v1'||!Array.isArray(status.reviewed))throw Error('Unrecognized status format');
    state.reviewStatus=status;
  }catch(error){console.warn('Review status unavailable',error.message)}
}

function setNavOpen(open){
  $('.sidebar').classList.toggle('nav-open',open);
  const more=$('#nav-more');more.setAttribute('aria-expanded',String(open));more.querySelector('.nav-more-label').textContent=open?'Close':'More';
}
// push=true adds a history entry (opening a bill page), so the browser's Back returns to the page before it.
const PAGE_NAMES={home:'Home',all:'Bill explorer',watchlist:'Watchlist',following:'Following',today:'Today',local:'Near you',member:'Legislator',agency:'Agency',topic:'Topic',statute:'Section of law',laws:'Texas law',lawcode:'Texas code',agencies:'Agency index',review:'Review progress',method:'How it works',saving:'Saving your info',export:'Export your saved info',data:'Data & imports',priority:'Priority bills',bills:'Bills by number',billrange:'Bills by number',counties:'Counties',county:'County',districts:'Districts',district:'District',week:'Week',articles:'Articles',article:'Article',guide:'Guide',transcripts:'Hearing transcripts',transcript:'Hearing transcript'};
// The tab title names the page (and the bill or member), so history, tabs and screen readers can tell views apart.
function namedHeading(view){
  if(view==='member'){const m=memberByCode(state.roster,state.memberCode);return m?esc(memberTitle(m)):null}
  if(view==='agency'||view==='topic'){const t=groupTitle(view);return t?esc(t):null}
  if(view==='statute'&&state.statuteKey&&state.statutes)return esc(statuteLabel(state.statuteKey,state.statutes.codes));
  if(view==='lawcode'){const t=lawCodeTitle();return t?esc(t):null}
  if(view==='billrange'){const t=rangeTitle();return t?esc(t):null}
  if(view==='county'){const t=countyTitle();return t?esc(t):null}
  if(view==='district'){const t=districtTitle();return t?esc(t):null}
  if(view==='week'){const t=weekTitle();return t?esc(t):null}
  if(view==='article'){const t=articleTitle();return t?esc(t):null}
  if(view==='guide')return esc(guideTitle());
  if(view==='transcript'){const d=currentTranscript();return esc(d?transcriptTitle(d):'Hearing transcript')}
  return null;
}
// The subtitle names what a law page shows (a section, a chapter or article, the Constitution); null keeps the view's.
function namedSubtitle(view){
  const key=view==='statute'?state.statuteKey:null,cn=key?key.startsWith('CN '):view==='lawcode'&&state.lawCode==='CN';
  const tail=' and the bills in the 90th Legislature that would change it.';
  if(key&&isChapterKey(key))return (cn?'An article of the Texas Constitution':'A chapter of Texas law')+tail;
  if(key&&cn)return 'A section of the Texas Constitution'+tail;
  if(view==='lawcode'&&cn)return 'Every article of the Texas Constitution, and the ones bills in the 90th Legislature would change.';
  if(view==='guide')return currentGuide()?.summary||null;
  return null;
}
function refreshNamedHeading(){
  const h=namedHeading(state.view),el=$('#page-title');
  if(!h||!el||el.innerHTML===h)return;
  el.innerHTML=h;refreshHead();
}
// The view's title and description in the static pages' format (core/head.js); description null keeps the route's.
function pageHead(view){
  if(view==='home')return {title:HOME_TITLE,description:HOME_DESCRIPTION};
  const bill=view==='bill'?state.bills.find(b=>b.id===state.openBill):null;
  if(bill)return billHead(bill.number,bill.caption||bill.title,bill.headline,bill);
  const member=view==='member'?memberByCode(state.roster,state.memberCode):null;
  if(member)return memberHead(memberTitle(member),member.chamber,member.district);
  const group=view==='agency'||view==='topic'?groupTitle(view):null;
  if(group)return groupHead(view,group);
  if(view==='statute'&&state.statuteKey&&state.statutes){
    const key=state.statuteKey,[code,number]=key.split(' '),name=code==='CN'?LAW_CODE_NAMES.CN:state.statutes.codes?.[code]||LAW_CODE_NAMES[code]||code;
    return isChapterKey(key)?chapterHead(name,number,state.statutes.chapters?.[key]?.h||'',chapterWord(code))
      :lawHead(name,code,number,state.statutes.sections?.[key]?.h||'');
  }
  if(view==='laws')return lawsHead();
  if(view==='bills')return billsHead();
  if(view==='billrange'&&rangeTitle())return rangeHead(rangeTitle(),TYPE_NAME[state.billRange.split('-')[0]]);
  if(view==='counties')return countiesHead();
  if(view==='county'&&countyTitle())return countyHead(countyTitle());
  if(view==='districts')return districtsHead();
  if(view==='district'&&districtTitle())return districtHead(districtTitle());
  if(view==='lawcode'&&LAW_CODE_NAMES[state.lawCode])return lawCodeHead(LAW_CODE_NAMES[state.lawCode]);
  if(view==='week'&&weekTitle())return weekHead(weekLabel(state.weekKey));
  const article=view==='article'?currentArticle():null;
  if(article)return articleHead(article.title,article.summary);
  const guide=view==='guide'?currentGuide():null;
  if(guide)return articleHead(guide.title,guide.summary);
  if(view==='transcripts')return {title:'Hearing transcripts',description:null};
  if(view==='transcript'){const d=currentTranscript();return {title:d?transcriptTitle(d):'Hearing transcript',description:null}}
  if(['today','method','saving','data','priority','articles'].includes(view))return headingHead(routeForView(view)?.title||viewHeading(view)[0]);
  return {title:PAGE_NAMES[view]||'Bill explorer',description:null};
}
runtime.pageHead=pageHead;
let viewReady=false;  // Set after the first view is drawn; the first load keeps focus where the browser put it.
function setView(view,push=false,{focus=true}={}){
  switchFilters(view);
  state.view=view;
  noteTranscriptView(view);
  if(view!=='bill')state.openBill=null;
  setNavOpen(false);
  preview.id=null;
  document.querySelectorAll('[data-view]').forEach(el=>{el.classList.toggle('active',el.dataset.view===view);if(el.classList.contains('nav-item')){if(el.dataset.view===view)el.setAttribute('aria-current','page');else el.removeAttribute('aria-current')}});
  const [title,subtitle]=viewHeading(view);  // The tab title is written with the address (persistState).
  $('#page-title').innerHTML=namedHeading(view)||title;$('#page-subtitle').textContent=namedSubtitle(view)||subtitle;
  // A bill page has its own header in place of the page heading.
  $('.page-heading').hidden=view==='bill';
  $('.page-heading').classList.toggle('law-page',view==='statute');
  $('#overview').hidden=!['all','watchlist'].includes(view);
  // A view that actually renders clears the static page it is replacing, so later redraws behave normally.
  if(viewReady&&runtime.keepStatic)runtime.keepStatic=false;
  renderNotice();renderOverview();renderContent();persistState(push);
  // A new view starts at its top; arriving back from a bill, applyLocation restores the old place after this.
  if(viewReady||!runtime.keepScroll)window.scrollTo({top:0,behavior:'instant'});
  // A new view is announced by moving focus to its heading; the bill page focuses its own title.
  if(viewReady&&focus&&view!=='bill'){const h=$('#page-title');if(h){h.tabIndex=-1;h.focus({preventScroll:true})}}
}

function renderNotice(){
  const unavailable=state.meta?.data_mode==='unavailable';
  const imported=state.meta?.data_mode==='local import';
  const fallback=state.meta?.loaded_from==='Bundled fallback snapshot';
  const age=unavailable||imported?null:snapshotAgeHours(state.meta?.generated_at);
  const stale=age!==null&&age>8;
  const ageText=age>=48?`${Math.floor(age/24)} days`:`${Math.floor(age)} hours`;
  const staleCopy=stale?` <strong>Stale: this snapshot is ${ageText} old.</strong> The automated refresh may have stopped; check the official record for current status.`:'';
  const fileName=state.meta?.source_file||String(state.meta?.coverage_note||'').replace(/^Local file:\s*/,'').replace(/\.\s*Imported rows.*$/,'');
  const copy=unavailable?'<strong>Dataset unavailable.</strong> '+esc(state.meta.coverage_note):imported?`<strong>Local file, not official data.</strong> Showing rows imported from ${esc(fileName)}; they have not been verified against the legislature’s published files.`:fallback?`<strong>Showing the bundled copy.</strong><span class="notice-more"> The live dataset could not be loaded, so this is the bundled snapshot generated ${esc(stampText(state.meta.generated_at))}; it may be out of date.${staleCopy}</span>`:stale?`<strong>Bulk-data snapshot may be out of date.</strong> Generated ${esc(stampText(state.meta.generated_at))}.${staleCopy}`:'<strong>Bulk-data snapshot.</strong> Derived from the legislature’s published files; changes may lag the official record.';
  const warn=unavailable||imported||fallback||stale;
  // A healthy live snapshot gets one slim line; anything to be careful about keeps the full box.
  const slim=!warn;
  $('#source-notice').className=`source-notice${warn?' warn':''}${slim?' slim':''}`;
  $('#source-notice').innerHTML=`<span class="notice-icon">${warn?'!':'✓'}</span><div>${slim?'<strong>Bulk-data snapshot</strong> from the legislature’s published files; it may lag the official record.':copy} <a href="/about/data" data-view="data">Coverage & sources →</a></div>`;
  $('#footer-timestamp').textContent=`${imported?'Imported':'Snapshot'}: ${stampText(state.meta?.generated_at)}`;
}

function renderOverview(){
  const bills=state.view==='watchlist'?state.bills.filter(b=>state.watch.has(b.id)):state.bills;
  const scheduled=bills.filter(b=>assessHearing(b).level===3).length;
  const day=new Date().toLocaleDateString('sv-SE',{timeZone:'America/Chicago'});
  const today=bills.filter(b=>b.filed_at===day).length;
  const part=(n,one,many,title)=>`<span title="${title}"><strong>${n.toLocaleString()}</strong> ${n===1?one:many}</span>`;
  $('#overview').innerHTML=[state.view==='watchlist'?part(bills.length,'bill watched','bills watched','Bills on your watchlist'):part(bills.length,'bill in this snapshot','bills in this snapshot','Before any filters'),
    part(today,'filed today','filed today','According to the filing dates in the data'),
    part(scheduled,'hearing scheduled','hearings scheduled','Confirmed by recorded actions')].join('<span aria-hidden="true">·</span>');
  $('#nav-all').textContent=state.bills.length;
  const doneToday=activityOn(state.bills,todayDay()).length,todayCount=$('#nav-today');
  if(todayCount){todayCount.textContent=doneToday;todayCount.hidden=!doneToday}
  $('#nav-watch').textContent=state.watch.size;
  $('#nav-follow').textContent=state.follow.length+state.searches.length;
  const progress=reviewProgress(state.bills.map(b=>b.id),state.reviewStatus,Object.keys(state.luna?.bills||{}));
  $('#nav-review').textContent=progress.reviewed.length+progress.inProgress.length;
}

// A redraw replaces the control that had focus; this finds its replacement so keyboard users keep their place.
const FOCUS_KEYS=['data-watch','data-topic','data-today-topic','data-open','data-clear-filter','data-watch-group','data-bill-jump','data-follow-law'];
function focusKey(){
  const el=document.activeElement;
  if(!el||el===document.body||el.id==='page-title')return null;
  if(el.id)return `#${CSS.escape(el.id)}`;
  const a=FOCUS_KEYS.find(k=>el.hasAttribute(k));
  return a?`${el.tagName.toLowerCase()}[${a}="${CSS.escape(el.getAttribute(a))}"]`:null;
}
function keepFocus(draw){
  const key=focusKey();draw();
  const now=document.activeElement;
  if(key&&(!now||now===document.body))document.querySelector(key)?.focus({preventScroll:true});
}
function renderContent(){
  keepFocus(()=>{
    // While the static page is kept, leave its content alone; the view renders once the app has data.
    if(runtime.keepStatic)return;
    renderView(state.view,$('#dynamic-content'));
    $('#dynamic-content').removeAttribute('data-static-view');
    refreshHead();
  });
  refreshNamedHeading();
}

// Each view's heading and content. Features take theirs over as they move into src/features/.
function registerViews(){
  registerView('home',{heading:PAGE_HEADINGS.home,render:homeMarkup});
  registerView('all',{heading:['See what’s moving.','Track legislation by policy, affected agency, author influence, and its path through the Capitol.'],render:explorerMarkup,after:renderResults});
  registerView('watchlist',{heading:['Your watchlist.','Bills you starred on this device, with a clear view of their movement.'],render:explorerMarkup,after:renderResults});
  registerView('following',{heading:['Following.','Legislators you follow on this device, and every bill they file or sign onto.'],render:followingMarkup});
  registerView('today',{heading:PAGE_HEADINGS.today,render:()=>todayMarkup({todayRow})});
  registerView('local',{heading:['Near you.','Your Texas House member and Senator, what they filed, and bills that name your county or city.'],render:()=>nearMarkup({followButton})});
  registerView('member',{heading:['One legislator.','A member’s district and the bills they author, coauthor or sponsor in this snapshot.'],render:memberMarkup});
  registerView('agency',{heading:['One agency.','The bills in this snapshot that could affect a Texas state agency.'],render:agencyMarkup});
  registerView('topic',{heading:['One policy topic.','The bills in this snapshot tagged with a policy topic.'],render:topicMarkup});
  registerView('statute',{heading:['One section of law.','A section of Texas law and the bills in the 90th Legislature that would change it.'],render:statuteMarkup});
  registerView('laws',{heading:['Texas law.','Every chapter of the Texas codes this site follows, and the ones bills are changing.'],render:lawsMarkup});
  registerView('lawcode',{heading:['One Texas code.','Every chapter of a Texas code, and the ones bills in the 90th Legislature would change.'],render:lawCodeMarkup});
  registerView('bill',{heading:['One bill.','Its summary, text, changes to law, people, agencies and sources.'],render:()=>'<article class="bill-page" id="bill-page" aria-label="Bill details"></article>',after:fillBillPage});
  registerView('bills',{heading:['Bills by number.','Every bill and resolution in the 90th Legislature, by number, in pages of 100.'],render:billsIndexMarkup});
  registerView('billrange',{heading:['Bills by number.','The bills numbered in one range of 100, lowest number first.'],render:rangeMarkup});
  registerView('counties',{heading:['Texas counties.','Every county, the bills that name it, and its legislators.'],render:countiesMarkup});
  registerView('county',{heading:['One county.','The bills that name it or reach it by population, and its legislators.'],render:countyMarkup});
  registerView('districts',{heading:['Texas districts.','Every Texas House and Senate district and who represents it.'],render:districtsMarkup});
  registerView('district',{heading:['One district.','Who represents it, the counties it covers, and their bills.'],render:districtMarkup});
  registerView('agencies',{heading:['Follow the agencies.','Explore where legislation might land across Texas government.'],render:agenciesMarkup});
  registerView('priority',{heading:PAGE_HEADINGS.priority,render:priorityMarkup});
  registerView('week',{heading:['One week.','Every bill filed and every bill that moved, grouped by topic.'],render:weekMarkup});
  registerView('articles',{heading:['Articles.','Short, plain-language write-ups of bills, each linked to the bills it covers.'],render:articlesMarkup});
  registerView('article',{heading:['One article.','A plain-language write-up of a bill, linked to the bill and its authors.'],render:articleMarkup});
  registerView('guide',{heading:['One guide.','Every bill on one issue in this snapshot, grouped by what it would do.'],render:()=>guideMarkup()});
  registerView('transcripts',{heading:['Hearing transcripts.','Senate committee hearing transcripts from the 90th Legislature.'],render:transcriptsMarkup});
  registerView('transcript',{heading:['Hearing transcript.','Searchable text timed to the Senate recording.'],render:transcriptMarkup,after:afterTranscriptMarkup});
  registerView('review',{heading:['Full-text review.','Which bills Luna has read in full, which it is working on, and what is still waiting.'],render:reviewMarkup});
  registerView('method',{heading:ABOUT_HEADINGS.method,render:methodMarkup});
  registerView('saving',{heading:ABOUT_HEADINGS.saving,render:()=>savingMarkup({linked:sync.linked,syncAvailable:runtime.syncAvailable})});
  registerView('export',{heading:['Export your saved info.','Everything this browser has saved, in one file you can keep or import on another device.'],render:()=>exportMarkup({watch:state.watch,follows:state.follow,searches:state.searches,theme:savedTheme(),memberName:code=>{const m=memberByCode(state.roster,code);return m?memberTitle(m):null},synced:Boolean(sync.linked?.editKey),kept:STORAGE_OK?heldCount(listStore):0,previous:STORAGE_OK?previousLinks(listStore):[]})});
  registerView('data',{heading:ABOUT_HEADINGS.data,render:()=>dataMarkup({stampText,reviewParts})});
  setFallbackView('data');
}

function renderResults(){keepFocus(drawResults)}
// ---- Home: src/features/home/view.js ----
// ---- Near you: src/features/near/view.js ----

// ---- Member page: src/features/members/view.js (names: members/names.js) ----

// ---- Population brackets: src/features/brackets/view.js ----

// handleClick's checks as named handlers; core/dispatch.js runs them in that original order.
function registerClicks(){
  clickOn('agency-sort','[data-agency-sort]',el=>setAgencySort(el.dataset.agencySort));
  clickOn('agency-option','[data-agency-option]',el=>pickAgency(el.dataset.agencyOption));
  clickOn('agency-combobox','#agency-combobox',(el,e)=>{
    const input=$('#filter-agency');
    if(e.target!==input)input.focus();
    if($('#agency-options').hidden)showAgencyChoices('');
  });
  // Every other click closes the agency list, then goes on to the handlers below.
  onClick('agency-dismiss',()=>{hideAgencyChoices();return false});
  clickOn('move','#move-start,#move-close,#move-held,#move-previous,[data-kept-download],[data-previous-link]',el=>{
    if(el.id==='move-start')startMove();
    if(el.id==='move-close'){runtime.moveStatus=null;renderMoveBanner()}
    if(el.id==='move-held'||el.hasAttribute('data-kept-download')){const text=heldFile(listStore);if(text)download('texas-bill-atlas-kept-aside.json',text,'application/json')}
    if(el.hasAttribute('data-previous-link'))copyText(syncLinkUrl(location.origin,el.dataset.previousLink),'Edit link');
    if(el.id==='move-previous'&&movePreviousKey())copyText(syncLinkUrl(location.origin,movePreviousKey()),'Edit link');
  });
  // A feed link copies its address for a feed reader (a browser shows the raw XML); a modified click still opens it.
  clickOn('feed','a[data-feed]',(a,e)=>{if(e.ctrlKey||e.metaKey||e.shiftKey||e.altKey||e.button)return;e.preventDefault();
    navigator.clipboard.writeText(a.href).then(()=>toast('Feed address copied. Paste it into Outlook or a feed reader such as Feedly or Inoreader.'),()=>toast(`Copy this feed address into a feed reader: ${a.href}`,{hold:true}))});
  clickOn('nav','[data-view]',(nav,e)=>{if(e.ctrlKey||e.metaKey||e.shiftKey||e.altKey||e.button)return;e.preventDefault();goTo(nav.dataset.view);setView(nav.dataset.view)});  // modified clicks open a new tab
  clickOn('open-bill','[data-open]',(open,e)=>{
    // A modified or non-primary click on a link keeps the browser's own behavior (new tab, new window).
    if(open.tagName!=='A'||cardClickOpens({button:e.button,metaKey:e.metaKey,ctrlKey:e.ctrlKey,shiftKey:e.shiftKey,altKey:e.altKey})){e.preventDefault();openBillPage(open.dataset.open,true)}
  });
  clickOn('copy-ai','[data-copy-ai]',copyAi=>copyForAi(copyAi,{companionsOf}));
  // Embed box on a bill page: copy the snippet beside the button.
  clickOn('copy-embed','[data-copy-embed]',btn=>{const box=btn.parentElement?.querySelector('textarea');if(box)copyText(box.value,{html:'HTML snippet',markdown:'Markdown snippet',citation:'Citation'}[btn.dataset.copyEmbed]||'Snippet')});
  // Ask AI menu: close after a pick, on a click elsewhere, or on Escape.
  document.addEventListener('click',e=>{for(const menu of document.querySelectorAll('details.ask-ai[open]'))if(!menu.contains(e.target)||e.target.closest('[data-ask-ai]'))menu.open=false});
  document.addEventListener('keydown',e=>{if(e.key!=='Escape')return;const menu=document.querySelector('details.ask-ai[open]');if(menu){menu.open=false;menu.querySelector('summary').focus()}});
  // /bill/<ID> is a real page with the bill's own preview tags; the #bill address previews as the home page.
  clickOn('share-bill','[data-share-bill]',el=>copyText(shareUrl(location.origin,el.dataset.shareBill,cardVersions?.[el.dataset.shareBill]),'Share link'));
  clickOn('near-locate','#near-locate',()=>nearLocate());
  clickOn('near-forget','#near-forget',()=>{saveNear(null);toast('Your districts were removed from this device')});
  clickOn('near-change','#near-change',()=>{state.near=null;state.nearError='';renderContent()});
  clickOn('near-county-use','#near-county-use',()=>{const c=countyDistricts(state.nearGeo?.tables,state.nearPick);if(c)saveNear({county:state.nearPick,source:'county',
    house:$('#near-house-pick')?.value||c.house[0]?.district,senate:$('#near-senate-pick')?.value||c.senate[0]?.district,near:c.house.length>1||c.senate.length>1})});
  clickOn('near-numbers-use','#near-numbers-use',()=>{const near=cleanNear({house:$('#near-house-num')?.value,senate:$('#near-senate-num')?.value,source:'district'},state.nearGeo?.tables);
    if(!near){state.nearError='Enter a House district from 1 to 150, a Senate district from 1 to 31, or both.';renderContent();return}saveNear(near)});
  clickOn('near-more','[data-near-more]',nearMore=>{state.nearShow={...state.nearShow,[nearMore.dataset.nearMore]:Infinity};renderContent()});
  clickOn('follow','[data-follow]',follow=>toggleFollow(follow.dataset.follow));
  clickOn('save-search','#save-search',()=>saveCurrentSearch());
  clickOn('follow-law','[data-follow-law]',b=>toggleLawFollow(b.dataset.followLaw,b.dataset.followLabel||b.dataset.followLaw));
  // Opening a saved search marks it seen today; the link itself navigates to the explorer with its filters.
  clickOn('search-open','[data-search-open]',openSearch=>{const s=state.searches.find(x=>x.id===openSearch.dataset.searchOpen);
    if(s&&s.seen!==todayDay())changeSearch('save-search',{...s,seen:todayDay()})});
  clickOn('search-rename','[data-search-rename]',rename=>{state.renamingSearch=rename.dataset.searchRename;renderContent();
    const input=$(`[data-search-rename-form="${state.renamingSearch}"] input`);input?.focus();input?.select()});
  clickOn('search-delete','[data-search-delete]',del=>{
    if(del.dataset.armed!=='1'){del.dataset.armed='1';del.textContent='Click again to delete';return}
    const s=state.searches.find(x=>x.id===del.dataset.searchDelete);changeSearch('delete-search',del.dataset.searchDelete);
    renderOverview();renderContent();toast(s?`Deleted “${s.name}”`:'Deleted')});
  clickOn('follow-more','#follow-more',()=>{state.followShow+=30;renderContent()});
  clickOn('law-compare','[data-law-compare]',lawCompare=>{
    const c=state.statuteCompare;c.right=lawCompare.dataset.lawCompare;if(!c.left||c.left===c.right)c.left='law';
    renderContent();
    // Where the bill bar sits above the text (narrow screens), bring the text into view; beside it, it already is.
    if(matchMedia('(max-width:1199px)').matches)$('.law-main')?.scrollIntoView({behavior:'smooth',block:'start'});
    $(`[data-law-compare="${CSS.escape(c.right)}"]`)?.focus({preventScroll:true});
    // Focus stays on the card, so say what the text now shows.
    const shown=$('.law-main h3')?.textContent,sr=$('#sr-status');if(sr&&shown)sr.textContent=`Showing ${shown}`});
  clickOn('law-show','[data-law-show]',lawShow=>{state.statuteShow=lawShow.dataset.lawShow;renderContent()});
  clickOn('member-more','[data-member-more]',memberMore=>{const role=memberMore.dataset.memberMore;state.memberShow[role]=(state.memberShow[role]||30)+30;renderContent()});
  clickOn('group-more','[data-group-more]',groupMore=>{const key=groupMore.dataset.groupMore;state.groupShow[key]=(state.groupShow[key]||30)+30;renderContent()});
  clickOn('copy-page-ai','#copy-page-ai',copyPage=>copyPageForAi(copyPage));
  clickOn('today-topic','[data-today-topic]',todayTopic=>{state.todayTopic=todayTopic.dataset.todayTopic;state.todayLimit=100;renderContent()});
  clickOn('today-more','#today-more',()=>{state.todayLimit+=100;renderContent()});
  clickOn('today-topics-toggle','#today-topics-toggle',()=>{state.todayAllTopics=!state.todayAllTopics;renderContent()});
  clickOn('save-tools','#copy-view-link,#share-watch,#export-watch,#import-watch,#shared-add,#shared-close,[id^="sync-"]',(el,e)=>{handleSaveClick(e.target)});
  clickOn('watch-group','[data-watch-group]',group=>{
    const known=new Set(state.bills.map(b=>b.id));const ids=group.dataset.watchGroup.split(',').filter(id=>known.has(id));
    if(!ids.length)return;
    const op=ids.every(id=>state.watch.has(id))?'remove':'add';changeWatch(op,ids);
    renderOverview();if(state.view==='all'||state.view==='watchlist')renderResults();if(state.view==='bill')renderContent();
    const names=ids.map(id=>state.bills.find(b=>b.id===id)?.number||id).join(', ');
    toast(op==='add'?`Watching ${names}`:`Removed ${names} from your watchlist`)});
  clickOn('watch','[data-watch]',star=>{const id=star.dataset.watch;changeWatch(state.watch.has(id)?'remove':'add',[id]);renderOverview();if(state.view==='all'||state.view==='watchlist')renderResults();if(state.view==='bill')renderContent();toast(state.watch.has(id)?`${id} added to your watchlist`:`${id} removed from your watchlist`)});
  clickOn('search-example','[data-search-example]',x=>{state.query=x.dataset.searchExample;state.visibleCount=30;renderContent();$('#bill-search')?.focus()});
  // Bills / Laws: the last kind on stays on. The whole explorer is redrawn (the controls and placeholder change).
  clickOn('search-scope','[data-search-scope]',btn=>{const kind=btn.dataset.searchScope,next=nextScope(state.scope,kind);if(next===state.scope)return;state.scope=next;state.visibleCount=30;renderContent();$(`[data-search-scope="${kind}"]`)?.focus()});
  clickOn('law-more','#law-more',()=>{showMoreLaws();renderResults()});
  clickOn('law-changed','#law-changed',()=>{toggleLawChanged();renderResults();$('#law-changed')?.focus()});
  clickOn('law-see-all','#law-see-all',()=>{state.scope='laws';state.visibleCount=30;renderContent();$('[data-search-scope="laws"]')?.focus()});
  clickOn('topic','[data-topic]',topic=>{state.topic=topic.dataset.topic;state.visibleCount=30;renderContent()});
  clickOn('agency-show-all','#agency-show-all',btn=>{const list=$('#agency-list'),all=list.dataset.all!=='1';list.dataset.all=all?'1':'';btn.setAttribute('aria-expanded',String(all));btn.textContent=all?'Show only agencies with bills':`Show all ${list.children.length}`;filterAgencyCards($('#agency-find').value)});
  clickOn('agency-pick','[data-agency-pick]',pick=>{switchFilters('all');state.agency=pick.dataset.agencyPick;state.visibleCount=30;state.view='all';goTo('all');setView('all')});
  clickOn('clear-filter','[data-clear-filter],[data-transcript-clear],[data-transcript-context]',el=>{
    if(el.hasAttribute('data-transcript-clear')){clearTranscriptSearch();return}
    if(el.hasAttribute('data-transcript-context')){showTranscriptContext(Number(el.dataset.transcriptContext));return}
    clearFilter(el.dataset.clearFilter);
  });
  clickOn('clear-filters','#clear-filters,[data-clear-all]',()=>{Object.assign(state,{query:'',topic:'',area:'',agency:'',chamber:'',party:'',stage:'',action:'',outlook:'',sort:'newest',onlyWatch:false,companion:false,visibleCount:30});renderContent()});
  clickOn('watch-filter','#watch-filter',()=>{state.onlyWatch=!state.onlyWatch;state.visibleCount=30;renderContent()});
  clickOn('companion-filter','#companion-filter',()=>{state.companion=!state.companion;state.visibleCount=30;renderContent()});
  clickOn('load-more','#load-more',()=>{state.visibleCount+=30;renderResults()});
  clickOn('export-csv','#export-csv',()=>exportCsv());
  clickOn('import-trigger','#import-trigger',()=>$('#import-file').click());
  clickOn('nav-more','#nav-more',()=>setNavOpen(!$('.sidebar').classList.contains('nav-open')));
  clickOn('bill-back','#bill-back',()=>leaveBillPage());
  // The skip link moves focus without touching the address, which names the view.
  clickOn('skip-link','#skip-link',(el,e)=>{e.preventDefault();$('#main-content').focus()});
  clickOn('preview-close','#preview-close',()=>closePreview());
  clickOn('preview-step','[data-preview-step]',step=>stepPreview(Number(step.dataset.previewStep)));
  clickOn('bill-jump','[data-bill-jump]',jump=>{const group=$(`#bill-g-${jump.dataset.billJump}`);if(group){group.scrollIntoView({block:'start'});group.querySelector('h2')?.focus?.({preventScroll:true})}});
  // Empty space on a card opens its bill page, unless the click was on a control or the reader is selecting text.
  // In the explorer on a wide screen it opens the preview instead; links and buttons still go to the page.
  onClick('card',e=>{
    const card=e.target.closest('[data-bill-id]');
    if(card&&cardClickOpens({interactive:Boolean(e.target.closest(CARD_CONTROLS)),selection:window.getSelection?.().toString()||'',button:e.button,metaKey:e.metaKey,ctrlKey:e.ctrlKey,shiftKey:e.shiftKey,altKey:e.altKey})){
      if(card.matches('#bill-list .bill-card')&&PREVIEW_WIDE.matches)showPreview(card.dataset.billId);
      else openBillPage(card.dataset.billId,true);
    }
    return true;
  });
}
const CARD_CONTROLS='a,button,input,select,textarea,label,summary,[data-topic],[data-today-topic],[data-open],[data-watch],[data-watch-group]';

function handleInput(e){
  if(e.target.id==='transcript-search'){setTranscriptQuery(e.target.value);return}
  if(e.target.id==='agency-find'){filterAgencyCards(e.target.value);return}
  if(e.target.id==='review-lookup'){$('#review-lookup-result').innerHTML=reviewLookupHtml(e.target.value);return}
  if(e.target.id==='bill-search'){state.query=e.target.value.slice(0,200);state.visibleCount=30;renderResults()}
  if(e.target.id==='filter-agency'){
    if(state.agency){state.agency='';state.visibleCount=30;renderResults()}
    showAgencyChoices(e.target.value);
  }
}
function handleChange(e){
  const side=e.target.dataset?.lawSide;
  if(side&&state.statuteCompare){state.statuteCompare[side]=e.target.value;renderContent();return}
  if(e.target.id==='near-county'){state.nearPick=e.target.value||null;state.nearError='';renderContent();$('#near-county')?.focus();return}
  const m={'filter-area':'area','filter-topic':'topic','filter-chamber':'chamber','filter-party':'party','filter-stage':'stage','filter-outlook':'outlook','filter-action':'action'};
  if(m[e.target.id]){state[m[e.target.id]]=e.target.value;state.visibleCount=30;renderResults();return}
  if(e.target.id==='law-code'){setLawCode(e.target.value);renderResults();$('#law-code')?.focus();return}
  if(e.target.id==='sort-order'){state.sort=Object.keys(SORTS).find(k=>SORTS[k]===e.target.value)||'newest';state.visibleCount=30;renderResults();return}
  if(e.target.id==='import-file'&&e.target.files?.length)importFile(e.target.files[0]);
  if(e.target.id==='import-watch-file'&&e.target.files?.length){importWatchlist(e.target.files[0]);e.target.value=''}
}

init();
