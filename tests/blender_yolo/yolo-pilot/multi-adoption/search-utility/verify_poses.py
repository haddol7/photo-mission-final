"""Validate actual equal distances from renderer camera data after image selection."""
import hashlib,json
from pathlib import Path
import numpy as np
import cv2

base=Path(__file__).resolve().parent
read=lambda p:json.loads(p.read_bytes())
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def unit(x): return x/np.linalg.norm(x)
def angle(a,b): return round(float(np.degrees(np.arccos(np.clip(unit(a)@unit(b),-1,1)))),5)
m=read(base/'manifest.json')
p=read(base.parent/'manifest.json')
assert m['source_manifest_sha256']==sha(base.parent/'manifest.json')
original={q['id']:q for q in p['targets'][0]['queries']}
takes={q['id']:q for q in m['targets'][0]['queries']}
rows={}
for name,sel in m['selection'].items():
    if sel['status']!='triggered':continue
    host=original[name]; first=host['frames'][sel['trigger']['index']]
    mat=np.asarray(first['camera_matrix_world'])
    source=mat[:3,3]
    assert sel['trigger']['sha256']==first['sha256']
    poses={};readings={}
    for action in ('candidate','center'):
        q=takes[name+'__'+action];fs=q['frames']; assert len(fs)==5
        assert all(f['sha256']==sha(base/f['path']) and f['index_sha256']==sha(base/f['index_mask_path']) for f in fs)
        xyz=np.array([np.array(f['camera_matrix_world'])[:3,3] for f in fs])
        poses[action]=xyz
        step=np.linalg.norm(np.diff(np.vstack((source,xyz)),axis=0),axis=1)
        displacements=np.linalg.norm(xyz-source,axis=1)
        forwards=np.array([-np.array(f['camera_matrix_world'])[:3,2] for f in fs])
        readings[action]=dict(step_lengths_m=step.tolist(),sum_m=float(step.sum()),distance_from_start_m=displacements.tolist(),
            view_turn_from_source_deg=[angle(-mat[:3,2],v) for v in forwards],
            lens_mm=[f['camera_pose']['lens_mm'] for f in fs],times_s=[f['timestamp'] for f in fs])
    delta=max(abs(np.array(readings['candidate']['step_lengths_m'])-readings['center']['step_lengths_m']))
    assert delta<.00001 and readings['candidate']['lens_mm']==readings['center']['lens_mm'] and readings['candidate']['times_s']==readings['center']['times_s']
    originalmask=np.load(base.parent/first['index_mask_path'],allow_pickle=False)['index']
    restoredmask=np.load(base/'restore'/name/'trigger-index.npz',allow_pickle=False)['index']
    originalrgb=cv2.imread(str(base.parent/first['path']))
    restoredrgb=cv2.imread(str(base/'restore'/name/'trigger.png'))
    diff=np.abs(originalrgb.astype(int)-restoredrgb.astype(int))
    rows[name]=dict(source_frame=first['path'],source_pixels=int(originalmask.size),
                    index_identical_fraction=float((originalmask==restoredmask).mean()),
                    render_mean_absolute_rgb_delta=float(diff.mean()),
                    rgb_pixels_channel_delta_at_least_16=int((diff.max(axis=2)>=16).sum()),
                    max_step_delta_m=float(delta),arms=readings)
result=dict(manifest_sha256=sha(base/'manifest.json'),source_manifest_sha256=sha(base.parent/'manifest.json'),
    conditions='Same length/magnitude 3D movements in ray-aligned coordinate frames, not identical world-space trajectories. Same lens, times, Blender scene and starting camera for both.',
    source_count=len(m['selection']),trigger_count=len(rows),rendered_new_rgb=sum(len(q['frames']) for q in takes.values()),sources=rows)
(base/'pose-qa.json').write_text(json.dumps(result,indent=1))
for k,item in rows.items():print(k,item['index_identical_fraction'],item['render_mean_absolute_rgb_delta'],item['max_step_delta_m'],item['arms']['candidate']['sum_m'],item['arms']['center']['sum_m'])
