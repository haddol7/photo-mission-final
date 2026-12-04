"""Render the same camera/light with neighbouring 3D products and evaluate both enrollment settings."""
import copy, hashlib,json,os,shutil,subprocess,sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

w=Path(__file__).resolve().parent
audit=w.parent
root=w.parents[2]
def read(p): return json.loads(p.read_text())
def write(p,data):p.write_text(json.dumps(data,ensure_ascii=False,indent=1))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
runtime=Path.home()/'.local/share/photo-mission-runtime'
env={**os.environ,'LD_LIBRARY_PATH':str(runtime/'sysroot/usr/lib/x86_64-linux-gnu'),
     'PHOTO_MISSION_SEGMENT_MODEL':str(audit/'mobile-sam/mobile_sam.pt'),'PHOTO_MISSION_SEGMENT_CACHE':str(audit/'foreground-cache'),
     'PHOTO_MISSION_LEARNED_CACHE':str(w/'feature-cache'),'OMP_NUM_THREADS':'2','OPENBLAS_NUM_THREADS':'1'}
def call(args,log):
    with log.open('w') as f: subprocess.run(args,cwd=root,env=env,stdout=f,stderr=subprocess.STDOUT,check=True)
def process(model,render_only=False):
    d=w/model;d.mkdir(exist_ok=True)
    household=model!='barrel'
    source=audit/'everyday-objects'/model/'fixture' if household else audit/'v5-lamp-protocol/fixture-lamp-append28-midday'
    planpath=source.parent/'plan.json' if household else audit/'fixed_scene_plan.json'
    original=read(source/'manifest.json')
    assert original['render_complete'] and original['scene']['configuration']['plan_sha256']==sha(planpath)
    plan=read(planpath)
    target=next(t for t in original['targets'] if t['id']==model)
    spec=next(t for t in plan['targets'] if t['id']==model)
    day,night,wrong=('day_front','night_front','different') if household else ('near_day','night_lit','different_instance')
    tasks=[('registration','register','same_instance',target['registration'])]
    queries={q['id']:q for q in target['queries']}
    for key in (day,night,wrong):
        q=queries[key]
        tasks.append((key,'surround',q['label'],q['frames']))
    tasks.append((wrong,'target_at_side','different_instance',queries[wrong]['frames']))
    joint=[]
    for key,layout,label,frames in tasks:
        if key=='registration': planned=spec['registration']
        else: planned=next(q['frames'] for q in spec['queries'] if q['id']==key)
        assert len(frames)==len(planned)
        joint.append(dict(key=key,layout=layout,label=label,frames=[dict(original=f,light=p.get('lighting','day')) for f,p in zip(frames,planned)]))
    cfg=dict(model=model,target=spec,source=str(source),donor=original['scene']['donor_blend'],background=original['scene']['background_blend'],
             spot=plan['fixture_spot'],lighting=plan['lighting'],configuration=original['scene']['configuration'],tasks=joint)
    write(d/'config.json',cfg)
    if not (d/'scene-records.json').exists():
        call([str(runtime/'blender-4.5.9-linux-x64/blender'),'--background','--factory-startup','--disable-autoexec','--python-exit-code','2',
              '--python',str(w/'render_clutter.py'),'--',str(d)],d/'render.log')
    if render_only:return
    renders=read(d/'scene-records.json');qout=[];qplans=[]
    def copied(frames):
        result=[]
        for orig in frames:
            f=orig.copy(); src=source/f['path'];dest=d/'single'/f['path'];dest.parent.mkdir(parents=True,exist_ok=True)
            if not dest.exists():os.link(src,dest)
            assert sha(dest)==f['sha256']
            f['path']=str(dest.relative_to(d));result.append(f)
        return result
    for key,layout,label,frames in tasks[1:]:
        candidates=[('solo',copied(frames))] if layout=='surround' else []
        candidates.append((layout,renders[key+'_'+layout]))
        for setting,fs in candidates:
            assert all(abs(a-b)<1e-5 for f,g in zip(fs,frames,strict=True) for row1,row2 in zip(f['camera_matrix_world'],g['camera_matrix_world']) for a,b in zip(row1,row2))
            light=next(q for q in joint if q['key']==key)['frames'][0]['light']
            qid=key+'_'+setting
            qout.append(dict(id=qid,label=label,condition=qid,frames=fs))
            qplans.append(dict(id=qid,frames=[dict(lighting=light) for _ in fs]))
    write(d/'gallery-plan.json',dict(targets=[dict(id=model,queries=qplans)]))
    for bank,reg in [('solo',copied(target['registration'])),('clutter',renders['registration_register'])]:
        scene=copy.deepcopy(original['scene']);scene.update(clutter_configuration_sha256=sha(d/'config.json'),
                source_manifest_sha256=sha(source/'manifest.json'), gallery_plan_sha256=sha(d/'gallery-plan.json'),registration_layout=bank,
                clutter_renderer_sha256=sha(w/'render_clutter.py'))
        manifest=dict(schema_version=1,render_complete=True,scene=scene,registration_roi=original['registration_roi'],
                      targets=[dict(id=model,registration=reg,queries=qout)])
        write(d/(bank+'.json'),manifest)
        if not (d/(bank+'-results.json')).exists():
            call([sys.executable,'final_project/tests/benchmark_rendered_scene.py',str(d/(bank+'.json')),'--output',str(d/(bank+'-results.json'))],d/(bank+'-test.log'))
        print(model,bank,'tested',flush=True)
if __name__=='__main__':
    for model in (k for k in sys.argv[1:] if k!='--render-only'):
        process(model,render_only='--render-only' in sys.argv)
