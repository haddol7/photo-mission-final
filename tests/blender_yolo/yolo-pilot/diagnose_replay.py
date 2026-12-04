"""Read-only, post-verdict evaluation of saved detections, track traces and true scene extents."""
import json
import statistics
from pathlib import Path

here=Path(__file__).resolve().parent
det=json.loads((here/'detections-v2.json').read_text())['frames']
def iou(a,b):
    area=lambda box:max(0,box[2]-box[0])*max(0,box[3]-box[1])
    intersection=area((max(a[0],b[0]),max(a[1],b[1]),min(a[2],b[2]),min(a[3],b[3])))
    return intersection/max(1e-12,area(a)+area(b)-intersection)
def bounds(f):
    box=next((f.get(k) for k in ('target_bbox_gt','central_bbox','evaluation_bbox') if f.get(k)),None)
    if not box or not box.get('in_front'):return None
    return [max(0,box['x'][0]),max(0,box['y_top'][0]),min(1,box['x'][1]),min(1,box['y_top'][1])]
def stats(rows):
    return dict(frames=len(rows),any_box=sum(r['any_box'] for r in rows),
                raw_localized=sum(r['raw_localized'] for r in rows),
                considered_localized=sum(r['considered_localized'] for r in rows),
                retained_localized=sum(r['retained_localized'] for r in rows),
                ready_localized=sum(r['ready_localized'] for r in rows))
out={}
lat={}
for model in ['CokeCan','barrel','iMacPro','HeldOutCan']:
    results=json.loads((here/f'replay-{model}.json').read_text())
    spec=json.loads((here.parent/results['manifest']).read_text())['targets'][0]
    data=[]
    cpu=[[],[]]
    for q in spec['queries']:
        result=results['queries'][q['id']]
        if not result['yolo']['trace']:continue
        for f,bt,yt in zip(q['frames'],result['baseline']['trace'],result['yolo']['trace'],strict=True):
            assert f['sha256']==bt['sha256']==yt['sha256']
            cpu[0].append(bt['processing_ms']); cpu[1].append(yt['processing_ms'])
            if q['label']!='same_instance':continue
            b=bounds(f);assert b
            candidates=yt['tracks']
            dets=det[f['sha256']]['dets']
            localized=lambda a:iou(a['box'],b)>=0.5
            data.append(dict(sha=f['sha256'],qid=q['id'],any_box=bool(dets),
                             raw_localized=any(localized(a) for a in dets),
                             considered_localized=any(localized(a) for a in candidates),
                             retained_localized=any(localized(a) and a['consistent'] for a in candidates),
                             ready_localized=any(localized(a) and a['ready'] for a in candidates)))
    out[model]=dict(summary=stats(data),frames=data)
    if cpu[0]: lat[model]={m:round(statistics.median(v),1) for m,v in zip(('baseline_ms','yolo_ms'),cpu)}
summary=stats([r for v in out.values() for r in v['frames']]);print(summary,lat)
(here/'replay-diagnostics.json').write_text(json.dumps(dict(overlap_iou=.5,score_unit='frame, genuine sequences after host success only',summary=summary,models=out,elapsed_replay_median_ms=lat),indent=1))
