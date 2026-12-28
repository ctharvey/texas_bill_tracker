// The bill page's stage sections (what changed, hearing witnesses, fiscal note check): fetches the bill's stage
// files and appends each section that validates.
import {state} from '../../core/state.js';
import {timeoutSignal, discard} from '../../core/net.js';
import {validChanges, renderChanges, renderHearing, validFiscal, renderFiscal} from './render.js';

// The open bill's stage files; only the redraw after Luna loads (reuse) may share them, every opening asks again.
// changesWaiting: the first opening ran before Luna's data arrived, so the changes file is still to be asked for.
export const stageFiles={id:null,files:null,reuse:false,changesWaiting:false};
// The snapshot's stage_files lists which gated files (fiscal, witnesses-H, witnesses-S) can exist yet; a bill without
// the field (an older snapshot or record) fetches them all, as before. Skipping the rest saves crawlers rendering
// bill pages a 404 per missing file.
export function mayHaveStageFile(b,kind){return !Array.isArray(b.stage_files)||b.stage_files.includes(kind)}
// luna/changes/<BILL>.json exists only for a version-update review, which Luna's tags entry flags (changes: true).
// 'yes' or 'no'; 'wait' while Luna's data is still loading (the redraw after it loads asks again). With Luna loaded, a
// bill it has not reviewed has no changes file; with Luna's data unavailable, the page asks, as before.
export function changesFile(b){
  if(b.luna)return b.luna.changes===true?'yes':'no';
  if(state.lunaPending)return 'wait';
  return state.luna?'no':'yes';
}
export function stageSections(b){
  const holder=document.createElement('div');
  if(!/^(HB|SB|HJR|SJR|HCR|SCR|HR|SR)\d{1,5}$/.test(b.id))return holder;
  const fetchJson=async url=>{try{const r=await fetch(url,{cache:'no-cache',signal:timeoutSignal(20000)});return r.ok?await r.json():discard(r)}catch{return null}};
  const getJson=(url,kind)=>kind&&!mayHaveStageFile(b,kind)?Promise.resolve(null):fetchJson(url);
  const show=node=>{if(node&&state.openBill===b.id&&holder.isConnected!==false)holder.append(node)};
  const changesUrl=`./live/luna/changes/${b.id}.json`;
  if(!(stageFiles.reuse&&stageFiles.id===b.id&&stageFiles.files)){
    stageFiles.id=b.id;
    const changes=changesFile(b);
    stageFiles.changesWaiting=changes==='wait';
    stageFiles.files=Promise.all([
      getJson(`./live/text/${b.id}/index.json`),changes==='yes'?fetchJson(changesUrl):Promise.resolve(null),
      getJson(`./live/history/${b.id}/witnesses-H.json`,'witnesses-H'),getJson(`./live/history/${b.id}/witnesses-S.json`,'witnesses-S'),
      getJson(`./live/luna/fiscal/${b.id}.json`,'fiscal'),getJson(`./live/luna/highlights/${b.id}.json`)]);
  }else if(stageFiles.changesWaiting&&changesFile(b)!=='wait'){
    // The redraw after Luna's data arrived: ask for the changes file now, only if the bill's entry flags one.
    stageFiles.changesWaiting=false;
    if(changesFile(b)==='yes')stageFiles.files=Promise.all([stageFiles.files,fetchJson(changesUrl)]).then(([f,c])=>{const out=[...f];out[1]=c;return out});
  }
  const files=stageFiles.files;
  (async()=>{
    const [index,changes,witH,witS,fiscal,highlights]=await files;
    if(state.openBill!==b.id)return;
    try{if(changes&&validChanges(changes,b.id,index))show(renderChanges(changes,index))}catch(e){console.warn('Changes hidden',e.message)}
    try{show(renderHearing([witH,witS]))}catch(e){console.warn('Hearing hidden',e.message)}
    try{
      // Current review = the tags entry's text_version plus the highlights file made on that same version (it carries the sha).
      const current=b.luna&&highlights&&highlights.text_version===b.luna.text_version?{text_version:b.luna.text_version,text_sha256:highlights.text_sha256}:null;
      if(fiscal&&validFiscal(fiscal,b.id,current))show(renderFiscal(fiscal,b.id));
    }catch(e){console.warn('Fiscal check hidden',e.message)}
  })();
  return holder;
}
