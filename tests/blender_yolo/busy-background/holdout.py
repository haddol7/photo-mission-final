"""Independent shelf take: reorder packaging, change azimuth, distance and exposure."""
import math, os, sys
from pathlib import Path
import numpy as np
from PIL import Image
from run import call,here,read,runtime,sha,write

src=here/'CokeCan'
d=here/'HeldOutCan'
d.mkdir(exist_ok=True)
c=read(src/'config.json')
c['registration']=[]
c['tasks']=[t for t in c['tasks'] if not t['key'].endswith('_side')]
c['lighting']['day']['exposure']-=.4
c['lighting']['night_lit']['practical_energy_w']=105
for i in range(6):
    with Image.open(src/f'label{(i*5+3)%6}.png') as im:
        im.transpose(Image.Transpose.ROTATE_180).save(d/f'label{i}.png')
for t in c['tasks']:
    for i,f in enumerate(t['frames']):
        pose=f['camera_pose']
        angle=math.radians(12+1.6*i)
        co,si=math.cos(angle),math.sin(angle)
        rot=np.array([[co,-si,0],[si,co,0],[0,0,1]])
        m=np.array(f['camera_matrix_world'])
        focus=np.array(pose['focus'])
        m[:3,3]=focus+rot@(m[:3,3]-focus)*1.10
        m[:3,:3]=rot@m[:3,:3]
        pose.update(location=m[:3,3].tolist(),matrix_world=m.tolist())
        f['camera_matrix_world']=m.tolist()
write(d/'config.json',c)
call([str(runtime/'blender-4.5.9-linux-x64/blender'),'--background','--factory-startup',
      '--disable-autoexec','--python-exit-code','2','--python',str(here/'render.py'),'--',str(d)],d/'render.log')
frames=read(d/'rendered.json')
m=read(src/'plain.json')
t=m['targets'][0]
for f in t['registration']:
    path=d/f['path'];path.parent.mkdir(exist_ok=True)
    if not path.exists():os.link(src/f['path'],path)
t['queries']=[]
plan=[]
for task in c['tasks']:
    k=task['key']+'_shelf'
    t['queries'].append(dict(id=k,label=task['label'],condition='새 각도와 조명의 진열대',frames=frames[k]))
    plan.append(dict(id=k,frames=[dict(lighting=task['lighting']) for f in frames[k]]))
write(d/'plan.json',dict(targets=[dict(id='CokeCan',queries=plan)]))
m['scene'].update(background_config=sha(d/'config.json'),gallery_plan_sha256=sha(d/'plan.json'))
write(d/'plain.json',m)
for variant in ['before','body-v6']:
    args=[sys.executable,'final_project/tests/benchmark_rendered_scene.py',str(d/'plain.json'),
          '--output',str(d/(variant+'-results.json'))]
    if variant=='before':args+=['--edge-dir',str(here/'pre-improvement')]
    call(args,d/(variant+'.log'))
