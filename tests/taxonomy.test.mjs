import test from 'node:test';
import assert from 'node:assert/strict';
import {autoTagBill,assessHearing,authorInfluence,officialUrl,AGENCY_NAME,memberNames,snapshotAgeHours,matchAuthorProfile,SCOPE_AGENCY_ID,applyLunaTags} from '../src/taxonomy.js';

test('tags all relevant detected agencies instead of picking one',()=>{
  const b=autoTagBill({title:'Medicaid, voter registration and public school changes',caption:'Changes to Medicaid eligibility, voter registration and school districts'});
  const ids=b.agencies.map(a=>a.id);
  assert.ok(ids.includes('hhsc'));
  assert.ok(ids.includes('sos'));
  assert.ok(ids.includes('tea'));
  assert.equal(b.agencies.find(a=>a.id==='hhsc').relationship,'related');
});

test('names explicitly cited agencies direct, does not invent a numeric probability',()=>{
  const b=autoTagBill({title:'Texas Education Agency rulemaking',caption:'The Texas Education Agency may adopt rules'});
  assert.equal(b.agencies.find(a=>a.id==='tea').relationship,'direct');
  assert.equal(assessHearing({status:'Filed'}).label,'No hearing yet');
  assert.equal(assessHearing({status:'Filed'}).level,0);
});

test('committee referral and scheduled hearing are distinguished',()=>{
  assert.equal(assessHearing({committee:'Elections'}).label,'Referred');
  assert.equal(assessHearing({committee:'Elections',hearing_date:'2027-03-02'}).label,'Scheduled');
  assert.equal(assessHearing({actions:['Public hearing held on March 2']}).label,'Heard');
});

test('author prominence is unassessed without verified role evidence',()=>{
  assert.equal(authorInfluence({author:'Unknown'}).label,'Unassessed');
  assert.equal(authorInfluence({author_profile:{committee_chair:true}}).label,'Committee chair');
  assert.equal(authorInfluence({author_profile:{leadership_position:'Speaker',committee_chair:true}}).key,'leadership');
  assert.equal(authorInfluence({author_profile:{seniority_years:14}}).label,'Senior author');  // curated, no roster match
  assert.equal(authorInfluence({author_profile:{seniority_years:7}}).key,'unknown');
});

test('official link points to regular 90th session',()=>{
  assert.equal(officialUrl({number:'HB 164'}),'https://capitol.texas.gov/BillLookup/History.aspx?LegSess=90R&Bill=HB164');
  assert.ok(AGENCY_NAME.hhsc);
});

test('Texas State Board of Public Accountancy is indexed and matched to CPA regulation',()=>{
  assert.equal(AGENCY_NAME.tsbpa,'Texas State Board of Public Accountancy');
  const inferred=autoTagBill({title:'CPA licensing and examination requirements'});
  assert.equal(inferred.agencies.find(a=>a.id==='tsbpa').relationship,'related');
  const named=autoTagBill({title:'Duties of the Texas State Board of Public Accountancy'});
  assert.equal(named.agencies.find(a=>a.id==='tsbpa').relationship,'direct');
});

test('all-state-agencies scope is explicit for statewide duties, not individual agency rules',()=>{
  const broad=autoTagBill({title:'Cybersecurity standards',caption:'Each state agency must comply with statewide security requirements'});
  assert.equal(broad.agencies.find(a=>a.id==='all-state-agencies').relationship,'direct');
  assert.ok(broad.impacts.includes('Cross-agency scope'));
  const narrow=autoTagBill({title:'Texas Education Agency shall adopt rules for public schools'});
  assert.equal(narrow.agencies.some(a=>a.id==='all-state-agencies'),false);
  const limited=autoTagBill({title:'Audit requirements for certain state agencies'});
  assert.equal(limited.agencies.some(a=>a.id==='all-state-agencies'),false);
});

test('possible cross-agency compliance is flagged without false certainty',()=>{
  const result=autoTagBill({title:'Records retention standards for state agencies'});
  assert.equal(result.agencies.find(a=>a.id==='all-state-agencies').relationship,'related');
});


test('member lists preserve names, remove duplicates and support CSV pipes',()=>{
  assert.deepEqual(memberNames(' One | Two | One | '),['One','Two']);
  assert.deepEqual(memberNames(['One',' Two ',null,'One']),['One','Two']);
  assert.deepEqual(memberNames(undefined),[]);
  assert.deepEqual(memberNames(''),[]);
  assert.deepEqual(memberNames('Surname, Jr. | Other'),['Surname, Jr.','Other']);
});

test('snapshotAgeHours measures age and rejects bad timestamps',()=>{
  const now=Date.parse('2026-11-09T12:00:00Z');
  assert.equal(snapshotAgeHours('2026-11-09T06:00:00Z',now),6);
  assert.equal(snapshotAgeHours('2026-11-08T12:00:00Z',new Date(now)),24);
  assert.equal(snapshotAgeHours('2026-11-10T12:00:00Z',now),0);
  assert.equal(snapshotAgeHours('',now),null);
  assert.equal(snapshotAgeHours('not a date',now),null);
  assert.equal(snapshotAgeHours(undefined,now),null);
});

test('author profiles match by surname, first author, skipping ambiguous surnames',()=>{
  const profiles={'Judith Zaffirini':{id:1},'John Bucy III':{id:2},'Trey Martinez Fischer':{id:3},'Ann Smith':{id:4},'Bob Smith':{id:5}};
  assert.equal(matchAuthorProfile('Zaffirini',profiles).id,1);
  assert.equal(matchAuthorProfile('Bucy',profiles).id,2);
  assert.equal(matchAuthorProfile('Martinez Fischer',profiles).id,3);
  assert.equal(matchAuthorProfile('Fischer',profiles).id,3);
  assert.equal(matchAuthorProfile('Bucy | Zaffirini',profiles).id,2);
  assert.equal(matchAuthorProfile('Smith',profiles),undefined);
  assert.equal(matchAuthorProfile('Nobody',profiles),undefined);
  assert.equal(matchAuthorProfile('Zaffirini',null),undefined);
});

test('topic patterns use word boundaries',()=>{
  const topics=title=>autoTagBill({title}).topics;
  assert.ok(!topics('Relating to the legislative branch').includes('Agriculture'));
  assert.ok(!topics('Relating to syntax of rules').includes('Taxes'));
  assert.ok(!topics('Relating to taxi service').includes('Taxes'));
  assert.ok(topics('Relating to ranch land').includes('Agriculture'));
  assert.ok(topics('Relating to ranching').includes('Agriculture'));
  for(const t of ['tax','taxes','taxation'])assert.ok(topics(`Relating to ${t} rates`).includes('Taxes'));
  assert.ok(!autoTagBill({title:'Taxi permits'}).impacts.includes('Taxes & incentives'));
  assert.ok(autoTagBill({title:'Franchise tax'}).impacts.includes('Taxes & incentives'));
});

test('import coercion tolerates string tags and null actions',()=>{
  const b=autoTagBill({title:'x',topics:'Education; Taxes',agencies:'tea,hhsc',constituencies:'Teachers, Students'});
  assert.ok(b.topics.includes('Education')&&b.topics.includes('Taxes'));
  assert.ok(!b.topics.includes('E'));
  assert.deepEqual(b.agencies.filter(a=>a.id==='tea'||a.id==='hhsc').map(a=>a.id).sort(),['hhsc','tea']);
  assert.deepEqual(b.constituencies,['Teachers','Students']);
  assert.equal(assessHearing({actions:[null,'Public hearing held']}).label,'Heard');
  assert.equal(SCOPE_AGENCY_ID,'all-state-agencies');
});

const lunaBase=()=>({id:'HB1',topics:['Old'],agencies:[{id:'tea',relationship:'related',reason:'kw'},{id:SCOPE_AGENCY_ID,relationship:'related',reason:'kw'}],impacts:['Old impact'],constituencies:['Old group']});
test('applyLunaTags replaces fields and maps agencies',()=>{
  const entry={reviewed_at:'2026-11-10T04:37:12Z',status:'ready_for_review',text_version:'introduced',summary:'S',unverified_omitted:2,
    policy_tags:[{tag:'Healthcare'}],agencies:[{id:'hhsc',name:'HHSC',impact:'direct',explanation:'named'},{id:'tdi',impact:'inferred',explanation:'maybe'}],
    all_state_agencies:{applies:false,explanation:'no'},locations:[{name:'Texas',kind:'statewide'}],affected_groups:[{group:'Patients'}],major_effects:[{effect:'rulemaking',label:'Rulemaking'}]};
  const out=applyLunaTags(lunaBase(),entry,{tdi:'Texas Department of Insurance'});
  assert.deepEqual(out.topics,['Healthcare']);
  assert.deepEqual(out.agencies,[{id:'hhsc',name:'HHSC',relationship:'direct',reason:'named',source:'luna'},{id:'tdi',name:'Texas Department of Insurance',relationship:'inferred',reason:'maybe',source:'luna'}]);
  assert.deepEqual(out.impacts,['Rulemaking']);assert.deepEqual(out.constituencies,['Patients']);assert.deepEqual(out.locations,[{name:'Texas',kind:'statewide'}]);
  assert.deepEqual(out.luna.fields,['topics','agencies','impacts','constituencies','locations']);
  assert.equal(out.luna.unverified_omitted,2);assert.equal(out.luna.summary,'S');
});
test('applyLunaTags drops an agency whose id is the string "null"',()=>{
  // HB1004 (2026-12): Luna's missing registry id was published as "null" and became an /agency/null page.
  const out=applyLunaTags(lunaBase(),{agencies:[{id:'null',name:'Institutions of higher education',impact:'direct',explanation:'x'},{id:'tea',impact:'direct',explanation:'y'}]});
  assert.deepEqual(out.agencies.map(a=>a.id),['tea']);
});
test('applyLunaTags keeps caption agencies when Luna names an agency without an id (#25)',()=>{
  // 2026-11-13: Luna entries with id null ("the department") replaced the caption's agencies; 58 bills lost one.
  const base=()=>({...lunaBase(),agencies:[{id:'tea',relationship:'related',reason:'kw'},{id:'thecb',relationship:'direct',reason:'named'},{id:SCOPE_AGENCY_ID,relationship:'related',reason:'kw'}]});
  for(const id of [null,undefined,'','null']){
    const out=applyLunaTags(base(),{agencies:[{id,name:'the department',impact:'direct',explanation:'x'},{id:'tea',impact:'direct',explanation:'y'}]});
    assert.deepEqual(out.agencies.map(a=>a.id),['tea','thecb'],String(id));
    assert.equal(out.agencies[0].source,'luna');assert.equal(out.agencies[1].source,undefined);assert.equal(out.agencies[1].reason,'named');
  }
  // Only an id-less agency: every caption agency stays.
  assert.deepEqual(applyLunaTags(base(),{agencies:[{id:null,name:'the commission',impact:'direct',explanation:'x'}]}).agencies.map(a=>a.id),['tea','thecb']);
  // With every agency resolved, Luna's list still replaces the caption's.
  assert.deepEqual(applyLunaTags(base(),{agencies:[{id:'hhsc',impact:'direct',explanation:'y'}]}).agencies.map(a=>a.id),['hhsc']);
});
test('applyLunaTags keeps caption values for absent keys',()=>{
  const out=applyLunaTags(lunaBase(),{reviewed_at:'x',summary:'S',policy_tags:[{tag:'Taxes'}]});
  assert.deepEqual(out.topics,['Taxes']);
  assert.deepEqual(out.agencies,lunaBase().agencies);assert.deepEqual(out.impacts,['Old impact']);assert.deepEqual(out.constituencies,['Old group']);assert.deepEqual(out.locations,[]);
  assert.deepEqual(out.luna.fields,['topics']);
});
test('applyLunaTags treats empty arrays as none found',()=>{
  const out=applyLunaTags(lunaBase(),{policy_tags:[],agencies:[],major_effects:[],affected_groups:[],locations:[]});
  assert.deepEqual([out.topics,out.agencies,out.impacts,out.constituencies,out.locations],[[],[],[],[],[]]);
  assert.deepEqual(out.luna.fields,['topics','agencies','impacts','constituencies','locations']);
});
test('applyLunaTags adds the scope marker only when applies is true',()=>{
  const yes=applyLunaTags(lunaBase(),{agencies:[],all_state_agencies:{applies:true,explanation:'all'}});
  assert.deepEqual(yes.agencies.map(a=>a.id),[SCOPE_AGENCY_ID]);assert.equal(yes.agencies[0].source,'luna');
  const no=applyLunaTags(lunaBase(),{agencies:[{id:'tea',impact:'direct',explanation:'e'}],all_state_agencies:{applies:false,explanation:'x'}});
  assert.deepEqual(no.agencies.map(a=>a.id),['tea']);
});

test('the House and Senate are not agencies, even where Luna names them (#33)', () => {
  assert.equal(AGENCY_NAME.house, undefined);
  assert.equal(AGENCY_NAME.senate, undefined);
  const bill = {id: 'HR5', topics: [], agencies: [{id: 'tea', name: 'Texas Education Agency'}]};
  const luna = agencies => applyLunaTags(bill, {agencies}).agencies.map(a => a.id);
  assert.deepEqual(luna([{id: 'house', name: 'House of Representatives', impact: 'direct'}, {id: 'dps', impact: 'direct'}]), ['dps']);
  // Naming only a chamber is a complete answer, not an unresolved name, so the caption's guess does not come back.
  assert.deepEqual(luna([{id: 'senate', impact: 'direct'}]), []);
});
