"""Build an offline viewer from recorded trials and verify every archived original."""
import hashlib
import html
import json
import math
import os
import shutil
from collections import Counter
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

HERE = Path(__file__).resolve().parent
AUDIT = HERE.parent
ROOT = AUDIT.parent.parent
OUT = ROOT / '사진미션_테스트_갤러리'
PHOTOS = OUT / 'original'
THUMBS = OUT / 'preview'
for folder in (PHOTOS, THUMBS):
    folder.mkdir(parents=True, exist_ok=True)

def read(path):
    return json.loads(path.read_text(encoding='utf-8'))

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

photos = {}
camera_angles = {}
cases = []
subjects = {'radio':'라디오','road_barrier':'방호벽','street_lamp':'가로등','box':'상자','barrel':'드럼통','hydrant':'소화전','aircon':'실외기','trash_can':'쓰레기통'}
labels = {'same_instance':'같은 물체','different_instance':'다른 물체','target_absent':'대상 없음','frozen_rgb':'정지 화면 반복','replay':'정지 화면 반복','print_replay':'인쇄물 재촬영','screen_replay':'화면 재촬영','enroll':'방장 등록'}
states = {'registered':'등록 성공','approved':'자동 승인','review':'수동 검토','retry':'재촬영','rejected':'거절','not_registered':'등록 실패로 미실행'}
conditions = {'day':'주간','night_lit':'야간 조명','near_day':'주간 근거리','far_day':'주간 원거리','distance_day':'주간 거리 변화','dusk':'해질녘','light_fog':'약한 안개','exact_rgb_repeat':'원본 프레임 반복'}

def photo(base, item):
    key = item['sha256']
    src = base / item['path']
    pose = item.get('camera_pose', {})
    if key not in camera_angles and pose.get('location') and pose.get('focus'):
        x,y,z = (a-b for a,b in zip(pose['location'],pose['focus'],strict=True))
        if math.hypot(x,y)>1e-8:
            camera_angles[key]=[round(math.degrees(math.atan2(y,x)),1),
                                round(math.degrees(math.atan2(z,math.hypot(x,y))),1)]
    if key not in photos:
        if digest(src) != key:
            raise ValueError(src)
        dst = PHOTOS / (key + '.png')
        if not dst.exists():
            # Keep a self-contained copy so a future edit of the source cannot change evidence.
            shutil.copyfile(src, dst)
        if digest(dst) != key:
            raise ValueError(dst)
        with Image.open(dst) as im:
            assert im.format == 'PNG'
            im.thumbnail((360, 235))
            im.convert('RGB').save(THUMBS / (key + '.jpg'), quality=85)
        photos[key] = str(src.relative_to(ROOT))
    return key

def frame(key, trace=None):
    t = trace or {}
    return {'p':key, 'guide':t.get('arrow', t.get('direction','')), 'why':t.get('reason',''),
            'pose':t.get('pose'), 'views':t.get('views'), 'inliers':t.get('inliers'), 'ready':t.get('ready')}

def add(group, obj, label, state, condition, frames, *, refs=(), note='', register='', source='', parent=None, lighting=None):
    case = dict(id=len(cases)+1,group=group,obj=subjects.get(obj,obj),objectKey=obj,role='host' if label=='enroll' else 'user',
                hostId=parent,lighting=conditions.get(lighting or condition,'조명 미기록') if lighting or condition in ('day','night_lit','dusk','light_fog') else '조명 미기록',
                label=labels.get(label,label),
                state=states[state],condition=conditions.get(condition,condition),frames=frames,
                refs=list(refs),note=note,register=register,source=source)
    assert frames
    cases.append(case)
    return case

def index_grid(folder):
    result = {}
    for target in read(folder/'manifest.json')['targets']:
        for q in target['queries']:
            for f in q['frames']:
                result[f['sha256']] = (folder,f)
    return result

def recorded(trace, grid, field):
    return [frame(photo(*grid[t[field]]),t) for t in trace]

def pos(start):
    return ', '.join(str(i) for i in start)

hostgrid = index_grid(HERE/'fine-grid')
membergrid = index_grid(AUDIT/'feedback-arrows/grid')
hosts = {}
for name, group in [('fine-paced-verified','새 방장 등록'),('fine-old','개선 전 방장 등록')]:
    for r in read(HERE/name/'results.json')['rows']:
        fs = recorded(r['trace'],hostgrid,'rgb')
        c = add(group,r['target'],'enroll',r['status'],'day',fs,register='출발 각도 '+pos(r['start']),source=name+'/results.json')
        if name == 'fine-paced-verified':
            hosts[r['target'],tuple(r['start'])] = c
for obj in ('radio','road_barrier'):
    name = 'fine-paced-verified/'+obj+'-linked.json'
    for r in read(HERE/name):
        host = hosts[obj,tuple(r['host_start'])]
        add('새 등록 후 인증',obj,r['label'],r['status'],r['light'],recorded(r['trace'],membergrid,'rgb_sha256'),
            refs=[host['frames'][0]],register=f"등록 #{host['id']} · 방장 {pos(r['host_start'])}° / 참가자 {pos(r['start'])}°",
            note=r['trace'][-1]['reason'],source=name,parent=host['id'])

sweep = AUDIT/'diversity-1125/rgb-fixture'
old_refs = {t['id']:frame(photo(sweep,t['registration'][0])) for t in read(sweep/'sweep-queries.json')['targets'] if t['id']!='box'}
for r in read(HERE/'retained.json'):
    add('기존 등록 자료로 인증',r['obj'],r['label'],r['status'],r['light'],recorded(r['trace'],membergrid,'rgb_sha256'),
        refs=[old_refs[r['obj']]],register='참가자 출발 '+pos(r['start'])+'°',note=r['trace'][-1]['reason'],source='retained.json')

def fixed(result_path, base, group, manifest_hash, plan_path, close=False, registration_light=None, manifest_name='manifest.json'):
    assert digest(base/manifest_name) == manifest_hash
    manifest = read(base/manifest_name)
    scene=manifest['scene']
    assert digest(plan_path)==scene.get('gallery_plan_sha256',scene['configuration']['plan_sha256'])
    plans = {t['id']:t for t in read(plan_path)['targets']}
    specs = manifest['targets']
    raw = read(result_path)
    for i,t in enumerate(specs):
        obj=t['id']
        row=raw if close else raw['runs']['candidate']['rows'][i]
        bypath={f['path']:f for f in t['registration']}
        if close:
            reference=frame(photo(base,t['registration'][0]))
            host_id=None
        else:
            assert row['target']==obj
            reg=row['registration']
            fs=[frame(photo(base,bypath[v['path']]),v) for v in reg['trace']]
            reference=fs[0]
            host_id=add(group+' 등록',obj,'enroll',reg['status'],'',fs,note=reg.get('reason',''),source=result_path.name,lighting=registration_light)['id']
        for q in t['queries']:
            result=row['queries'][q['id']]
            assert result['label']==q['label']
            trace=result['trace']
            if trace:
                assert [s['path'] for s in trace]==[f['path'] for f in q['frames']]
            fs=[frame(photo(base,f),trace[j] if trace else None) for j,f in enumerate(q['frames'])]
            note=result.get('reason','') or (trace[-1]['reason'] if trace else '')
            if not trace:
                assert result['status']=='not_registered'
                note='등록이 실패해 인증기를 실행하지 않았습니다. 아래는 시험에 예정된 입력 사진입니다.'
            plan_query=next(qp for qp in plans[obj]['queries'] if qp['id']==q['id'])
            lights={f.get('lighting') for f in plan_query['frames']}
            light=lights.pop() if len(lights)==1 else None
            rowcase=add(group,obj,result['label'],result['status'],q['condition'],fs,refs=[reference],note=note,source=result_path.name,
                parent=host_id,lighting=light)
            if 'registration_layout' in scene:
                rowcase['layout']=('인증 대상이 옆에 있고 중앙은 다른 물건' if q['id'].endswith('_target_at_side') else
                                   '중앙 물건 단독' if q['id'].endswith('_solo') else '중앙 물건과 주변 물건 2개')
                rowcase['condition']=rowcase['layout']

for size,group in [(55,'다섯 물체 고정 경로'),(42,'세 물체 고정 경로')]:
    baseline=read(HERE/f'regression{size}.json')
    path=Path(baseline['input_manifest'])
    plan_path=AUDIT/('fixed_scene_plan.json' if size==55 else 'diversity-1125/plan.json')
    fixed(HERE/f'verified-regression{size}.json',path.parent,group,baseline['manifest_sha256'],plan_path)
close_path=HERE/'verified-close.json'
fixed(close_path,AUDIT/'v5-lamp-protocol/fixture-guided-head-height-midday','가로등 등머리',read(close_path)['query_sha256'],AUDIT/'v5-lamp-registration/guided_query_plan_v2.json',True)

public_dir=AUDIT/'public-objects'
public_names={'WaterBottle':'금속 물병','Avocado':'아보카도','Lantern':'목재 랜턴','BoomBox':'휴대용 스테레오','AntiqueCamera':'삼각대 카메라'}
subjects.update(public_names)
if (public_dir/'provenance.json').exists():
    provenance=read(public_dir/'provenance.json')
    for model in public_names:
        folder=public_dir/model
        result_path=folder/'results.json'
        if not result_path.is_file():
            break  # Keep case numbers stable as completed runs are appended.
        data=read(result_path)
        first=len(cases)
        fixed(result_path,folder/'fixture','외부 공개 모델',data['manifest_sha256'],folder/'plan.json',registration_light='day')
        for case in cases[first:]:
            case['sourceURL']=provenance[model]['source']
            case['source']='public-objects/'+model+'/results.json'

daily=AUDIT/'everyday-objects'
daily_names={'CokeBottle':'콜라병 모형 (라벨 없음)','CokeCan':'코카콜라 캔 스캔','Pepsi':'펩시 저해상도 모형','iMacPro':'iMac Pro 모형 (화면 미구현)'}
subjects.update(daily_names)
def credit_daily(case,model):
    info=read(daily/'provenance.json')[model]
    case.update(sourceURL=info['source'],credit=info['author']+' · CC BY 3.0 · 크기와 배치 조정',licenseURL=info['license_url'])
for model in daily_names:
    folder=daily/model
    if not (folder/'results.json').exists():break
    first=len(cases)
    fixed(folder/'results.json',folder/'fixture','생활용품 단독',read(folder/'results.json')['manifest_sha256'],folder/'plan.json',registration_light='day')
    for c in cases[first:]:
        credit_daily(c,model)
        c['source']='everyday-objects/'+model+'/results.json'

for model in ('CokeCan','barrel','iMacPro'):
    folder=AUDIT/'clutter'/model
    for bank,title in [('solo','단독 등록'),('clutter','혼잡 등록')]:
        result_path=folder/(bank+'-results.json')
        if not result_path.exists():continue
        first=len(cases)
        fixed(result_path,folder,'다중 물체 비교 · '+title,read(result_path)['manifest_sha256'],folder/'gallery-plan.json',
              registration_light='day',manifest_name=bank+'.json')
        for c in cases[first:]:
            c['source']='clutter/'+model+'/'+result_path.name
            if model in daily_names:credit_daily(c,model)
            c['sceneCredits']=[{'name':v['title'],'author':v['author'],'url':v['source'],'license':v['license_url']}
                               for v in read(daily/'provenance.json').values()]

background_runs=[('CokeCan','plain'),('CokeCan','shelf'),('barrel','plain')]
if all((AUDIT/'busy-background'/model/(bank+'-results.json')).exists() for model,bank in background_runs):
    for model,bank in background_runs:
        folder=AUDIT/'busy-background'/model
        path=folder/(bank+'-results.json')
        first=len(cases)
        bank_name='기존 야외 배경' if bank=='plain' else '상품 진열대 배경'
        fixed(path,folder,'배경 비교 · 방장 '+bank_name,read(path)['manifest_sha256'],folder/'plan.json',
              registration_light='day',manifest_name=bank+'.json')
        host,*participants=cases[first:]
        host['layout']=bank_name
        spec=read(folder/(bank+'.json'))['targets'][0]['queries']
        by_key={q['id']:c for q,c in zip(spec,participants,strict=True)}
        for key,c in by_key.items():
            prefix,setup=key.rsplit('_',1)
            c['layout']=c['condition']
            c['backgroundPair']=by_key[prefix+('_shelf' if setup=='plain' else '_plain')]['id']
        for c in cases[first:]:
            c['source']='busy-background/'+model+'/'+path.name
            if model=='CokeCan':credit_daily(c,model)

retests=[]
for model,bank in background_runs:
    folder=AUDIT/'busy-background'/model
    bank_name='기존 야외 배경' if bank=='plain' else '상품 진열대 배경'
    retests.append((folder,bank,folder/'plan.json','개선 후 · 방장 '+bank_name,folder/(bank+'-results.json')))
for model in ('CokeCan','barrel'):
    folder=AUDIT/'clutter'/model
    retests.append((folder,'solo',folder/'gallery-plan.json','개선 후 · 인접 물건',folder/'solo-results.json'))
folder=daily/'CokeCan'/'fixture'
retests.append((folder,'manifest',folder.parent/'plan.json','개선 후 · 단독 및 재촬영',folder.parent/'results.json'))
holdout=AUDIT/'busy-background/HeldOutCan'
if (holdout/'before-results.json').exists():
    retests.append((holdout,'plain',holdout/'plan.json','새 촬영 조건','holdout'))
for folder,bank,plan,title,old_path in retests:
    if old_path=='holdout':
        files=[(holdout/'before-results.json','개선 전 · '+title,None),
               (holdout/'body-v6-results.json','개선 후 · '+title,holdout/'before-results.json')]
    else:
        files=[(folder/(bank+'-body-v6-results.json'),title,old_path)]
    for path,group,old in files:
        if not path.exists():continue
        first=len(cases)
        fixed(path,folder,group,read(path)['manifest_sha256'],plan,registration_light='day',manifest_name=bank+'.json')
        previous=[c for c in cases[:first] if old and c['source']==str(old.relative_to(AUDIT))]
        for i,c in enumerate(cases[first:]):
            c['source']=str(path.relative_to(AUDIT))
            if c['objectKey']=='CokeCan':credit_daily(c,'CokeCan')
            if c['role']=='user' and folder.parent.name=='busy-background':c['layout']=c['condition']
            if previous:
                assert len(previous)==len(cases[first:]) and previous[i]['role']==c['role']
                if c['role']=='user':assert [f['p'] for f in previous[i]['frames']]==[f['p'] for f in c['frames']]
                c['previousCase']=previous[i]['id']
                c['previousState']=previous[i]['state']

def add_paired_replay(path, detections, preliminary=False):
    replay = read(path)
    manifest_path = AUDIT / replay['manifest']
    assert digest(manifest_path) == replay['manifest_sha256']
    manifest = read(manifest_path)
    obj = 'CokeCan' if replay['model']=='HeldOutCan' else replay['model']
    target = next(t for t in manifest['targets'] if t['id'] == obj)
    folder = manifest_path.parent
    source = str(path.relative_to(AUDIT))
    def evidence(inputs, result, include_boxes=False):
        trace = result['trace']
        if trace:
            assert [entry['path'] for entry in trace] == [item['path'] for item in inputs]
        else:
            assert result['status'] in ('not_registered', 'unexecuted')
        frames = []
        for i, item in enumerate(inputs):
            entry = trace[i] if trace else {}
            key = photo(folder, item)
            assert entry.get('sha256', key) == key
            f = frame(key, entry)
            if include_boxes and key in detections:
                f['proposals'] = detections[key]['dets']
                f['selectedTrack'] = entry.get('chosen_track')
                f['tracks'] = [{'id':t['track'], 'box':t['box'], 'cls':t['cls']} for t in entry.get('tracks',[])]
            frames.append(f)
        return frames

    registration = replay['registration']
    host_frames = evidence(target['registration'], registration)
    if path.name.startswith('replay-side'):
        host = next(c for c in cases if c['group']=='후보 탐색 비교 · 공통 등록' and c['objectKey']==obj)
        assert [f['p'] for f in host_frames] == [f['p'] for f in host['frames']]
    else:
        host = add('예비 실행 · 공통 등록' if preliminary else '후보 탐색 비교 · 공통 등록',
                   obj, 'enroll', registration['status'], 'day', host_frames, note=registration.get('reason',''), source=source)
        if obj in daily_names: credit_daily(host, obj)
    specs = {q['id']:q for q in target['queries']}
    for qid, pair in replay['queries'].items():
        spec = specs[qid]
        side_layouts = {'side_day':'등록한 물체가 화면 한쪽에 있음','side_night':'등록한 물체가 화면 한쪽에 있음',
                        'absent_day':'등록한 물체 없음','clone_only_day':'등록한 물체 없이 외형이 같은 복제본만 있음'}
        layout = (side_layouts[qid] if qid in side_layouts else
                  '중앙에 다른 물체, 옆에 등록 모델의 복제본' if qid.endswith('_target_at_side')
                  else '중앙 물건 단독' if qid.endswith('_solo')
                  else '중앙 물건과 주변 물건 2개' if qid.endswith('_surround')
                  else pair.get('layout', spec.get('condition', qid)))
        label = pair.get('scene_label', 'clone_stress' if qid.endswith('_target_at_side') else pair['label'])
        light = pair.get('lighting') or spec.get('lighting') or (qid if qid in ('light_fog','dusk') else
                'night_lit' if 'night' in qid else 'day' if obj!='hydrant' or 'day' in qid else None)
        cohort = []
        for mode, title in [('baseline','기존 중앙 조준'), ('yolo','YOLOv5 후보 탐색')]:
            result = pair[mode]
            inputs = evidence(spec['frames'], result, include_boxes=mode=='yolo')
            reason = result.get('reason','')
            if result['status'] in ('not_registered','unexecuted'):
                reason = '인증 미실행. 아래 프레임은 예정된 시험 입력입니다. ' + reason
            if preliminary:
                title = '예비 실행 · ' + title
                reason = '전경 마스크 검증을 수정하기 전의 예비 실행입니다. 최종 비교 집계에서 제외했습니다. ' + reason
            c = add(title, obj, label, result['status'], layout, inputs, refs=host_frames[:1],
                    note=reason, source=source, parent=host['id'], lighting=light)
            c.update(layout=conditions.get(layout,layout), query=qid, method=mode)
            if 'fallback' in result:
                c['usedFallback'] = result['fallback']
            if obj in daily_names: credit_daily(c, obj)
            cohort.append(c)
        first, second = cohort
        first['methodPair'], second['methodPair'] = second['id'], first['id']

pilot = AUDIT / 'yolo-pilot'
labels['clone_stress'] = '옆에 같은 모델 복제본'
states['unexecuted'] = '미실행'
pilot_files = [pilot/f'replay-{model}.json' for model in ('CokeCan','iMacPro','barrel')]
if all(path.is_file() for path in pilot_files):
    detector_run = read(pilot/'detections-v2.json')
    detections = detector_run['frames']
    for path in pilot_files:
        add_paired_replay(path, detections)
    seen_sequences = set()
    states['detected_only'] = '후보 검출만 실행'
    for relpath, checksum in sorted(detector_run['manifests'].items()):
        manifest_path = AUDIT/relpath
        assert digest(manifest_path) == checksum
        for target in read(manifest_path)['targets']:
            obj = target['id']
            sequences = [{'id':'registration','label':'enroll','condition':'방장 등록 입력','frames':target['registration']}, *target['queries']]
            for seq in sequences:
                sequence = tuple(f['sha256'] for f in seq['frames'])
                identity = (obj, seq['label'], sequence)
                if identity in seen_sequences: continue
                seen_sequences.add(identity)
                fs = []
                for item in seq['frames']:
                    key = photo(manifest_path.parent,item)
                    f = frame(key)
                    f['proposals'] = detections[key]['dets']
                    fs.append(f)
                qid = seq['id']
                label = 'clone_stress' if qid.endswith('_target_at_side') else seq['label']
                layout = ('중앙에 다른 물체, 옆에 등록 모델의 복제본' if label == 'clone_stress'
                          else '주변 물건 2개' if qid.endswith('_surround')
                          else '중앙 물건 단독' if qid.endswith('_solo') else seq['condition'])
                c = add('YOLOv5 프레임 검출',obj,label,'detected_only',layout,fs,
                        note=f'{len(fs)}프레임 중 {sum(bool(f["proposals"]) for f in fs)}프레임에 후보가 있습니다. 박스는 YOLOv5가 제안한 위치입니다.',
                        source='yolo-pilot/detections-v2.json',lighting='night_lit' if 'night' in qid else 'day')
                c.update(layout=layout,query=qid)
                if obj in daily_names: credit_daily(c,obj)
    for path in sorted(pilot.glob('replay-side*.json')):
        add_paired_replay(path, read(pilot/'side-detections.json')['frames'])
    if (pilot/'replay-HeldOutCan.json').exists():
        add_paired_replay(pilot/'replay-HeldOutCan.json',detections)
    if (pilot/'replay-extra-hydrant.json').exists():
        add_paired_replay(pilot/'replay-extra-hydrant.json',read(pilot/'extra-detections.json')['frames'])
    for path in sorted((pilot/'preflight-stale-prior').glob('replay-*.json')):
        add_paired_replay(path,detections,preliminary=True)

for c in cases:
    for f in c['frames']+c['refs']:
        f['camera']=camera_angles.get(f['p'])

assert cases and len({c['id'] for c in cases}) == len(cases)
counts=Counter(c['group'] for c in cases)
focus=[next(c for c in cases if c['group']==group and c['obj']==obj and c['state']==state and c['label']==label)
       for group,obj,state,label in [('새 등록 후 인증','라디오','자동 승인','같은 물체'),('새 등록 후 인증','방호벽','거절','같은 물체'),
                                    ('다섯 물체 고정 경로','가로등','재촬영','같은 물체') if any(c['group']=='다섯 물체 고정 경로' and c['obj']=='가로등' and c['state']=='재촬영' and c['label']=='같은 물체' for c in cases) else ('다섯 물체 고정 경로','가로등',next(c['state'] for c in cases if c['group']=='다섯 물체 고정 경로' and c['obj']=='가로등' and c['label']=='같은 물체'),'같은 물체'),
                                    ('가로등 등머리','가로등','자동 승인','같은 물체')]]
fontdir=Path('/mnt/c/Windows/Fonts')
normal=ImageFont.truetype(str(fontdir/'malgun.ttf'),22)
small=ImageFont.truetype(str(fontdir/'malgun.ttf'),17)
sheet=Image.new('RGB',(1040,704),'#f5f6f3')
draw=ImageDraw.Draw(sheet)
for i,c in enumerate(focus):
    x,y=16+(i%2)*512,12+(i//2)*346
    draw.text((x,y),f"#{c['id']}  {c['obj']}   /   {c['state']}",font=normal,fill='#163c39')
    f=c['frames'][-1]
    with Image.open(PHOTOS/(f['p']+'.png')) as im:
        thumb=ImageOps.contain(im.convert('RGB'),(494,245))
        sheet.paste(thumb,(x+(494-thumb.width)//2,y+41+(245-thumb.height)//2))
    draw.text((x,y+294),c['group']+'  |  '+c['condition']+'  |  마지막 입력',font=small,fill='#313f3c')
sheet.save(OUT/'대표_사례.jpg', quality=91)
payload=json.dumps(cases,ensure_ascii=False,separators=(',',':')).replace('<','\\u003c')
template=(HERE/'gallery_template.html').read_text(encoding='utf-8')
page=(template.replace('@@CASES@@',payload).replace('@@COUNT@@',str(len(cases)))
      .replace('@@ORIGINALS@@',str(len(photos)))
      .replace('@@BROWSER@@',(HERE/'gallery_browser.js').read_text(encoding='utf-8')))
def publish(name, content):
    temp = OUT / (name + '.next')
    temp.write_text(content,encoding='utf-8')
    temp.replace(OUT / name)

publish('index-data.json',json.dumps({'groups':counts,'cases':cases,'source_paths_by_sha256':photos},ensure_ascii=False,indent=1))
publish('index.html',page)
print(dict(groups=counts, frames=sum(len(c['frames']) for c in cases), originals=len(photos), preview_ids=[c['id'] for c in focus]),flush=True)
