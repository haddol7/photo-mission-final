'use strict';
const byId=id=>document.getElementById(id);
const cases=JSON.parse(byId('data').textContent);
const objects=new Map(cases.map(c=>[c.objectKey,c.obj]));
const roleName={host:'방장 등록',user:'유저 인증'};
const directions={right:'→ 오른쪽',left:'← 왼쪽',up:'↑ 위',down:'↓ 아래',none:'이동 없음',hold:'유지',closer:'가까이'};
const instanceNames={target:'등록 캔',clone:'복제 캔',glass:'유리병 1',glass2:'유리병 2',metal:'금속 물병',screen:'모니터',other_can:'다른 음료 캔'};
const path=(key,full=false)=>full?'original/'+key+'.png':'preview/'+key+'.jpg';
const node=(tag,text)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;return n};
function link(text,href){const a=node('a',text);a.href=href;return a}
function image(key,alt,full=false){const img=node('img');img.src=path(key,full);img.alt=alt;return img}
function address(params){return '#'+new URLSearchParams(Object.entries(params).filter(([,v])=>v!=null&&v!=='')).toString()}
function angle(pair){return pair?'수평 '+pair[0]+'° / 고도 '+pair[1]+'°':'각도 미기록'}
function delta(a,b){if(!a||!b)return '';const yaw=((a[0]-b[0]+540)%360)-180;
  const fmt=n=>{const v=Math.round(n*10)/10;return (v>0?'+':'')+v+'°'};
  return '방장 첫 사진 대비 수평 '+fmt(yaw)+', 고도 '+fmt(a[1]-b[1])}
function card(href,key,title,lines){const a=link('',href);a.className='card';if(key)a.append(image(key,title));a.append(node('strong',title));
  lines.filter(Boolean).forEach(t=>a.append(node('small',t)));return a}
function home(){const area=byId('objects');area.replaceChildren();
  const pilot=byId('pilot-links');pilot.replaceChildren();
  const trials=[...new Set(cases.filter(c=>c.role==='user'&&c.source.startsWith('yolo-pilot/')&&!c.group.startsWith('예비 실행')).map(c=>c.group))].reverse();
  if(trials.length){
    const label=node('label','후보 탐색 시험 '),sel=node('select'),objects=node('div');
    objects.className='trail';label.append(sel);
    for(const t of trials)sel.add(new Option(t,t));
    for(const primary of ['다중 물체 · YOLOv5 후보 탐색','공통 색상의 밝기를 비교하는 외관 검사','조명 조건을 반영한 외관 검사','외관 차이 검사','YOLOv5 후보 탐색 개선 2차']){
      if(trials.includes(primary)){sel.value=primary;break;}
    }
    const select=()=>{objects.replaceChildren();const name=sel.value;
      for(const [k,n] of new Map(cases.filter(c=>c.group===name).map(c=>[c.objectKey,c.obj]))){
        objects.append(link(n,address({object:k,role:'user',group:name})));
      }};
    sel.onchange=select;select();pilot.append(label,objects);
  }
  pilot.hidden=!pilot.children.length;
  const multi=cases.filter(c=>c.armPeers&&c.method==='yolo');
  byId('multitable').hidden=!multi.length;
  if(multi.length){
    const table=node('table'),head=table.createTHead().insertRow(),body=table.createTBody();
    for(const title of ['촬영 장면','중앙 조준','외관 검사 포함 중앙','YOLO 후보'])head.append(node('th',title));
    table.createCaption().textContent='첫 줄은 1.6초에 촬영을 끝낸 판정입니다. 두 번째 줄은 첫 완료 준비 신호를 받자마자 종료해 얻은 판정입니다.';
    for(const yolo of multi){
      const tr=body.insertRow();tr.append(node('th',yolo.condition+' / '+yolo.lighting));
      for(const item of [...yolo.armPeers.map(id=>cases.find(c=>c.id===id)),yolo]){
        const d=item.scoredDecision;
        const state=d.physical_false_accept?'오승인':d.unattributed_approval?'승인 위치 불명':item.state;
        const cell=tr.insertCell();cell.append(link(state,'#case-'+item.id));
        if(item.earlyFinish){const e=item.earlyFinish;cell.append(node('br'));
          if(e.tested)cell.append(link(e.timestamp+'초 '+(e.pixelStatus==='wrong_object'&&e.status==='자동 승인'?'오승인':e.status),address({case:item.id,frame:e.frame+1})));
          else cell.append(node('small','준비 신호 없음'));}
      }
    }
    byId('multiruns').replaceChildren(table);
    if(multi[0].earlyFinish){
      const agg=node('ul');
      for(const k of ['baseline','central_guard','yolo']){
        const group=cases.filter(c=>c.armPeers&&c.method===k),early=group.flatMap(c=>c.earlyFinish?.tested?[c.earlyFinish]:[]);
        const approved=early.filter(e=>e.status==='자동 승인');
        const fixed=group.map(c=>c.scoredDecision);
        agg.append(node('li',group[0].group.split(' · ').at(-1)+' · 1.6초 정품 승인 '+fixed.filter(d=>d.approved_target===true).length+'건, 오승인 '+fixed.filter(d=>d.physical_false_accept).length+
          '건 / 첫 신호 종료 '+early.length+'건 중 정품 승인 '+approved.filter(e=>e.pixelStatus==='correct_target').length+'건, 오승인 '+approved.filter(e=>e.pixelStatus==='wrong_object').length+'건'));
      }
      byId('multiruns').prepend(agg);
    }
    const stopped=cases.find(c=>c.preflightInput);
    if(stopped)byId('multiruns').append(link('복합 메시 때문에 검수를 중단한 최초 렌더 보기','#case-'+stopped.id));
  }
  for(const [key,name] of objects){const group=cases.filter(c=>c.objectKey===key), hosts=group.filter(c=>c.role==='host');
    const representative=hosts.find(c=>c.state==='등록 성공')||hosts[0]||group[0];
    area.append(card(address({object:key,role:'host'}),representative.frames[0].p,name,
      ['방장 등록 '+hosts.length+'건 · 유저 인증 '+(group.length-hosts.length)+'건']))}
  searchTable();
}
function searchTable(){
  const section=byId('searchruns');section.replaceChildren();
  const samples=cases.filter(c=>c.otherApproach), rows=samples.filter(c=>c.method==='yolo');
  section.hidden=!rows.length;if(section.hidden)return;
  section.append(node('h2','후보 좌표에 맞춰 카메라를 옮긴 결과'),
    node('p','같은 시점에서 같은 거리만큼 접근했습니다. 실제 앱은 화살표와 안내 문구를 보여주며 후보 상자는 표시하지 않습니다. 이 실험의 가상 카메라는 인식기가 고른 상자의 좌표를 받았습니다.'));
  const table=node('table'),head=table.createTHead().insertRow(),body=table.createTBody();
  for(const label of ['원래 장면 / 촬영 동작','중앙까지 거리¹','중앙 인증','외관 포함 중앙','후보 인증'])head.append(node('th',label));
  table.createCaption().textContent='¹등록 캔의 중심과 화면 중앙 사이 거리의 중앙값입니다. 판정 링크를 누르면 해당 촬영을 확인할 수 있습니다.';
  for(const c of rows){
    const group=samples.filter(x=>x.query===c.query),tr=body.insertRow(),name=node('th');
    name.append(link(c.layout,address({case:c.sourceCase,frame:c.searchTrigger.index+1})),node('br'),node('span',c.condition),node('br'),link('첫 촬영 원본',path(c.frames[0].p,true)));tr.append(name);
    const dist=c.searchMeasurement.median_center_error_px;tr.insertCell().textContent=dist==null?'화면 밖':dist.toFixed(2)+' px';
    for(const k of ['baseline','central_guard','yolo']){
      const r=group.find(x=>x.method===k),td=tr.insertCell();
      td.append(link(r.searchFinal.status==='wrong_object'?'오승인':r.state,'#case-'+r.id));
      if(k==='baseline'&&r.searchObserved)td.append(node('br'),link('관찰 영역 · '+(instanceNames[r.searchObserved.instance]||r.searchObserved.instance),address({case:r.id,frame:r.frames.length})));
      if(r.earlyFinish.tested)td.append(node('br'),link('첫 신호 '+r.earlyFinish.status,address({case:r.id,frame:r.earlyFinish.frame+1})));
    }
  }
  section.append(table);
  const skipped=cases.filter(c=>c.searchSkipped),archive=node('details');
  archive.append(node('summary','재조준 신호가 없었던 '+skipped.length+'장면'));
  const list=node('ul');
  for(const c of skipped){const row=node('li');row.append(link(c.searchSource+' · '+c.state,'#case-'+c.id));list.append(row);}
  archive.append(list);section.append(archive,node('h2','최초 촬영 16장면'));
}

const facets=[
  ['layout','장면 배치',c=>c.layout||'기본 시험'],
  ['lighting','조명',c=>c.lighting],['angle','출발 각도',c=>angle(c.frames[0]?.camera)],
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
    cards.append(card(address({...p,case:c.id}),c.frames[0]?.p||c.cover,'#'+c.id+' '+c.state,[context,c.frames.length?angle(c.frames[0].camera):c.cover?'최초 촬영 이미지':'촬영 미실행',role==='user'?c.label+' · '+c.group:c.group]));
  }
  if(!result.length)cards.append(node('p','이 조건에 기록된 사례가 없습니다.'));
}
function frameEvaluation(f){
  const truth=f.sceneEvaluation,details=byId('truthdetails');
  details.hidden=!truth&&!f.framing;if(details.hidden)return;
  const info=byId('truthinfo'),masks=byId('masklinks'),boxes=byId('boxes');
  info.replaceChildren();masks.replaceChildren();
  function mask(name,key){if(key){const a=link(name,'masks/'+key+'.png');a.target='_blank';a.rel='noopener';masks.append(a);}}
  mask('중앙 관찰 마스크',f.observation?.mask);
  for(const t of f.tracks||[])mask('추적 '+t.id+' 관찰 마스크',t.mask);
  const show=byId('truthpoints');
  if(f.framing){
    const g=f.framing;
    info.append(node('p',g.center_distance_px==null?'목표 물체가 화면에 보이지 않습니다.':
      '화면 중심에서 등록 캔까지 '+g.center_distance_px.toFixed(1)+'픽셀 / 캔이 차지한 면적 '+g.image_percent.toFixed(1)+'%'));
    if(show.checked&&g.center_px){
      for(const [name,x,y] of [['화면 중앙',50,50],['캔 중심',100*g.center_px[0]/640,100*g.center_px[1]/480]]){
        const marker=node('span',name);marker.className='centermark';marker.style.left=x+'%';marker.style.top=y+'%';boxes.append(marker);
      }
    }
    return;
  }
  const raw=truth.matches,passed=truth.policy_matches;
  const identified=!!f.proposals;
  if(identified)info.append(node('p','위치를 맞힌 실제 물체 '+raw.length+' / '+truth.objects.filter(x=>x.eligible).length+
    '개 · 인증 후보 선별 후 '+passed.length+'개'));
  const list=node('ul');info.append(list);
  for(const obj of truth.objects){
    const name=instanceNames[obj.id]||obj.id,match=raw.find(m=>m.instance_id===obj.id),kept=passed.find(m=>m.instance_id===obj.id);
    if(show.checked&&obj.box){
      const [l,t,r,b]=obj.box,s=node('span');s.className='truthbox';
      Object.assign(s.style,{left:100*l+'%',top:100*t+'%',width:100*(r-l)+'%',height:100*(b-t)+'%'});
      s.append(node('span',name));boxes.append(s);
    }
    let note=obj.visible_pixels+'픽셀 보임';
    if(!obj.eligible)note+=' / 보이는 영역이 작아 위치 채점 제외';
    else if(identified){
      if(match)note+=' / 후보 '+(match.detection_index+1)+' 위치 일치';
      else note+=' / 위치 검출 누락';
      if(match&&obj.coco)note+=truth.class_matches.some(m=>m.instance_id===obj.id)?' / 분류 일치':' / 분류 불일치';
      if(match&&!obj.coco)note+=' / 캔 전용 COCO 클래스 없음';
      if(kept)note+=' / 선별 후 후보 '+(kept.detection_index+1);
      else if(match)note+=' / 선별 후 대응 없음';
    }
    if(obj.id==='screen')note+=' / 모니터 분류의 비교값은 tv';
    list.append(node('li',name+' — '+note));
  }
  if(identified&&truth.unmatched_detection_indices.length)
    info.append(node('p','시험 물체와 대응하지 않은 후보 '+truth.unmatched_detection_indices.map(i=>i+1).join(', ')));
  const d=active.scoredDecision;
  if(d?.selected_box&&d.status==='approved'&&frameIndex===active.frames.length-1){
    const [l,t,r,b]=d.selected_box,s=node('span');s.className='approved-region';
    Object.assign(s.style,{left:100*l+'%',top:100*t+'%',width:100*(r-l)+'%',height:100*(b-t)+'%'});
    boxes.append(s);info.append(node('small','연두색 이중선은 최종 승인 판정에 사용한 영역입니다.'));
  }
  if(f.observation?.observed_box){
    const [l,t,r,b]=f.observation.observed_box,s=node('span');s.className='observation';
    Object.assign(s.style,{left:100*l+'%',top:100*t+'%',width:100*(r-l)+'%',height:100*(b-t)+'%'});
    boxes.append(s);
  }
  if(masks.childElementCount)info.append(node('small','흰 점선은 인증기가 관찰한 전경입니다. 자홍 점선은 Blender의 정답 위치입니다.'));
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
      if(p.recommended||(tr&&tr.id===f.selectedTrack)){box.style.borderColor='#54efd0';box.firstChild.style.background='#54efd0';}
      if(tr?.observed_box){
        const outline=node('span'),[l,t,r,b]=tr.observed_box;
        outline.className='observation';Object.assign(outline.style,{left:100*l+'%',top:100*t+'%',width:100*(r-l)+'%',height:100*(b-t)+'%'});
        boxes.append(outline);
      }
      const tracking=tr?' (추적 '+tr.id+(tr.id===f.selectedTrack?', 안내 대상':'')+
        (tr.count!=null?', 일치 근거 '+tr.count+'프레임':'')+')':'';
      const duplicate=f.duplicates?.some(t=>t.cls===p.cls&&t.box.every((x,i)=>x===p.box[i]));
      const a=tr?.appearance;
      const appearance=a?.available?' / 전경의 새 색상 영역 '+(a.fraction*100).toFixed(1)+'%'+(a.conflict?' (외관 차이 감지)':''):
        a?.reason==='incomparable_foreground_exposure'?' / 등록 때와 밝기 차이가 커 색상 비교를 건너뜀':'';
      return (j+1)+'. '+p.cls+' '+Math.round(p.conf*100)+'%'+(p.recommended?' (등록 모습과 유사)':'')+tracking+(duplicate?' (중복 후보 제외)':'')+appearance;
    });
    info.textContent=labels.length?'YOLOv5 후보 '+labels.join(' / '):'이 프레임에서 YOLOv5가 검출한 후보가 없습니다.';
    if(boxes.querySelector('.observation'))info.textContent+=' / 흰 점선은 인증기가 관찰한 전경 영역입니다.';
  }
  frameEvaluation(f);
  byId('step').textContent=(i+1)+' / '+fs.length;byId('left').disabled=!i;byId('right').disabled=i===fs.length-1;
  byId('guide').textContent=[directions[f.guide]||f.guide,f.why].filter(Boolean).join(' · ')||'실행 안내 미기록';
  byId('metrics').textContent=[f.timestamp!=null?'영상 '+f.timestamp+'초':'',angle(f.camera),delta(f.camera,active.refs[0]?.camera),
    f.views!=null?'수집한 시점 '+f.views+'개':'',f.inliers!=null?'기하 검증 대응점 '+f.inliers+'개':'',
    f.ready?'완료 준비됨':(f.sceneEvaluation||f.framing)?'완료 준비 전':''].filter(Boolean).join(' / ');
  Array.from(byId('strip').children).forEach((b,j)=>b.classList.toggle('on',i===j));
}
function detail(c,p){
  active=c;byId('title').textContent=c.obj+' · '+roleName[c.role]+' #'+c.id;
  byId('meta').textContent=[c.group,c.label,c.lighting,c.state].join(' / ');
  byId('back').textContent=c.obj+' '+roleName[c.role]+' 목록';byId('back').href=address({...p,object:c.objectKey,role:c.role,case:null});
  byId('note').textContent=c.note||c.state;byId('source').textContent='판정 로그 '+c.source;
  if(c.usedFallback)byId('source').prepend(node('p','YOLO 유효 후보 없음 / 기존 중앙 인증 결과 적용'));
  if(c.route==='candidate')byId('source').prepend(node('p','검출 후보별로 인증 실행'));
  if(c.bankHash)byId('source').append(node('br'),node('span','공통 방장 등록 자료 SHA256 '+c.bankHash));
  if(c.armPeers){
    byId('meta').textContent+=' / '+c.layout+' / '+c.query;
    const d=c.scoredDecision;
    byId('note').append(node('p','정해진 촬영을 끝낸 '+c.frames.at(-1).timestamp+'초 시점의 판정입니다.'));
    if(c.earlyFinish){const e=c.earlyFinish;
      if(e.tested){
        const tag=e.status==='자동 승인'&&e.pixelStatus==='wrong_object'?'오승인':e.status;
        const a=link('첫 완료 준비 신호 '+e.timestamp+'초에 종료 · '+tag,address({case:c.id,frame:e.frame+1}));
        byId('note').append(node('p'),a,node('br'),node('span','실제 관찰한 물체 · '+(instanceNames[e.instance]||e.instance||'위치 대응 없음')));
        if(e.mask)byId('note').append(node('br'),link('첫 신호에서 종료한 실제 전경 마스크','masks/'+e.mask+'.png'));
      }else byId('note').append(node('p','완료 준비 신호가 없어 첫 신호 종료 시험은 실행되지 않았습니다.'));
    }
    const selected=d.approved_instance_id?(instanceNames[d.approved_instance_id]||d.approved_instance_id):'위치 대응 없음';
    if(d.status==='approved')byId('note').append(node('p','승인 위치의 실물 · '+selected+
      (d.selected_target_iou!=null?' / 등록품과 위치 겹침 '+Math.round(d.selected_target_iou*100)+'%':'')));
    byId('note').append(node('p','등록품 재조준 안내 '+d.correct_guidance_frames+'프레임 / 다른 물체 재조준 안내 '+d.wrong_guidance_frames+'프레임'));
    if(c.timing)byId('note').append(node('p','고정 영상 '+c.timing.frame_count+'프레임 계산 '+(c.timing.serial_wall_ms/1000).toFixed(2)+'초 (WSL, 캐시 준비 후)'));
    for(const id of c.armPeers){const p=cases.find(x=>x.id===id);byId('note').append(node('br'),link(p.group+' ('+p.state+')','#case-'+id));}
    byId('source').append(node('br'),node('span','실물 대조 '+c.scoreSource));
    byId('source').append(node('p','이 장면의 인증 대상은 방장이 등록한 음료 캔입니다. 병 여러 개의 위치와 분류도 따로 채점했습니다.'));
    for(const h of cases.filter(x=>x.hostRecheck||x.cleanBottleHost))byId('source').append(link((h.cleanBottleHost?'분리한 흰 병':h.obj)+' 등록 재시험','#case-'+h.id),node('br'));
  }
  if(c.sourceCase){
    const trigger=c.searchTrigger;
    byId('note').append(node('br'),link(trigger?'최초 후보 선택과 안내 '+trigger.timestamp+'초':'선행 촬영 결과 보기',trigger?address({case:c.sourceCase,frame:trigger.index+1}):'#case-'+c.sourceCase));
    if(c.otherApproach){
      const measure=c.searchMeasurement,other=cases.find(x=>x.id===c.otherApproach),e=c.earlyFinish;
      byId('meta').textContent+=' / '+c.condition;
      byId('note').append(node('p','5프레임 중앙 거리 '+measure.median_center_error_px+'픽셀 / 화면 점유율 중앙값 '+measure.median_image_percent+'%'));
      if(c.searchFinal.instance)byId('note').append(node('p','촬영 끝에서 승인한 물체 · '+(instanceNames[c.searchFinal.instance]||c.searchFinal.instance)));
      if(c.searchObserved)byId('note').append(node('p','마지막 관찰 영역은 '+(instanceNames[c.searchObserved.instance]||c.searchObserved.instance)+'에 해당합니다. 등록 캔의 가시 영역과 픽셀 IoU는 '+c.searchObserved.targetIou.toFixed(3)+'입니다.'));
      if(e.tested)byId('note').append(link('첫 준비 신호에서 실제 종료 · '+(e.pixelStatus==='wrong_object'?'오승인':e.status),address({case:c.id,frame:e.frame+1})),node('br'));
      else byId('note').append(node('p','첫 준비 신호가 없어 즉시 종료 시험은 미실행입니다.'));
      byId('note').append(link('같은 인증기로 '+other.condition+' 보기 ('+other.state+')','#case-'+other.id));
      for(const id of c.sameApproach){const peer=cases.find(x=>x.id===id);byId('note').append(node('br'),link(peer.group+' ('+peer.state+')','#case-'+id));}
      byId('source').append(node('p','후보 상자와 위치 표식은 Blender 검증용입니다. 실제 앱에는 후보 상자가 표시되지 않습니다.'));
      byId('source').append(link('가상 카메라를 움직이기 직전의 복원 사진',path(c.restoredFrame,true)),node('br'),
        node('span','출발 장면 물체 ID 픽셀 일치 '+(c.layoutAgreement*100).toFixed(1)+'% / 이동 거리 '+c.travelMeters.toFixed(3)+'m'));
    }
  }
  for(const follow of cases.filter(x=>x.sourceCase===c.id&&(x.method==='yolo'||x.searchSkipped))){
    byId('note').append(node('br'),link(follow.searchSkipped?'두 후속 촬영 미실행':follow.condition+' 후 인증 ('+follow.state+')','#case-'+follow.id));
  }
  if(c.hostRecheck && c.state!=='등록 성공'){
    byId('note').append(node('p','방장 등록 '+c.frames.length+'프레임 촬영. 이 병을 목표로 하는 참가자 인증은 등록 미완료로 실행되지 않았습니다.'));
    byId('note').append(link('등록 캔 주변에서 병을 검출한 시험 보기',address({object:'CokeCan',role:'user',group:'다중 물체 · YOLOv5 후보 탐색'})));
  }
  if(c.cleanBottleHost)byId('note').append(node('p','단일 병의 실제 등록 입력 '+c.frames.length+'장 / 미리 정한 참가자 시험 '+c.plannedQueries.length+'개'));
  if(c.methodPair){
    const other=cases.find(row=>row.id===c.methodPair);
    byId('note').append(node('br'),link('같은 프레임으로 '+other.group+' 결과 보기 ('+other.state+')','#case-'+other.id));
  }
  if(c.previousCase){
    const before=cases.find(x=>x.id===c.previousCase);
    byId('note').append(node('br'),link((c.baselineCase?before.group:'같은 입력의 개선 전 판정')+' 보기 ('+c.previousState+')','#case-'+c.previousCase));
  }
  if(c.baselineCase){
    const baseline=cases.find(x=>x.id===c.baselineCase);
    byId('note').append(node('br'),link('기존 중앙 조준 결과 보기 ('+baseline.state+')','#case-'+baseline.id));
  }
  if(c.intermediateCase){
    const mid=cases.find(x=>x.id===c.intermediateCase);
    byId('note').append(node('br'),link(mid.group+' 결과 보기 ('+mid.state+')','#case-'+mid.id));
  }
  if(c.firstCapture){
    const a=link('최초 촬영 결과 보기','#case-'+c.firstCapture);
    byId('note').append(node('br'),a);
    if(c.trigger)byId('note').append(node('br'),link('최초 안내 프레임 보기 ('+c.trigger.timestamp+'초)',address({case:c.firstCapture,frame:c.trigger.index+1})));
  }
  for(const next of cases.filter(x=>x.firstCapture===c.id&&x.method==='yolo')){
    byId('note').append(node('br'),link(next.group+' ('+next.state+')','#case-'+next.id));
  }
  for(const next of cases.filter(x=>x.intermediateCase===c.id)){
    byId('note').append(node('br'),link(next.group+' 결과 보기 ('+next.state+')','#case-'+next.id));
  }
  for(const next of cases.filter(x=>x.baselineCase && (x.previousCase===c.id||x.baselineCase===c.id))){
    byId('note').append(node('br'),link(next.group+' 결과 보기 ('+next.state+')','#case-'+next.id));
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
  byId('full').parentElement.hidden=!c.frames.length;
  if(c.frames.length)showFrame(Math.max(0,Math.min(c.frames.length-1,(parseInt(p.frame,10)||1)-1)));
}
function route(){
  const hash=location.hash.slice(1), legacy=/^case-(\d+)$/.exec(hash);
  const p=Object.fromEntries(new URLSearchParams(hash));const c=cases.find(x=>x.id===Number(legacy?legacy[1]:p.case));
  if(p.role!=='user')p.role='host';const list=objects.has(p.object)&&!c;
  byId('home').hidden=!!c||list;byId('list').hidden=!list;byId('detail').hidden=!c;
  if(c)detail(c,p);else if(list)listing(p);else{home();if(hash==='multi'||hash==='search-utility')byId('multitable').open=true;}
  window.scrollTo(0,0);
}
byId('left').onclick=()=>showFrame(frameIndex-1);byId('right').onclick=()=>showFrame(frameIndex+1);
byId('truthpoints').onchange=()=>showFrame(frameIndex);
window.addEventListener('hashchange',route);route();
