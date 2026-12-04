const {spawn}=require('node:child_process');
const fs=require('node:fs'), os=require('node:os'), path=require('node:path');
const {pathToFileURL}=require('node:url');
const assert=require('node:assert/strict');
const file=path.resolve('사진미션_테스트_갤러리/index.html');
const url=process.argv[2] || pathToFileURL(file).href;
const cases=JSON.parse(fs.readFileSync(path.join(path.dirname(file),'index-data.json'),'utf8')).cases;
const missed=cases.filter(c=>c.group==='새 등록 후 인증'&&c.label==='같은 물체'&&c.state!=='자동 승인').length;
const profile=fs.mkdtempSync(path.join(os.tmpdir(),'photo-mission-gallery-'));
const browser=spawn('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  ['--headless','--disable-gpu','--disable-extensions','--no-first-run','--remote-debugging-port=0','--user-data-dir='+profile,'about:blank'],
  {windowsHide:true,stdio:'ignore'});
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
  const portFile=path.join(profile,'DevToolsActivePort');
  for(let i=0;i<150&&!fs.existsSync(portFile);i++)await sleep(150);
  const port=fs.readFileSync(portFile,'utf8').split('\n')[0];
  const tab=(await (await fetch('http://127.0.0.1:'+port+'/json/list')).json()).find(t=>t.type==='page');
  const ws=new WebSocket(tab.webSocketDebuggerUrl);
  await new Promise((yes,no)=>{ws.onopen=yes;ws.onerror=no});
  let idx=0;const replies=new Map();
  ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.id)replies.get(m.id)?.(m)};
  function call(method,params={}){return new Promise((yes,no)=>{const id=++idx;replies.set(id,m=>{replies.delete(id);m.error?no(Error(m.error.message)):yes(m.result)});ws.send(JSON.stringify({id,method,params}))})}
  async function ev(expression){const m=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(m.exceptionDetails)throw Error(JSON.stringify(m.exceptionDetails));return m.result.value}
  await call('Page.navigate',{url});
  async function until(expression){for(let i=0;i<140;i++){if(await ev(expression))return;await sleep(70)}throw Error('Timed out: '+expression)}
  const keys=[...new Set(cases.map(c=>c.objectKey))];
  await until("document.querySelectorAll('#objects .card').length==="+keys.length);
  assert.equal(await ev("document.querySelectorAll('#cards .card').length"),0);
  for(const object of keys){
    for(const role of ['host','user']){
      await ev("location.hash="+JSON.stringify('object='+object+'&role='+role));
      const total=cases.filter(c=>c.objectKey===object&&c.role===role).length;
      await until("byId('total').textContent==="+JSON.stringify(total+'건')+"&&byId('objectTitle').textContent==="+JSON.stringify(cases.find(c=>c.objectKey===object).obj)+"&&byId('roles').querySelector('[aria-current=true]').textContent.startsWith("+JSON.stringify(role==='host'?'방장 등록':'유저 인증')+")");
    }
  }
  const sideCase=cases.find(c=>c.objectKey==='CokeCan'&&c.role==='user'&&c.layout?.includes('옆'));
  assert(sideCase);
  const sideFilter=new URLSearchParams({object:sideCase.objectKey,role:'user',group:sideCase.group,layout:sideCase.layout});
  await ev('location.hash='+JSON.stringify(sideFilter.toString()));
  await until("byId('total').textContent==='1건'&&byId('filter-layout')?.value==="+JSON.stringify(sideCase.layout));
  await ev("document.querySelector('#cards a').click()");
  await until("byId('title').textContent.includes('#"+sideCase.id+"')&&byId('hero').naturalWidth>0");
  const shelf=cases.find(c=>c.objectKey==='CokeCan'&&c.backgroundPair&&c.layout==='상품 진열대 배경');
  const recovery=cases.find(c=>c.objectKey==='CokeCan'&&c.previousState==='재촬영'&&c.state==='자동 승인'&&c.layout==='상품 진열대 배경');
  if(recovery){
    await ev('location.hash='+JSON.stringify('case-'+recovery.id));
    await until("byId('title').textContent.includes('#"+recovery.id+"')&&byId('hero').naturalWidth>0");
    await ev("byId('note').querySelector('a').click()");
    await until("byId('title').textContent.includes('#"+recovery.previousCase+"')&&byId('meta').textContent.includes('재촬영')");
  }
  if(shelf){
    await ev('location.hash='+JSON.stringify('case-'+shelf.id));
    await until("byId('meta').textContent.includes('상품 진열대 배경')&&byId('note').querySelector('a')!==null");
    await ev("byId('note').querySelector('a').click()");
    await until("byId('title').textContent.includes('#"+shelf.backgroundPair+"')&&byId('meta').textContent.includes('기존 야외 배경')&&byId('hero').naturalWidth>0");
  }
  await ev("location.hash='object=radio&role=user'");
  await until("byId('objectTitle').textContent==='라디오'");
  await ev("const sel=byId('filter-lighting');sel.value='야간 조명';sel.onchange()");
  const night=cases.filter(c=>c.objectKey==='radio'&&c.role==='user'&&c.lighting==='야간 조명');
  await until("byId('total').textContent==="+JSON.stringify(night.length+'건'));
  await ev("const ang=byId('filter-angle');ang.value=ang.options[1].value;ang.onchange()");
  await until("!byId('next').disabled||byId('total').textContent!=="+JSON.stringify(night.length+'건'));
  await ev("location.hash='case-13'");
  await until("!byId('detail').hidden&&byId('hero').naturalWidth>0&&byId('refImg').naturalWidth>0");
  assert(await ev("byId('metrics').textContent.includes('방장 첫 사진 대비')"));
  await ev("byId('right').click()");assert(await ev("byId('step').textContent.startsWith('2 /')"));
  await ev("byId('hostLink').click()");
  await until("!byId('detail').hidden&&byId('title').textContent.includes('방장 등록')");
  await ev("byId('children').click()");
  await until("!byId('list').hidden&&byId('rolesummary').textContent.includes('연결된 인증')");
  await call('Emulation.setDeviceMetricsOverride',{width:390,height:800,deviceScaleFactor:1,mobile:true});
  assert(await ev("document.documentElement.scrollWidth<=window.innerWidth"));
  for(const obj of keys.filter(k=>cases.some(c=>c.objectKey===k&&c.sourceURL))){
    const sample=cases.find(c=>c.objectKey===obj&&c.role==='user'&&c.sourceURL);
    await ev("location.hash="+JSON.stringify("case-"+sample.id));
    await until("byId('title').textContent.includes('#"+sample.id+"') && byId('hero').naturalWidth>0 && byId('refImg').naturalWidth>0");
    assert.equal(await ev("byId('source').querySelector('a').hostname"),new URL(sample.sourceURL).hostname);
  }
  await ev("location.hash=''");
  await until("!byId('home').hidden");
  const paired=cases.find(c=>c.methodPair && c.frames.some(f=>f.proposals?.length));
  if(paired){
    assert.equal(await ev("byId('pilot-links').hidden"),false);
    const frameIx=paired.frames.findIndex(f=>f.proposals?.length);
    const f=paired.frames[frameIx];
    await ev('location.hash='+JSON.stringify('case-'+paired.id));
    await until("byId('title').textContent.includes('#"+paired.id+"') && byId('hero').naturalWidth>0");
    await ev("byId('strip').children["+frameIx+"].click()");
    await until("byId('hero').naturalWidth>0 && byId('hero').complete && byId('hero').src.endsWith("+JSON.stringify(f.p+'.png')+")");
    assert.equal(await ev("byId('boxes').childElementCount"),f.proposals.length);
    assert.equal(await ev("byId('guide').textContent.includes("+JSON.stringify(f.why)+")"),true);
    assert.equal(await ev("Math.abs(byId('boxes').getBoundingClientRect().width - byId('hero').getBoundingClientRect().width) <= 1"),true);
    assert.equal(await ev("Math.abs(byId('boxes').getBoundingClientRect().height - byId('hero').getBoundingClientRect().height) <= 1"),true);
    await ev("byId('note').querySelector('a').click()");
    await until("byId('title').textContent.includes('#"+paired.methodPair+"') && byId('boxes').childElementCount===0");
    console.log('PASS: proposed boxes, guidance and paired baseline on case',paired.id);
  }
  const conflict=cases.find(c=>c.query==='same_brand_marked_b'&&c.note.includes('오승인'));
  const refined=cases.find(c=>c.intermediateCase&&c.frames.some(f=>f.duplicates?.length));
  if(refined&&conflict){
    await ev('location.hash='+JSON.stringify('case-'+refined.id));
    await until("byId('title').textContent.endsWith('#"+refined.id+"')");
    const selected=refined.frames.findIndex(f=>f.duplicates?.length);
    await ev("byId('strip').children["+selected+"].click()");
    assert(await ev("byId('boxinfo').textContent.includes('중복 후보 제외')"));
    assert(await ev("byId('note').querySelector('a[href=\"#case-"+refined.intermediateCase+"\"]')!==null"));
    await ev('location.hash='+JSON.stringify('case-'+conflict.id));
    await until("byId('title').textContent.endsWith('#"+conflict.id+"') && byId('note').textContent.includes('오승인')");
  }
  const recapture=cases.find(c=>c.trigger&&c.method==='yolo');
  const absent=cases.find(c=>c.firstCapture&&!c.frames.length&&c.method==='yolo');
  if(recapture&&absent){
    await ev('location.hash='+JSON.stringify('case-'+absent.id));
    await until("byId('title').textContent.endsWith('#"+absent.id+"') && byId('full').parentElement.hidden");
    await ev('location.hash='+JSON.stringify('case-'+recapture.id));
    await until("byId('title').textContent.endsWith('#"+recapture.id+"') && !byId('full').parentElement.hidden");
    await ev("Array.from(byId('note').querySelectorAll('a')).find(a=>a.textContent.includes('최초 안내 프레임')).click()");
    await until("byId('hero').src.endsWith("+JSON.stringify(recapture.trigger.sha256+'.png')+")&&byId('guide').textContent.includes("+JSON.stringify(recapture.trigger.reason)+")");
    console.log('PASS: followed exact recapture trigger frame and displayed empty unexecuted capture');
  }
  const finalMark = cases.find(c=>c.source==='yolo-pilot/v2-probe/marked-holdout/replay-shared.json'&&c.query==='same_brand_marked_b');
  if(finalMark){
    await ev('location.hash='+JSON.stringify('case-'+finalMark.id));
    await until("byId('title').textContent.endsWith('#"+finalMark.id+"') && byId('note').textContent.includes('다시 촬영')");
    const ix=finalMark.frames.findIndex(f=>f.tracks?.some(t=>t.appearance?.conflict));
    assert(ix>=0);
    await ev("byId('strip').children["+ix+"].click()");
    assert(await ev("byId('boxinfo').textContent.includes('외관 차이 감지')"));
    await ev("byId('note').querySelector('a[href=\"#case-"+finalMark.previousCase+"\"]').click()");
    await until("byId('title').textContent.endsWith('#"+finalMark.previousCase+"')");
    console.log('PASS: final held-out marker conflict and previous comparison on case',finalMark.id);
  }
  assert(await ev("document.documentElement.scrollWidth<=window.innerWidth"));
  console.log('PASS:',url,cases.length,'cases,',keys.length,'objects, both roles, night and angle filters, paired navigation, images and mobile width.');
  await call('Browser.close').catch(()=>{});
})().catch(e=>{console.error(e);process.exitCode=1}).finally(()=>browser.kill());
