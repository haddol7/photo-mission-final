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
  const recent = cases.slice(572);
  assert(recent.length);
  const sources = new Map();
  let thumbnails = 0, originals = 0, guides = 0, paired = 0;
  const images = new Set();
  for (const c of recent) {
    for (const f of [...c.frames,...c.refs]) images.add(f.p);
    if (!sources.has(c.source)) sources.set(c.source, JSON.parse(fs.readFileSync(path.resolve(__dirname,'..',c.source),'utf8')));
    if (!c.methodPair) continue;
    paired++;
    const other = cases[c.methodPair-1];
    assert.equal(other.methodPair,c.id);
    assert.deepEqual(c.frames.map(f=>f.p),other.frames.map(f=>f.p));
    const trace = sources.get(c.source).queries[c.query][c.group==='기존 중앙 조준'?'baseline':'yolo'].trace;
    if (!trace.length) {assert(c.state.includes('미실행')); continue;}
    assert.equal(trace.length,c.frames.length);
    for (const [i,t] of trace.entries()) {
      const f = c.frames[i];
      assert.equal(f.why,t.reason);
      assert.equal(f.guide,t.direction);
      assert.equal(f.p,t.sha256);
      guides++;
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
    preserved:572, pairedCasePages:paired, guideFrames:guides, originalDigests:originals, thumbnails, groups},null,2));
}
main().catch(e=>{console.error(e);process.exitCode=1});
