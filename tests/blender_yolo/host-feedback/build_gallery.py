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
    assert frames or state=='not_run'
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

def add_paired_replay(path, detections, preliminary=False, holdout=False):
    replay = read(path)
    followup = holdout in ('recapture','recapture-v3','recapture-v4','recapture-v5')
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
            assert result['status'] in ('not_registered', 'unexecuted','not_run')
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
                if holdout:
                    for tr,t in zip(f['tracks'],entry.get('tracks',[]),strict=True):
                        tr.update({k:t[k] for k in ('observed_box','consistent','ready','count','appearance') if k in t})
                    if 'duplicate_proposals' in entry:
                        f['duplicates'] = entry['duplicate_proposals']
            frames.append(f)
        return frames

    registration = replay['registration']
    host_frames = evidence(target['registration'], registration)
    if path.name.startswith('replay-side') or holdout:
        host = next(c for c in cases if c['group']=='후보 탐색 비교 · 공통 등록' and c['objectKey']==obj
                    and [f['p'] for f in c['frames']] == [f['p'] for f in host_frames])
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
        if holdout:
            layout = {'registered_a':'등록한 캔','same_brand_marked_b':'같은 제품의 표식이 있는 다른 캔',
                      'exact_clone_c':'외형이 동일한 복제 캔'}.get(qid,layout)
            if followup:
                layout = '안내에 따라 같은 장면에서 위치를 바꿔 재촬영' if spec['frames'] else '추가 촬영 안내 미발생'
        label = pair.get('scene_label', 'clone_stress' if qid.endswith('_target_at_side') else pair['label'])
        light = pair.get('lighting') or spec.get('lighting') or (qid if qid in ('light_fog','dusk') else
                'night_lit' if 'night' in qid else 'day' if obj!='hydrant' or 'day' in qid else None)
        cohort = []
        siblings = [c for c in cases if holdout and
                    Path(c['source']).parent==path.parent.relative_to(AUDIT) and c.get('query')==qid]
        older = next((c for c in siblings if c.get('method')=='baseline'),None)
        for mode, title in [('baseline','기존 중앙 조준'), ('yolo','YOLOv5 후보 탐색')]:
            if older and mode=='baseline':
                assert older['state']==states[pair[mode]['status']]
                assert [f['p'] for f in older['frames']]==[f['sha256'] for f in pair[mode]['trace']]
                continue
            result = pair[mode]
            inputs = evidence(spec['frames'], result, include_boxes=mode=='yolo')
            reason = result.get('reason','')
            if result['status'] in ('not_registered','unexecuted'):
                reason = '인증 미실행. 아래 프레임은 예정된 시험 입력입니다. ' + reason
            if preliminary:
                title = '예비 실행 · ' + title
                reason = '전경 마스크 검증을 수정하기 전의 예비 실행입니다. 최종 비교 집계에서 제외했습니다. ' + reason
            if holdout:
                if followup:
                    arm = {'recapture':'YOLOv5 개선','recapture-v3':'표식 비교 보완','recapture-v4':'조명 조건 보완','recapture-v5':'공통 색상 밝기 비교'}[holdout]
                    title = '안내 후 재촬영 · ' + ('중앙 조준' if mode=='baseline' else arm)
                else:
                    cohort_name = '표식과 각도를 바꾼 캔' if folder.name=='marked-holdout' else '새 캔 비교'
                    arm = {'marked':'YOLOv5 개선 1차','marked-v2':'YOLOv5 개선 2차',
                           'appearance':'표식 비교 보완','applicable':'조명 조건 보완','shared':'공통 색상 밝기 비교'}[holdout]
                    title = cohort_name+' · '+('중앙 조준' if mode=='baseline' else arm)
                if label in ('different_instance','clone_stress') and result['status']=='approved':
                    reason = '오승인. 등록한 캔과 다른 개체를 자동 승인했습니다. ' + reason
            c = add(title, obj, label, result['status'], layout, inputs, refs=host_frames[:1],
                    note=reason, source=source, parent=host['id'], lighting=light)
            c.update(layout=conditions.get(layout,layout), query=qid, method=mode)
            if 'fallback' in result:
                c['usedFallback'] = result['fallback']
            if holdout:
                c.update(route=result.get('route'),bankHash=registration.get('artifact_sha256'))
                if label=='clone_stress':
                    c['label']='외형이 같은 다른 개체'
                if followup:
                    first=next(row for row in cases if row['source']=='yolo-pilot/improved-v1/replay-side-CokeCan.json' and row['query']==pair['source_query'])
                    c.update(firstCapture=first['id'],trigger=pair['trigger'])
                    if pair['trigger']:
                        t=pair['trigger']
                        assert first['frames'][t['index']]['p']==t['sha256']
                    if not inputs:
                        c['cover']=first['frames'][0]['p']
                if older:
                    ref=next(v for v in reversed(siblings) if v.get('method')=='yolo')
                    c.update(previousCase=ref['id'],previousState=ref['state'],baselineCase=older['id'])
            if obj in daily_names: credit_daily(c, obj)
            cohort.append(c)
        if len(cohort)==2:
            first, second = cohort
            first['methodPair'], second['methodPair'] = second['id'], first['id']

pilot = AUDIT / 'yolo-pilot'
labels['clone_stress'] = '옆에 같은 모델 복제본'
states['unexecuted'] = '미실행'
states['not_run'] = '후속 촬영 미실행'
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

def append_candidate_trial(path, previous_path, result_key, title, intermediate=None):
    run, previous = read(path), read(previous_path)
    manifest_path = AUDIT / run['manifest']
    assert run['manifest'] == previous['manifest'] and digest(manifest_path) == run['manifest_sha256']
    assert run['detections_sha256'] == previous['detections_sha256']
    assert digest(previous_path) == (run.get('predecessor_sha256') or run['query_source'])
    bank = previous['registration']
    if 'registration' in run:
        assert bank == run['registration']
    else:
        assert bank['artifact_sha256'] == run['bank_sha256']
    previous_source = previous_path.relative_to(AUDIT).as_posix()
    previous_cases = {c['query']:c for c in cases if c['source']==previous_source and c.get('method')=='yolo'}
    target = read(manifest_path)['targets'][0]
    queries = {q['id']:q['frames'] for q in target['queries']}
    assert set(queries) == set(run['queries']) == set(previous_cases)
    for qid, pair in run['queries'].items():
        result = pair[result_key]
        before = previous_cases[qid]
        host = cases[before['hostId']-1]
        assert [f['p'] for f in host['frames']] == [f['sha256'] for f in target['registration']]
        inputs = queries[qid]
        traces = result['trace']
        if traces:
            assert [t['path'] for t in traces] == [f['path'] for f in inputs]
        else:
            assert result['status'] in ('unexecuted','not_registered')
        frames = []
        for i,(item,old) in enumerate(zip(inputs,before['frames'],strict=True)):
            key = photo(manifest_path.parent,item)
            assert key == old['p']
            t = traces[i] if traces else {}
            assert t.get('sha256',key) == key
            f = frame(key,t)
            f['proposals'] = old['proposals']
            f['selectedTrack'] = t.get('chosen_track')
            if 'duplicate_proposals' in t:
                f['duplicates'] = t['duplicate_proposals']
            f['tracks'] = [{'id':tr['track'], **{k:tr[k] for k in ('cls','box','observed_box','consistent','ready','count','appearance') if k in tr}} for tr in t.get('tracks',[])]
            frames.append(f)
        reason = result['reason']
        if not traces:
            reason = '인증 미실행. 아래 프레임은 예정된 시험 입력입니다. ' + reason
        new = {k:v for k,v in before.items() if k not in ('methodPair','usedFallback')}
        new.update(id=len(cases)+1, group=title, source=path.relative_to(AUDIT).as_posix(),
                   method=result_key, frames=frames, state=states[result['status']], note=reason,
                   previousCase=before['id'], previousState=before['state'], baselineCase=before['methodPair'],
                   bankHash=bank.get('artifact_sha256'), route=result.get('route'), usedFallback=result.get('fallback',False))
        if intermediate:
            mid = next(c for c in cases if c['source']==intermediate.relative_to(AUDIT).as_posix() and c['query']==qid)
            new['intermediateCase'] = mid['id']
        cases.append(new)

series = ('CokeCan','iMacPro','barrel','side-CokeCan','side-iMacPro','HeldOutCan','extra-hydrant')
improved = pilot / 'improved-v1'
if all((improved/f'replay-{s}.json').is_file() for s in series):
    for s in series:
        name = f'replay-{s}.json'
        append_candidate_trial(improved/name, pilot/name, 'yolo', 'YOLOv5 후보 탐색 개선 1차')
    for s in ('CokeCan','side-CokeCan'):
        probe = pilot / 'v2-probe' / f'center-{s}.json'
        if probe.is_file():
            append_candidate_trial(probe,pilot/f'replay-{s}.json','after','후보 중심 이동 비교 실험')
    blind = pilot / 'v2-probe' / 'marked'
    if (blind/'replay.json').is_file():
        add_paired_replay(blind/'replay.json', read(blind/'detections.json')['frames'], holdout='marked')
    final_trial = pilot / 'improved-v2'
    if all((final_trial/f'replay-{s}.json').is_file() for s in series):
        for s in series:
            name = f'replay-{s}.json'
            append_candidate_trial(final_trial/name,pilot/name,'yolo','YOLOv5 후보 탐색 개선 2차',improved/name)
    if (blind/'replay-distinct.json').is_file():
        add_paired_replay(blind/'replay-distinct.json',read(blind/'detections.json')['frames'],holdout='marked-v2')
    recapture=pilot/'recapture'
    if (recapture/'replay.json').is_file():
        add_paired_replay(recapture/'replay.json',read(recapture/'detections.json')['frames'],holdout='recapture')
    for stage in (blind, pilot/'v2-probe'/'marked-holdout'):
        evaluated = [('replay-appearance.json','appearance')] if stage==blind else [
            ('replay.json','marked'),('replay-distinct.json','marked-v2'),('replay-appearance.json','appearance')]
        for filename, arm in evaluated:
            if (stage/filename).is_file():
                add_paired_replay(stage/filename,read(stage/'detections.json')['frames'],holdout=arm)
    appearance = pilot / 'improved-v3'
    if all((appearance/f'replay-{s}.json').is_file() for s in series):
        for s in series:
            name = f'replay-{s}.json'
            assert read(appearance/name)['parent_v2_sha256']==digest(final_trial/name)
            append_candidate_trial(appearance/name,pilot/name,'yolo','외관 차이 검사',final_trial/name)
    if (recapture/'replay-appearance.json').is_file():
        add_paired_replay(recapture/'replay-appearance.json',read(recapture/'detections.json')['frames'],holdout='recapture-v3')
    applicable = pilot / 'improved-v4'
    if all((applicable/f'replay-{s}.json').is_file() for s in series):
        for s in series:
            name = f'replay-{s}.json'
            assert read(applicable/name)['parent_v3_sha256']==digest(appearance/name)
            append_candidate_trial(applicable/name,pilot/name,'yolo','조명 조건을 반영한 외관 검사',appearance/name)
        for stage in (blind, pilot/'v2-probe'/'marked-holdout', recapture):
            if (stage/'replay-applicable.json').is_file():
                arm = 'recapture-v4' if stage==recapture else 'applicable'
                add_paired_replay(stage/'replay-applicable.json',read(stage/'detections.json')['frames'],holdout=arm)
    shared = pilot / 'improved-v5'
    if all((shared/f'replay-{s}.json').is_file() for s in series):
        for s in series:
            name = f'replay-{s}.json'
            assert read(shared/name)['parent_v4_sha256']==digest(applicable/name)
            append_candidate_trial(shared/name,pilot/name,'yolo','공통 색상의 밝기를 비교하는 외관 검사',applicable/name)
        for stage in (blind, pilot/'v2-probe'/'marked-holdout', recapture):
            if (stage/'replay-shared.json').is_file():
                arm = 'recapture-v5' if stage==recapture else 'shared'
                add_paired_replay(stage/'replay-shared.json',read(stage/'detections.json')['frames'],holdout=arm)

def observation_archiver(folder):
    output_masks=OUT/'masks'
    output_masks.mkdir(exist_ok=True)
    verified_masks={}
    def track_evidence(t,rgb):
        data={k:t[k] for k in ('cls','box','observed_box','count','appearance','ready','consistent') if k in t}
        key=t.get('observed_mask_sha256')
        if key:
            src=folder/t['observed_mask_path']
            dest=output_masks/(key+'.png')
            if key not in verified_masks:
                assert digest(src)==key
                if not dest.exists():shutil.copyfile(src,dest)
                assert digest(dest)==key
                with Image.open(dest) as im:
                    verified_masks[key]=im.size
                    assert im.format=='PNG'
            with Image.open(PHOTOS/(rgb+'.png')) as original:
                assert original.size==verified_masks[key]==tuple(t['observed_mask_size'])
            data['mask']=key
        return data
    return track_evidence

def add_multi_adoption(folder):
    replay, manifest, detection, score = [read(folder/name) for name in ('replay.json','manifest.json','detections.json','score.json')]
    prefix_file=folder/'first-finish.json'
    pixel_file=folder/'pixel-audit.json'
    prefixes=read(prefix_file) if prefix_file.exists() else None
    pixels=read(pixel_file) if pixel_file.exists() else None
    assert digest(folder/'manifest.json')==replay['manifest_sha256'] and digest(folder/'detections.json')==replay['detections_sha256']
    target=manifest['targets'][0]
    assert score['manifest_sha256']==replay['manifest_sha256'] and score['replay_sha256']==digest(folder/'replay.json')
    reg=replay['registration']
    host=next(c for c in cases if c['group']=='후보 탐색 비교 · 공통 등록' and c['objectKey']==target['id']
              and [f['p'] for f in c['frames']]==[f['sha256'] for f in target['registration']])
    assert reg['artifact_sha256']==replay['bank_sha256']
    assert [f['sha256'] for f in reg['trace']]==[f['p'] for f in host['frames']]
    track_evidence=observation_archiver(folder)
    modes={'baseline':'기존 중앙 조준','central_guard':'외관 검사 포함 중앙 조준','yolo':'YOLOv5 후보 탐색'}
    layouts={'can_with_two_bottles':'등록 캔과 병 두 개','can_with_three_bottles':'등록 캔과 병 세 개',
             'mixed_categories':'병과 모니터가 함께 있는 장면','partial_occlusion':'물체가 일부 가려진 장면',
             'five_instances':'다섯 물체가 모인 장면','only_two_bottles':'등록 캔 없이 병 두 개',
             'only_three_bottles':'등록 캔 없이 병 세 개','absent_mixed':'등록 캔 없이 여러 종류의 물체',
             'clone_only':'등록 캔 없이 외형이 같은 복제 캔'}
    for scene in target['queries']:
        qid=scene['id']
        runs=replay['queries'][qid]
        qscore=score['queries'][qid]
        files=scene['frames']
        assert [f['sha256'] for f in files]==[f['sha256'] for f in qscore['frames']]
        peers=[]
        for mode,title in modes.items():
            r=runs[mode]
            trace=r['trace']
            if trace:
                assert [f['sha256'] for f in trace]==[f['sha256'] for f in files]
            else:assert r['status'] in ('not_registered','unexecuted','not_run')
            frames=[]
            for i,(item,truth) in enumerate(zip(files,qscore['frames'],strict=True)):
                key=photo(folder,item)
                t=trace[i] if trace else {}
                f=frame(key,t)
                f['timestamp']=item['timestamp']
                f['sceneEvaluation']=truth
                if mode=='yolo':
                    f.update(proposals=detection['frames'][key]['dets'], selectedTrack=t.get('chosen_track'),
                             tracks=[{'id':tr['track'],**track_evidence(tr,key)} for tr in t.get('tracks',[])],
                             duplicates=t.get('duplicate_proposals',[]))
                observation=track_evidence(t,key)
                if observation.get('mask') or observation.get('observed_box'):
                    f['observation']=observation
                frames.append(f)
            decision=qscore['decisions'][mode]
            assert decision['status']==r['status']
            reason=r['reason']
            if decision.get('physical_false_accept'):
                reason='물리적 개체 오승인. '+reason
            if not trace:
                reason='인증 미실행. '+reason
            category=scene.get('scene_kind',qid)
            kind=layouts.get(category,category)
            slot=next((name for token,name in (('_left_','왼쪽'),('_right_','오른쪽'),('_center_','가운데')) if token in qid),None)
            condition=kind+(' / '+('복제 캔' if category=='clone_only' else '등록 캔')+' '+slot if slot else '')
            c=add('다중 물체 · '+title,target['id'],scene['label'],r['status'],condition,frames,refs=host['frames'][:1],
                  note=reason,source=(folder/'replay.json').relative_to(AUDIT).as_posix(),parent=host['id'],lighting=scene['lighting'])
            c.update(query=qid,method=mode,layout=kind,bankHash=replay['bank_sha256'],route=r.get('route'),usedFallback=r.get('fallback',False),timing=r.get('timing'),
                     scoredDecision=decision,scoreSource=(folder/'score.json').relative_to(AUDIT).as_posix())
            if prefixes and pixels:
                assert prefixes['replay_sha256']==pixels['replay_sha256']==score['replay_sha256']
                early=prefixes['queries'][qid][mode]
                assert early['full_status']==r['status']
                c['earlyFinish']={'tested':early['tested']}
                if early['tested']:
                    j=early['frame_index']
                    actual=early['first_finish']
                    p=pixels['queries'][qid][mode]['first_ready']
                    assert early['rgb_sha256']==frames[j]['p']==p['frame_sha256']
                    assert [f['sha256'] for f in actual['trace']]==[f['p'] for f in frames[:j+1]]
                    m=track_evidence(actual,frames[j]['p']).get('mask')
                    if actual['status']=='approved':
                        assert m==actual['approved_mask_sha256']==Path(p['foreground_mask']).stem
                    c['earlyFinish'].update(frame=j,timestamp=early['timestamp'],status=states[actual['status']],
                                            reason=actual['reason'],instance=p['actual_id'],pixelStatus=p['status'],mask=m)
            if not frames:c['cover']=host['frames'][0]['p']
            if category=='clone_only':c['label']='외형이 같은 다른 개체'
            if target['id'] in daily_names:credit_daily(c,target['id'])
            peers.append(c)
        for c in peers:c['armPeers']=[p['id'] for p in peers if p['id']!=c['id']]

multi=pilot/'multi-adoption'
if all((multi/name).is_file() for name in ('replay.json','manifest.json','detections.json','score.json')):
    add_multi_adoption(multi)
    host_path=multi/'bottle-hosts.json'
    if host_path.is_file():
        for record in read(host_path)['targets']:
            manifest=AUDIT/record['manifest']
            assert digest(manifest)==record['manifest_sha256']
            reg=record['registration']
            entries=read(manifest)['targets'][0]['registration']
            fs=[]
            for entry,step in zip(entries,reg['trace'],strict=True):
                key=photo(manifest.parent,entry)
                assert key==step['sha256']
                fs.append(frame(key,step))
            obj=record['model']
            old=next(c for c in cases if c['objectKey']==obj and c['role']=='host'
                     and [f['p'] for f in c['frames']]==[f['p'] for f in fs])
            c=add('다중 물체 · 병 등록 재시험',obj,'enroll',reg['status'],'day',fs,note=reg['reason'],source=host_path.relative_to(AUDIT).as_posix())
            c.update(previousCase=old['id'],previousState=old['state'],hostRecheck=True)
            if obj=='CokeBottle':
                c['note']='병 여러 개와 받침대가 포함된 원본 합본 입력입니다. 단일 병 등록 지표에서 제외했습니다. '+c['note']
            if obj in daily_names:credit_daily(c,obj)
    preflight=multi/'preflight-composite'/'input-check.json'
    if preflight.is_file():
        rejected=read(preflight)
        states['input_rejected']='입력 검수에서 중단'
        c=add('다중 물체 · 입력 검수','CokeCan','렌더 입력 검수','input_rejected','초도 장면',
              [frame(photo(preflight.parent,rejected['frame']))],note=rejected['note'],source=preflight.relative_to(AUDIT).as_posix(),lighting='day')
        c.update(query=rejected['query'],preflightInput=True)
        credit_daily(c,'CokeCan')
    supplement=multi/'bottle-supplement.json'
    if supplement.is_file():
        trial=read(supplement)
        manifest=AUDIT/trial['manifest']
        assert digest(manifest)==trial['manifest_sha256']
        spec=read(manifest)['targets'][0]
        reg=trial['registration']
        inputs=spec['registration']
        fs=[]
        for x,t in zip(inputs,reg['trace'],strict=True):
            k=photo(manifest.parent,x)
            assert k==t['sha256']
            fs.append(frame(k,t))
        provenance=supplement.relative_to(AUDIT).as_posix()
        clean=trial['model']
        subjects[clean]='분리한 흰 병'
        h=add('다중 물체 · 분리한 병 등록',clean,'enroll',reg['status'],'day',fs,note=reg['reason'],source=provenance)
        h.update(cleanBottleHost=True,plannedQueries=trial['planned_query_ids'])
        credit_daily(h,'CokeBottle')
        if not trial['queries']:
            assert reg['status']!='registered'
            scenes=read(multi/'manifest.json')['targets'][0]['queries']
            for qid in trial['planned_query_ids']:
                scene=next(s for s in scenes if s['id']==qid)
                present=any(s['id']=='glass' for s in scene['frames'][0]['instances'])
                c=add('다중 물체 · 분리한 병 인증',clean,'same_instance' if present else 'target_absent',
                      'not_registered','분리한 흰 병 인증 계획 · '+qid,[frame(photo(multi,f)) for f in scene['frames']],
                      refs=h['frames'][:1],note='분리한 병의 방장 등록이 완료되지 않아 인증을 실행하지 않았습니다. 아래 사진은 미리 정한 시험 입력입니다.',
                      source=provenance,parent=h['id'],lighting=scene['lighting'])
                c.update(query=qid,layout='분리한 흰 병',plannedOnly=True)
                credit_daily(c,'CokeBottle')

def add_search_utility(folder):
    names=('manifest','detections','replay','framing','judgments','pose-qa')
    manifest,det,replay,framing,judgments,pose=[read(folder/(name+'.json')) for name in names]
    assert digest(folder/'manifest.json')==replay['manifest_sha256']==framing['manifest_sha256']==judgments['manifest_sha256']==pose['manifest_sha256']
    assert digest(folder/'detections.json')==replay['detections_sha256']
    assert digest(folder/'replay.json')==judgments['replay_sha256']
    original={c['query']:c for c in cases if c.get('armPeers') and c['method']=='yolo'}
    assert set(original)==set(manifest['selection'])
    target=manifest['targets'][0]
    track_evidence=observation_archiver(folder)
    modes={'baseline':'기존 중앙 조준','central_guard':'외관 검사 포함 중앙 조준','yolo':'YOLOv5 후보 탐색'}
    actions={'candidate':'선택 후보로 접근','center':'화면 중앙으로 접근'}
    grouped={}
    for q in target['queries']:
        qid=q['id']
        source=q['source_query']
        origin=original[source]
        host=cases[origin['hostId']-1]
        trigger=q['trigger']
        assert trigger==manifest['selection'][source]['trigger']
        assert origin['frames'][trigger['index']]['p']==trigger['sha256']
        measurement=framing['queries'][qid]
        saved=next(r for r in manifest['restoration'] if r['source_query']==source)['restored_frame_path']
        restored=photo(folder,{'path':saved,'sha256':digest(folder/saved)})
        setup=pose['sources'][source]
        sample=replay['queries'][qid]
        for mode,title in modes.items():
            run=sample[mode]
            fs=[]
            for item,t,geometry in zip(q['frames'],run['trace'],measurement['frames'],strict=True):
                key=photo(folder,item)
                assert key==t['sha256']
                f=frame(key,t)
                f.update(timestamp=t['timestamp'],framing=geometry)
                if mode=='yolo':
                    f.update(proposals=det['frames'][key]['dets'],selectedTrack=t.get('chosen_track'),
                             tracks=[{'id':tr['track'],**track_evidence(tr,key)} for tr in t['tracks']],
                             duplicates=t.get('duplicate_proposals',[]))
                observation=track_evidence(t,key)
                if observation.get('mask') or observation.get('observed_box'):f['observation']=observation
                fs.append(f)
            results=judgments['queries'][qid][mode]
            final=results['final']
            assert final['verification_status']==run['status'] and final['rgb_sha256']==fs[-1]['p']
            early=sample['first_finish'][mode]
            early_view={'tested':early['tested']}
            if early['tested']:
                j=early['frame_index']
                r=early['first_finish']
                actual=results['first']
                assert early['rgb_sha256']==fs[j]['p']==actual['rgb_sha256']
                assert [f['sha256'] for f in r['trace']]==[f['p'] for f in fs[:j+1]]
                mask=track_evidence(r,fs[j]['p']).get('mask')
                if r['status']=='approved':assert mask==Path(actual['foreground_mask']).stem==r['approved_mask_sha256']
                early_view.update(frame=j,timestamp=early['timestamp'],status=states[r['status']],
                                  instance=actual['actual_id'],pixelStatus=actual['status'],mask=mask)
            reason=('물리적 개체 오승인. ' if final['status']=='wrong_object' else '')+run['reason']
            action=q['action']
            c=add('재조준 비교 · '+title,target['id'],q['label'],run['status'],actions[action],fs,
                  refs=host['frames'][:1],parent=host['id'],note=reason,lighting=q['lighting'],
                  source=(folder/'replay.json').relative_to(AUDIT).as_posix())
            c.update(query=qid,method=mode,action=action,layout=origin['layout'],sourceCase=origin['id'],searchTrigger=trigger,
                     searchSource=source,searchMeasurement={k:v for k,v in measurement.items() if k!='frames'},
                     restoredFrame=restored,travelMeters=setup['arms'][action]['sum_m'],layoutAgreement=setup['index_identical_fraction'],
                     searchFinal={'status':final['status'],'instance':final['actual_id']},earlyFinish=early_view,
                     usedFallback=run.get('fallback',False),bankHash=replay['bank_sha256'],route=run.get('route'))
            observed=results.get('last_observed_foreground')
            if observed:
                assert observed['frame_sha256']==fs[-1]['p'] and Path(observed['foreground_mask']).stem==fs[-1]['observation']['mask']
                c['searchObserved']={'instance':observed['actual_id'],'targetIou':observed['objects'][observed['target_id']]['iou']}
            credit_daily(c,target['id'])
            grouped.setdefault(source,[]).append(c)
    for source,group in grouped.items():
        for c in group:
            c['otherApproach']=next(x['id'] for x in group if x['method']==c['method'] and x['action']!=c['action'])
            c['sameApproach']=[x['id'] for x in group if x['action']==c['action'] and x['method']!=c['method']]
    for source,entry in manifest['selection'].items():
        if entry['status']=='triggered':
            assert source in grouped
            continue
        assert entry['status']=='not_run' and source not in grouped
        origin=original[source]
        c=add('재조준 비교 · 후속 촬영 미실행',target['id'],origin['label'],'not_run',origin['condition'],[],
              refs=origin['refs'],parent=origin['hostId'],note='최초 촬영에서 특정 후보를 화면 가운데에 두라는 안내가 나오지 않아 두 후속 촬영을 실행하지 않았습니다.',
              source=(folder/'manifest.json').relative_to(AUDIT).as_posix())
        c.update(sourceCase=origin['id'],searchSource=source,searchSkipped=True,cover=origin['frames'][0]['p'],lighting=origin['lighting'],layout=origin['layout'])
        credit_daily(c,target['id'])

search=multi/'search-utility'
if all((search/(name+'.json')).is_file() for name in ('manifest','detections','replay','framing','judgments')):
    add_search_utility(search)

states.update(appearance_hint='등록품 추천',no_hint='추천 없음',wrong_hint='다른 물체 추천')
for run_file, group in [('live-candidates-result.json','제품 후보 추천 · 최초 이식'),
                        ('live-candidates-v2.json','제품 후보 추천 · 웹 및 앱')]:
    if not (multi/run_file).is_file():
        continue
    result = read(multi/run_file)
    assert result['manifest'] == digest(multi/'manifest.json')
    origins = {c['query']:c for c in cases if c.get('armPeers') and c['method']=='yolo'}
    for q in read(multi/'manifest.json')['targets'][0]['queries']:
        origin = origins[q['id']]
        frames, suggested = [], []
        for item, trace in zip(q['frames'],result['queries'][q['id']],strict=True):
            assert item['sha256']==trace['sha256']
            pick = trace['recommended']
            guide = ('후보 '+str(pick)+'번의 외관이 등록 모습과 닮았습니다.' if pick is not None
                     else '번호가 표시된 후보를 직접 선택할 수 있습니다.')
            f = frame(photo(multi,item),dict(reason=guide))
            f.update(timestamp=trace['timestamp'], proposals=[
                dict(box=b['box'],cls=b['label'],conf=b['confidence'],recommended=b['id']==pick)
                for b in trace['boxes']])
            if pick is not None:
                suggested.append(trace['matched_instance'])
            frames.append(f)
        state = ('wrong_hint' if any(i!='target' for i in suggested) else
                 'appearance_hint' if suggested else 'no_hint')
        c = add(group,origin['objectKey'],q['label'],state,q['condition'],frames,
                source=(multi/run_file).relative_to(AUDIT).as_posix(), lighting=q['lighting'],
                refs=origin['refs'],parent=origin['hostId'],
                note='등록 캔 기준으로 제품용 엣지에서 후보 위치와 추천을 검사했습니다. 이 시험은 사용자 선택 전까지 진행했습니다.')
        c.update(query=q['id'],sourceCase=origin['id'],layout=origin['layout'])
        credit_daily(c,origin['objectKey'])

client_run = multi/'product-clients'
if (client_run/'manifest.json').exists():
    states['client_observation'] = '실행 화면'
    for scenario in read(client_run/'manifest.json')['cases']:
        frames = [frame(photo(client_run,item),{'reason':item['description']}) for item in scenario['frames']]
        obj = scenario.get('object', 'CokeCan')
        c = add(scenario.get('group', '웹과 앱 실시간 촬영 화면'),obj,scenario['name'],
                scenario.get('state', 'client_observation'),scenario.get('environment', '로컬 Django 및 엣지'),
                frames,note=scenario['note'],
                source=(client_run/'manifest.json').relative_to(AUDIT).as_posix())
        c['role']=scenario['role']
        if obj == 'CokeCan':
            credit_daily(c,obj)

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
