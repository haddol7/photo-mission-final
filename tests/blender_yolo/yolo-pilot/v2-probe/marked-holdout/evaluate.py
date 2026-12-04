import copy,json,sys
from pathlib import Path

out=Path(__file__).resolve().parent
pilot=out.parents[1]
sys.path.insert(0,str(pilot))
import replay as lab
import improved_candidates as improved
import cv2
import numpy as np

mode=sys.argv[1] if len(sys.argv)>1 else 'improved'
if mode=='distinct':
    import distinct_proposals as improved
elif mode=='appearance':
    sys.path.insert(0,str(out.parent))
    import appearance_conflict as improved
elif mode=='applicable':
    sys.path.insert(0,str(out.parent))
    import appearance_applicable as improved
elif mode=='shared':
    sys.path.insert(0,str(out.parent))
    import appearance_shared as improved

def read(path):return json.loads(path.read_text())
m=read(out/'manifest.json')
spec=m['targets'][0]
bank=pilot/'bank-CokeCan.npz'
target=lab.capture.Target.decode(bank.read_bytes())
prior=read(pilot/'replay-CokeCan.json')
reg=copy.deepcopy(prior['registration'])
for tr,f in zip(reg['trace'],spec['registration'],strict=True):
    assert tr['sha256']==lab.sha(out/f['path'])==f['sha256']
    tr['path']=f['path']
det=read(out/'detections.json')['frames']
queries=spec['queries']
diff=[]
for A,B,C in zip(*(q['frames'] for q in queries),strict=True):
    assert A['camera_matrix_world']==B['camera_matrix_world']==C['camera_matrix_world']
    a,b,c=(cv2.imread(str(out/f['path'])) for f in (A,B,C))
    bounds=A['visible_box']
    H,W=a.shape[:2]; x0,x1=(int(W*v) for v in bounds['x']);y0,y1=(int(H*v) for v in bounds['y_top'])
    crop=(slice(max(y0,0),min(y1,H)),slice(max(0,x0),min(W,x1)))
    metric=lambda one,two:float((np.max(cv2.absdiff(one[crop],two[crop]),axis=2)>=16).mean())
    diff.append(dict(marked_rgb_delta16_fraction_of_bbox=metric(a,b),clone_rgb_delta16_fraction_of_bbox=metric(a,c),
                     clone_exact_decoded=bool(np.array_equal(a,c))))
assert all(x['marked_rgb_delta16_fraction_of_bbox']>.015 for x in diff),diff
result=dict(model='CokeCan',manifest=str((out/'manifest.json').relative_to(lab.audit)),manifest_sha256=lab.sha(out/'manifest.json'),
    registration=reg,bank_sha256=lab.sha(bank),bank_source='replay-CokeCan.json',detections_sha256=lab.sha(out/'detections.json'),
    algorithm_sha256=lab.sha(Path(improved.__file__)),seed=lab.SEED,pixel_check=diff,queries={})
for q in queries:
    assert all(lab.sha(out/f['path'])==f['sha256'] for f in q['frames'])
    frames=[{k:f[k] for k in ('path','timestamp','sha256')} for f in q['frames']]
    base=lab.baseline(target,frames,out)
    proposal=improved.guided(target,frames,out,det,base)
    result['queries'][q['id']]=dict(label=q['label'],scene_label='clone_stress' if q['id']=='exact_clone_c' else q['label'],lighting='day',baseline=base,yolo=proposal)
    print(q['id'],base['status'],proposal['status'],flush=True)
lab.save(out/('replay.json' if mode=='improved' else f'replay-{mode}.json'),result)
print('RGB difference checks',diff)
