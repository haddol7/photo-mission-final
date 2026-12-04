'use strict';
const byId=id=>document.getElementById(id);
const cases=JSON.parse(byId('data').textContent);
const objects=new Map(cases.map(c=>[c.objectKey,c.obj]));
const roleName={host:'방장 등록',user:'유저 인증'};
const directions={right:'→ 오른쪽',left:'← 왼쪽',up:'↑ 위',down:'↓ 아래',none:'이동 없음',hold:'유지',closer:'가까이'};
const path=(key,full=false)=>full?'original/'+key+'.png':'preview/'+key+'.jpg';
const node=(tag,text)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;return n};
function link(text,href){const a=node('a',text);a.href=href;return a}
function image(key,alt,full=false){const img=node('img');img.src=path(key,full);img.alt=alt;return img}
function address(params){return '#'+new URLSearchParams(Object.entries(params).filter(([,v])=>v!=null&&v!=='')).toString()}
function angle(pair){return pair?'수평 '+pair[0]+'° / 고도 '+pair[1]+'°':'각도 미기록'}
function delta(a,b){if(!a||!b)return '';const yaw=((a[0]-b[0]+540)%360)-180;
  const fmt=n=>{const v=Math.round(n*10)/10;return (v>0?'+':'')+v+'°'};
  return '방장 첫 사진 대비 수평 '+fmt(yaw)+', 고도 '+fmt(a[1]-b[1])}
function card(href,key,title,lines){const a=link('',href);a.className='card';a.append(image(key,title),node('strong',title));
  lines.filter(Boolean).forEach(t=>a.append(node('small',t)));return a}
function home(){const area=byId('objects');area.replaceChildren();
  const matched=cases.filter(c=>c.group==='YOLOv5 후보 탐색');
  const pilot=byId('pilot-links');pilot.hidden=!matched.length;pilot.replaceChildren();
  if(matched.length){
    pilot.append(node('strong','YOLOv5 비교 보기'));
    for(const [k,n] of new Map(matched.map(c=>[c.objectKey,c.obj]))){
      pilot.append(link(n,address({object:k,role:'user',group:'YOLOv5 후보 탐색'})));
    }
  }
  for(const [key,name] of objects){const group=cases.filter(c=>c.objectKey===key), hosts=group.filter(c=>c.role==='host');
    const representative=hosts.find(c=>c.state==='등록 성공')||hosts[0]||group[0];
    area.append(card(address({object:key,role:'host'}),representative.frames[0].p,name,
      ['방장 등록 '+hosts.length+'건 · 유저 인증 '+(group.length-hosts.length)+'건']))}}

const facets=[
  ['layout','장면 배치',c=>c.layout||'기본 시험'],
  ['lighting','조명',c=>c.lighting],['angle','출발 각도',c=>angle(c.frames[0].camera)],
  ['group','시험 종류',c=>c.group],['label','입력 종류',c=>c.label],['state','판정',c=>c.state]
];
let active=null,frameIndex=0;
function listing(p){
  const key=p.object, role=p.role, scope=cases.filter(c=>c.objectKey===key);
  byId('objectTitle').textContent=objects.get(key);
  byId('roles').replaceChildren(...Object.entries(roleName).map(([r,name])=>{
    const a=link(name+' '+scope.filter(c=>c.role===r).length+'건',address({object:key,role:r}));
    a.setAttribute('aria-current',String(role===r));return a}));
  const rows=scope.filter(c=>c.role===role&&(!p.host||String(c.hostId)===p.host));
  const change=patch=>address({...p,page:null,...patch});
  const lights=[...new Set(rows.map(c=>c.lighting).filter(l=>l!=='조명 미기록'))];
  byId('rolesummary').textContent=(p.host?'방장 등록 #'+p.host+'에 연결된 인증 · ':'')+
    (lights.length?'기록된 조명: '+lights.join(', '):'이 시험에는 조명 구분 기록이 없습니다.');
  const filters=byId('filters');filters.replaceChildren();
  for(const [field,title,value] of facets){
    const values=[...new Set(rows.map(value))];
    if(values.length<2&&!p[field])continue;
    const label=node('label',title), select=node('select');select.id='filter-'+field;
    select.add(new Option('전체',''));for(const v of values)select.add(new Option(v,v));select.value=p[field]||'';
    select.onchange=()=>location.hash=change({[field]:select.value});label.append(select);filters.append(label);
  }
  const result=rows.filter(c=>facets.every(([field,,value])=>!p[field]||value(c)===p[field])&&
    (!p.miss||c.label==='같은 물체'&&c.state!=='자동 승인'&&c.state!=='등록 실패로 미실행'));
  byId('miss').hidden=role!=='user';byId('miss').setAttribute('aria-pressed',String(!!p.miss));
  byId('miss').classList.toggle('on',!!p.miss);byId('miss').onclick=()=>location.hash=change({miss:p.miss?null:1});
  byId('reset').onclick=()=>location.hash=address({object:key,role});
  const pages=Math.ceil(result.length/8),page=Math.min(Math.max(parseInt(p.page,10)||1,1),Math.max(1,pages));
  byId('total').textContent=result.length+'건';byId('page').textContent=pages?page+' / '+pages:'';
  for(const [id,step] of [['prev',-1],['next',1]]){const btn=byId(id);btn.hidden=pages<=1;btn.disabled=page+step<1||page+step>pages;btn.onclick=()=>location.hash=address({...p,page:page+step})}
  const cards=byId('cards');cards.replaceChildren();
  for(const c of result.slice((page-1)*8,page*8)){
    const context=[c.lighting,c.condition].filter((v,i,a)=>v&&a.indexOf(v)===i&&!v.includes('_')).join(' · ');
    cards.append(card(address({...p,case:c.id}),c.frames[0].p,'#'+c.id+' '+c.state,[context,angle(c.frames[0].camera),role==='user'?c.label+' · '+c.group:c.group]));
  }
  if(!result.length)cards.append(node('p','이 조건에 기록된 사례가 없습니다.'));
}
function showFrame(i){
  frameIndex=i;const fs=active.frames,f=fs[i];
  byId('hero').src=path(f.p,true);byId('full').href=byId('original').href=path(f.p,true);
  const proposals=f.proposals, boxes=byId('boxes'), info=byId('boxinfo');
  boxes.replaceChildren();info.hidden=!proposals;
  if(proposals){
    const labels=proposals.map((p,j)=>{
      const [x1,y1,x2,y2]=p.box;
      const box=node('span');box.className='proposal';
      Object.assign(box.style,{left:(100*x1)+'%',top:(100*y1)+'%',width:(100*(x2-x1))+'%',height:(100*(y2-y1))+'%'});
      box.append(node('span',j+1));boxes.append(box);
      const tr=f.tracks?.find(t=>t.cls===p.cls&&t.box.every((x,i)=>x===p.box[i]));
      if(tr&&tr.id===f.selectedTrack){box.style.borderColor='#54efd0';box.firstChild.style.background='#54efd0';}
      const tracking=tr?' (추적 '+tr.id+(tr.id===f.selectedTrack?', 안내 대상':'')+')':'';
      return (j+1)+'. '+p.cls+' '+Math.round(p.conf*100)+'%'+tracking;
    });
    info.textContent=labels.length?'YOLOv5 후보 '+labels.join(' / '):'이 프레임에서 YOLOv5가 검출한 후보가 없습니다.';
  }
  byId('step').textContent=(i+1)+' / '+fs.length;byId('left').disabled=!i;byId('right').disabled=i===fs.length-1;
  byId('guide').textContent=[directions[f.guide]||f.guide,f.why].filter(Boolean).join(' · ')||'실행 안내 미기록';
  byId('metrics').textContent=[angle(f.camera),delta(f.camera,active.refs[0]?.camera),
    f.views!=null?'수집한 시점 '+f.views+'개':'',f.inliers!=null?'기하 검증 대응점 '+f.inliers+'개':'',
    f.ready?'완료 준비됨':''].filter(Boolean).join(' / ');
  Array.from(byId('strip').children).forEach((b,j)=>b.classList.toggle('on',i===j));
}
function detail(c,p){
  active=c;byId('title').textContent=c.obj+' · '+roleName[c.role]+' #'+c.id;
  byId('meta').textContent=[c.group,c.label,c.lighting,c.state].join(' / ');
  byId('back').textContent=c.obj+' '+roleName[c.role]+' 목록';byId('back').href=address({...p,object:c.objectKey,role:c.role,case:null});
  byId('note').textContent=c.note||c.state;byId('source').textContent='판정 로그 '+c.source;
  if(c.usedFallback)byId('source').prepend(node('p','YOLO 유효 후보 없음 / 기존 중앙 인증 결과 적용'));
  if(c.methodPair){
    const other=cases.find(row=>row.id===c.methodPair);
    byId('note').append(node('br'),link('같은 프레임으로 '+other.group+' 결과 보기 ('+other.state+')','#case-'+other.id));
  }
  if(c.previousCase){
    byId('note').append(node('br'),link('같은 입력의 개선 전 판정 보기 ('+c.previousState+')','#case-'+c.previousCase));
  }
  if(c.backgroundPair){
    byId('meta').textContent+=' / '+c.layout;
    byId('note').append(node('br'),link('같은 입력 조건에서 다른 배경 보기','#case-'+c.backgroundPair));
  }
  if(c.sourceURL){const credit=link('3D 모델 원본 및 제작자',c.sourceURL);credit.target='_blank';credit.rel='noopener';byId('source').append(node('br'),credit)}
  if(c.credit){byId('source').append(node('br'),link(c.credit,c.licenseURL))}
  if(c.sceneCredits){const notes=node('details');notes.append(node('summary','장면에 사용한 생활용품 모델 출처'));
    for(const asset of c.sceneCredits){const row=node('div');row.append(link(asset.name+' / '+asset.author,asset.url),document.createTextNode(' · '),link('CC BY 3.0',asset.license));notes.append(row)}
    byId('source').append(notes)}
  byId('reference').hidden=!c.refs.length;byId('refCaption').textContent=c.refs.length?'방장 등록 첫 입력':'';
  if(c.refs.length){byId('reference').href=path(c.refs[0].p,true);byId('refImg').src=path(c.refs[0].p)}
  const host=byId('hostLink');host.hidden=!c.hostId;if(c.hostId){host.href='#case-'+c.hostId;host.textContent='방장 등록 #'+c.hostId+' 전체 보기'}
  byId('registration').textContent=c.register?'촬영 격자 기준 · '+c.register:'';
  const n=c.role==='host'?cases.filter(q=>q.hostId===c.id).length:0, children=byId('children');
  children.hidden=!n;if(n){children.textContent='이 등록의 유저 인증 '+n+'건';children.href=address({object:c.objectKey,role:'user',host:c.id})}
  byId('strip').replaceChildren(...c.frames.map((f,j)=>{const b=node('button');b.append(image(f.p,(j+1)+'번째 프레임'));b.onclick=()=>showFrame(j);return b}));
  showFrame(0);
}
function route(){
  const hash=location.hash.slice(1), legacy=/^case-(\d+)$/.exec(hash);
  const p=Object.fromEntries(new URLSearchParams(hash));const c=cases.find(x=>x.id===Number(legacy?legacy[1]:p.case));
  if(p.role!=='user')p.role='host';const list=objects.has(p.object)&&!c;
  byId('home').hidden=!!c||list;byId('list').hidden=!list;byId('detail').hidden=!c;
  if(c)detail(c,p);else if(list)listing(p);else home();
  window.scrollTo(0,0);
}
byId('left').onclick=()=>showFrame(frameIndex-1);byId('right').onclick=()=>showFrame(frameIndex+1);
window.addEventListener('hashchange',route);route();
