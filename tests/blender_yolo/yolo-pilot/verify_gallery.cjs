const assert = require('node:assert/strict');
const {createHash} = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const url = 'http://127.0.0.1:8567/';
const digest = data=>createHash('sha256').update(data).digest('hex');

async function main() {
  const htmlResponse = await fetch(url);
  assert.equal(htmlResponse.status, 200);
  assert.equal(htmlResponse.headers.get('x-photo-mission-gallery'), '1');
  const html = await htmlResponse.text();
  const embedded = JSON.parse(html.match(/<script id="data" type="application\/json">([\s\S]+?)<\/script>/)[1]);
  const {cases} = await (await fetch(url+'index-data.json')).json();
  assert.deepEqual(embedded, cases);
  assert.equal(digest(JSON.stringify(cases.slice(0,572))), 'a04e7ef0dcee8b60ab88c4c08dfafe70b879fc5ae6bab467d36a37bb69d371dc');
  assert.equal(digest(JSON.stringify(cases.slice(0,776))), '7c76f63322e0c0fcb046a0d23255e314c6dec72632b79c824d9bd7163b0365ab');
  assert.equal(digest(JSON.stringify(cases.slice(0,954))), 'e4df316fd5edbe29a6a0ce016d07645a5ad717aa70cd7af52843ac7c3883c631');
  assert.equal(digest(JSON.stringify(cases.slice(0,1014))), 'cf0fcdf6a23219911bf80cf26c32b4c7a6c0def2f6d6016914d5b6ce4e7fad00');
  assert.equal(digest(JSON.stringify(cases.slice(0,1070))), '1242bfd66bd6e41465cb5cb30d0410577506d4df2a75361077858cd74172833c');
  assert.equal(digest(JSON.stringify(cases.slice(0,1127))), '2795b895dc6df5140d6369ccc6a05ddecd719dc3bf56020427639c541a87eb36');
  const recent = cases.slice(572);
  assert(recent.length);
  const sources = new Map();
  let thumbnails = 0, originals = 0, guides = 0, paired = 0;
  const images = new Set();
  const masks=new Map(),added=cases.slice(1070),multi=added.filter(c=>c.armPeers),hosts=added.filter(c=>c.hostRecheck),multiImages=new Set();
  let multiGuides=0;
  const fixture=path.join(__dirname,'multi-adoption');
  const get=name=>JSON.parse(fs.readFileSync(path.join(fixture,name),'utf8'));
  const score=multi.length?get('score.json'):null, detector=multi.length?get('detections.json'):null;
  const first=multi.length&&fs.existsSync(path.join(fixture,'first-finish.json'))?get('first-finish.json'):null;
  const pix=first?get('pixel-audit.json'):null;
  let earlyTests=0;
  const searchCases=cases.filter(c=>c.otherApproach),skipped=cases.filter(c=>c.searchSkipped);
  const searchImages=new Set(),searchMasks=new Set();let searchGuides=0,searchFirstFinishes=0;
  const getSearch=name=>get('search-utility/'+name+'.json');
  const layout=searchCases.length?getSearch('framing'):null,searchDet=searchCases.length?getSearch('detections'):null;
  const decisions=searchCases.length?getSearch('judgments'):null;
  if(process.argv.includes('--utility')){
    const manifest=getSearch('manifest');
    assert.equal(searchCases.length,3*manifest.targets[0].queries.length);
    assert.equal(skipped.length,Object.values(manifest.selection).filter(s=>s.status==='not_run').length);
    for(const q of manifest.targets[0].queries)
      assert.deepEqual(searchCases.filter(c=>c.query===q.id).map(c=>c.method).sort(),['baseline','central_guard','yolo']);
  }
  if(process.argv.includes('--multi')){
    const scenes=get('manifest.json').targets[0].queries;
    assert.equal(multi.length,3*scenes.length);
    for(const q of scenes)assert.deepEqual(multi.filter(c=>c.query===q.id).map(c=>c.method).sort(),['baseline','central_guard','yolo']);
    assert.deepEqual(hosts.map(c=>c.objectKey).sort(),get('bottle-hosts.json').targets.map(t=>t.model).sort());
  }
  const updates = cases.slice(776), updatedImages = new Set();
  let updatedGuides = 0, unexecuted = 0;
  assert(updates.length>=46);
  const final=updates.filter(c=>c.source.startsWith('yolo-pilot/improved-v4/'));
  assert.equal(final.length,46);
  for(const stem of ['v2-probe/marked','v2-probe/marked-holdout','recapture']){
    assert.equal(updates.filter(c=>c.source==='yolo-pilot/'+stem+'/replay-applicable.json').length,stem==='recapture'?4:3);
  }
  if(process.argv.includes('--final')){
    assert.equal(updates.filter(c=>c.source.startsWith('yolo-pilot/improved-v5/')).length,46);
    for(const stem of ['v2-probe/marked','v2-probe/marked-holdout','recapture']){
      assert.equal(updates.filter(c=>c.source==='yolo-pilot/'+stem+'/replay-shared.json').length,stem==='recapture'?4:3);
    }
  }
  for (const c of recent) {
    for (const f of [...c.frames,...c.refs]) images.add(f.p);
    if(c.id>776)for (const f of [...c.frames,...c.refs]) updatedImages.add(f.p);
    if (!sources.has(c.source)) sources.set(c.source, JSON.parse(fs.readFileSync(path.resolve(__dirname,'..',c.source),'utf8')));
    const run=sources.get(c.source);
    if(c.searchSkipped){
      assert.equal(run.selection[c.searchSource].status,'not_run');
      assert.equal(c.frames.length,0);
      assert.equal(c.cover,cases[c.sourceCase-1].frames[0].p);
      continue;
    }
    if(c.otherApproach){
      images.add(c.restoredFrame);
      const source=cases[c.sourceCase-1],other=cases[c.otherApproach-1];
      assert.equal(other.sourceCase,c.sourceCase);assert.equal(other.method,c.method);assert.notEqual(other.action,c.action);
      assert.equal(source.frames[c.searchTrigger.index].p,c.searchTrigger.sha256);
      assert.equal(source.frames[c.searchTrigger.index].why,c.searchTrigger.reason);
      assert.deepEqual(c.frames.map(f=>f.framing),layout.queries[c.query].frames);
      const arm=run.queries[c.query][c.method],e=run.queries[c.query].first_finish[c.method];
      assert.equal(c.searchFinal.status,decisions.queries[c.query][c.method].final.status);
      const observed=decisions.queries[c.query][c.method].last_observed_foreground;
      if(observed){assert.equal(c.searchObserved.instance,observed.actual_id);assert.equal(c.searchObserved.targetIou,observed.objects[observed.target_id].iou);}
      assert.equal(c.earlyFinish.tested,e.tested);
      if(e.tested){
        assert.equal(c.frames[e.frame_index].p,e.rgb_sha256);
        assert.equal(c.earlyFinish.pixelStatus,decisions.queries[c.query][c.method].first.status);
        if(c.earlyFinish.mask){assert.equal(c.earlyFinish.mask,e.first_finish.observed_mask_sha256);masks.set(c.earlyFinish.mask,e.first_finish.observed_mask_size);searchMasks.add(c.earlyFinish.mask);}
        searchFirstFinishes++;
      }
      assert.equal(c.frames.length,arm.trace.length);
      for(const [i,t] of arm.trace.entries()){
        const f=c.frames[i];
        assert.equal(f.p,t.sha256);assert.equal(f.timestamp,t.timestamp);assert.equal(f.guide,t.direction);assert.equal(f.why,t.reason);assert.equal(f.ready,t.ready);
        searchImages.add(f.p);searchGuides++;
        if(c.method==='yolo'){
          assert.deepEqual(f.proposals,searchDet.frames[f.p].dets);
          assert.deepEqual(f.tracks.map(x=>x.mask),t.tracks.map(x=>x.observed_mask_sha256||undefined));
        }
        assert.equal(f.observation?.mask,t.observed_mask_sha256||undefined);
        for(const tr of [t,...t.tracks||[]])if(tr.observed_mask_sha256){masks.set(tr.observed_mask_sha256,tr.observed_mask_size);searchMasks.add(tr.observed_mask_sha256);}
      }
      continue;
    }
    if(c.preflightInput){
      assert.equal(c.frames.length,1);
      assert.equal(c.frames[0].p,run.frame.sha256);
      assert.equal(c.frames[0].guide,'');
      continue;
    }
    if(c.cleanBottleHost){
      assert.deepEqual(c.frames.map(f=>f.p),run.registration.trace.map(t=>t.sha256));
      assert.deepEqual(c.frames.map(f=>f.guide),run.registration.trace.map(t=>t.direction));
      assert.deepEqual(c.frames.map(f=>f.why),run.registration.trace.map(t=>t.reason));
      assert.deepEqual(c.plannedQueries,run.planned_query_ids);
      continue;
    }
    if(c.plannedOnly){
      assert(!run.queries[c.query] && run.planned_query_ids.includes(c.query));
      assert(c.state.includes('미실행')&&c.frames.every(f=>!f.guide&&!f.why));
      continue;
    }
    if(c.hostRecheck){
      const reg=run.targets.find(x=>x.model===c.objectKey).registration;
      assert.deepEqual(c.frames.map(f=>f.p),reg.trace.map(t=>t.sha256));
      assert.deepEqual(c.frames.map(f=>f.guide),reg.trace.map(t=>t.direction));
      assert.deepEqual(c.frames.map(f=>f.why),reg.trace.map(t=>t.reason));
      assert.deepEqual(c.frames.map(f=>f.p),cases[c.previousCase-1].frames.map(f=>f.p));
      continue;
    }
    if (c.methodPair) {
      paired++;
      const other = cases[c.methodPair-1];
      assert.equal(other.methodPair,c.id);
      assert.deepEqual(c.frames.map(f=>f.p),other.frames.map(f=>f.p));
    }else if(c.armPeers){
      const sequence=score.queries[c.query];
      assert.deepEqual(c.scoredDecision,sequence.decisions[c.method]);
      assert.deepEqual(c.frames.map(f=>f.sceneEvaluation),sequence.frames);
      if(first){
        const e=first.queries[c.query][c.method];
        assert.equal(c.earlyFinish.tested,e.tested);
        if(e.tested){
          const p=pix.queries[c.query][c.method].first_ready;
          const f=c.frames[e.frame_index];
          assert.equal(f.p,e.rgb_sha256);assert.equal(f.ready,true);
          assert.equal(f.timestamp,e.timestamp);
          assert.equal(c.earlyFinish.instance,p.actual_id);
          assert.equal(c.earlyFinish.pixelStatus,p.status);
          assert.equal(c.earlyFinish.mask,e.first_finish.approved_mask_sha256);
          masks.set(c.earlyFinish.mask,e.first_finish.observed_mask_size);
          earlyTests++;
        }
      }
      for(const refId of c.armPeers){
        const ref=cases[refId-1];
        assert(ref.armPeers.includes(c.id));
        assert.equal(c.hostId,ref.hostId);
        assert.deepEqual(c.frames.map(f=>f.p),ref.frames.map(f=>f.p));
      }
      for(const [i,f] of c.frames.entries()){
        multiImages.add(f.p);
        const t=run.queries[c.query][c.method].trace[i];
        if(!t)continue;
        assert.equal(f.observation?.mask,t.observed_mask_sha256||undefined);
        if(t.observed_mask_sha256)masks.set(t.observed_mask_sha256,t.observed_mask_size);
        if(c.method==='yolo'){
          assert.deepEqual(f.proposals,detector.frames[f.p].dets);
          assert.equal(f.selectedTrack,t.chosen_track??null);
          assert.deepEqual(f.tracks.map(x=>x.mask),t.tracks.map(x=>x.observed_mask_sha256||undefined));
          for(const tr of t.tracks)if(tr.observed_mask_sha256)masks.set(tr.observed_mask_sha256,tr.observed_mask_size);
        }
        multiGuides++;
      }
    }else if(c.baselineCase){
      const before=cases[c.previousCase-1], baseline=cases[c.baselineCase-1];
      assert.equal(before.baselineCase || before.methodPair,baseline.id);
      for(const ref of [before,baseline]){
        assert.equal(ref.hostId,c.hostId);
        assert.deepEqual(ref.frames.map(f=>f.p),c.frames.map(f=>f.p));
      }
      assert.equal(run.registration?.artifact_sha256||run.bank_sha256||null,c.bankHash);
      assert.equal(c.previousState,before.state);
    }else continue;
    if (c.firstCapture){
      const first=cases[c.firstCapture-1];
      assert.equal(c.trigger?.sha256??null,run.queries[c.query].trigger?.sha256??null);
      if(c.trigger)assert.equal(first.frames[c.trigger.index].p,c.trigger.sha256);
      else {assert.equal(c.frames.length,0);assert.equal(c.cover,first.frames[0].p);}
    }
    const trace = run.queries[c.query][c.method].trace;
    if (!trace.length) {
      assert(c.state.includes('미실행'));
      assert(c.frames.every(f=>!f.guide&&!f.why));
      if(c.id>776)unexecuted++;
      continue;
    }
    assert.equal(trace.length,c.frames.length);
    for (const [i,t] of trace.entries()) {
      const f = c.frames[i];
      assert.equal(f.why,t.reason);
      assert.equal(f.guide,t.direction);
      assert.equal(f.p,t.sha256);
      guides++;
      if(c.id>776){
        assert.equal(f.ready,t.ready);
        if(c.baselineCase){
          assert.deepEqual(f.tracks.map(x=>x.observed_box),t.tracks.map(x=>x.observed_box));
          assert.deepEqual(f.tracks.map(x=>x.appearance),t.tracks.map(x=>x.appearance));
          assert.deepEqual(f.proposals,cases[c.previousCase-1].frames[i].proposals);
        }
        updatedGuides++;
      }
    }
  }
  const keys = [...images];
  const maskFiles=[...masks];
  for(let i=0;i<maskFiles.length;i+=8)await Promise.all(maskFiles.slice(i,i+8).map(async ([sha,size])=>{
    const reply=await fetch(url+'masks/'+sha+'.png');
    assert.equal(reply.status,200);
    const png=Buffer.from(await reply.arrayBuffer());
    assert.equal(digest(png),sha);
    assert.deepEqual([png.readUInt32BE(16),png.readUInt32BE(20)],size);
  }));
  for (let i=0;i<keys.length;i+=8) await Promise.all(keys.slice(i,i+8).map(async key=>{
    const png = await fetch(url+'original/'+key+'.png');
    assert.equal(png.status,200);
    assert.equal(digest(Buffer.from(await png.arrayBuffer())),key);
    originals++;
    const jpg = await fetch(url+'preview/'+key+'.jpg',{method:'HEAD'});
    assert.equal(jpg.status,200); thumbnails++;
  }));
  const groups = {};
  for(const c of recent) groups[c.group]=(groups[c.group]||0)+1;
  const multiMasks=new Set(multi.flatMap(c=>[c.earlyFinish?.mask,...c.frames.flatMap(f=>[f.observation?.mask,...(f.tracks||[]).map(t=>t.mask)])]).filter(Boolean));
  console.log(JSON.stringify({checkedAt:new Date().toISOString(),url,firstId:recent[0].id,lastId:recent.at(-1).id,
    preserved:776, added:updates.length, updatedGuides, updatedDistinctImages:updatedImages.size,unexecuted,
    pairedCasePages:paired, guideFrames:guides, originalDigests:originals, thumbnails, groups,
    multiComparison:{preserved:1070,cases:multi.length,hosts:hosts.length,rawImages:multiImages.size,guideFrames:multiGuides,verifiedMasks:multiMasks.size,earlyTests},
    searchUtility:{preserved:1127,cases:searchCases.length,noCapture:skipped.length,rawImages:searchImages.size,guideFrames:searchGuides,
      verifiedMasks:searchMasks.size,firstFinish:searchFirstFinishes},verifiedMasks:masks.size},null,2));
}
main().catch(e=>{console.error(e);process.exitCode=1});
