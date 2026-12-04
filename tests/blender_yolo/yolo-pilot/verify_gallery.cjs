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
  const recent = cases.slice(572);
  assert(recent.length);
  const sources = new Map();
  let thumbnails = 0, originals = 0, guides = 0, paired = 0;
  const images = new Set();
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
    if (c.methodPair) {
      paired++;
      const other = cases[c.methodPair-1];
      assert.equal(other.methodPair,c.id);
      assert.deepEqual(c.frames.map(f=>f.p),other.frames.map(f=>f.p));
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
  console.log(JSON.stringify({checkedAt:new Date().toISOString(),url,firstId:recent[0].id,lastId:recent.at(-1).id,
    preserved:776, added:updates.length, updatedGuides, updatedDistinctImages:updatedImages.size,unexecuted,
    pairedCasePages:paired, guideFrames:guides, originalDigests:originals, thumbnails, groups},null,2));
}
main().catch(e=>{console.error(e);process.exitCode=1});
