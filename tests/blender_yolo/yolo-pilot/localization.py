"""Post-hoc localization scores on rendered projection boxes. No identity claim."""
import json
import statistics
from pathlib import Path
from itertools import chain

h=Path(__file__).resolve().parent
def read(p): return json.loads(p.read_text())
def area(b): return max(0,b[2]-b[0])*max(0,b[3]-b[1])
def overlaps(a,b):
    if not b or not b['in_front']: return 0
    gt=[max(0,b['x'][0]),max(0,b['y_top'][0]),min(1,b['x'][1]),min(1,b['y_top'][1])]
    both=area([max(a[0],gt[0]),max(a[1],gt[1]),min(a[2],gt[2]),min(a[3],gt[3])])
    return both / max(1e-9,area(a)+area(gt)-both)

score={'metric':'class-agnostic max proposal IoU >= 0.5 with visible image-clipped projected 3D bounds; positives only, denominator includes misses; absent branch counts boxes, not false approvals','queries':[], 'unique_frames':{}, 'offcentre':{}}
for input_file in ('detections-v2.json','side-detections.json','extra-detections.json'):
    det=read(h/input_file); seen=set()
    for rel in det['manifests']:
        manifest=read(h.parent/rel)
        for t in manifest['targets']:
            for q in t['queries']:
                frames=q['frames']
                if tuple(f['sha256'] for f in frames) in seen: continue
                seen.add(tuple(f['sha256'] for f in frames))
                row=dict(manifest=rel, id=q['id'],label=q['label'],N=len(frames),has_box=0,multiple=0,gt_eligible=0,localized=0)
                for f in frames:
                    boxes=det['frames'][f['sha256']]['dets']
                    row['has_box']+=bool(boxes)
                    row['multiple']+=len(boxes)>=2
                    b=next((f[k] for k in ['target_bbox','central_bbox','evaluation_bbox','target_bbox_gt'] if f.get(k)),None)
                    if q['label']=='same_instance' and b and b['in_front']:
                        row['gt_eligible']+=1
                        row['localized']+=any(overlaps(p['box'],b)>=.5 for p in boxes)
                score['queries'].append(row)
    score['unique_frames'][input_file]=dict(count=len(det['frames']),median_inference_ms=statistics.median(v['ms'] for v in det['frames'].values()))
for model in ('CokeCan','iMacPro'):
    manifest=read(h/'side'/model/'manifest.json')
    replay=read(h/f'replay-side-{model}.json')
    det=read(h/'side-detections.json')
    for q in manifest['targets'][0]['queries']:
        if q['label']!='same_instance':continue
        traces=replay['queries'][q['id']]['yolo']['trace']
        if not traces: continue
        totals=dict(frames=len(traces),localized=0,considered=0,retained=0,ready=0)
        for f,r in zip(q['frames'],traces,strict=True):
            assert f['sha256']==r['sha256']
            matched=[s for s in r['tracks'] if overlaps(s['box'],f['target_bbox'])>=.5]
            totals['localized']+=any(overlaps(s['box'],f['target_bbox'])>=.5 for s in det['frames'][f['sha256']]['dets'])
            totals['considered']+=bool(matched)
            totals['retained']+=any(s['consistent'] for s in matched)
            totals['ready']+=any(s['ready'] for s in matched)
        score['offcentre'][model+'/'+q['id']]=totals
(h/'localization-score.json').write_text(json.dumps(score,indent=2))
print(score['offcentre'],score['unique_frames'])
