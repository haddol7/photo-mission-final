"""Offline scoring reads scene identity and boxes only after paired replay."""
import json
from collections import Counter
from pathlib import Path

folder=Path(__file__).resolve().parent
def read(p):return json.loads(p.read_text(encoding='utf8'))

def overlap(box,other):
    if not box or not other:return None
    b=[max(0,other['x'][0]),max(0,other['y_top'][0]),min(1,other['x'][1]),min(1,other['y_top'][1])]
    def area(p):return max(0,p[2]-p[0])*max(0,p[3]-p[1])
    both=area([max(box[0],b[0]),max(box[1],b[1]),min(box[2],b[2]),min(box[3],b[3])])
    return round(both/max(1e-8,area(box)+area(b)-both),4)

rows=[]
for filename in ('CokeCan','iMacPro','barrel','side-CokeCan','side-iMacPro','HeldOutCan','extra-hydrant'):
    res=read(folder/f'replay-{filename}.json')
    manifest=read(folder.parent/res['manifest'])
    side=filename.startswith('side-')
    for q in manifest['targets'][0]['queries']:
        query_id=q['id']
        output=res['queries'][query_id]
        group='side' if side else 'shelf' if filename=='HeldOutCan' else 'hydrant' if filename=='extra-hydrant' else 'original'
        if 'clone_only' in query_id or query_id.endswith('_target_at_side'):
            group='clone'
        correct=q['label']=='same_instance'
        row=dict(model=res['model'],case=query_id,group=group,positive=correct)
        last=q['frames'][-1]
        expected=next((last[k] for k in ('target_bbox','central_bbox','evaluation_bbox','target_bbox_gt') if last.get(k)),None) if correct else None
        for mode in ('baseline','yolo'):
            result=output[mode]
            status=result['status']
            if mode=='baseline' or result.get('fallback'):
                box=output['baseline'].get('observed_box')
            else:
                box=next((t['box'] for t in result.get('final_tracks',[]) if t['track']==result.get('selected_track')),None)
            match=overlap(box,expected) if status=='approved' else None
            row[mode]=dict(status=status,final_box_iou=match)
            if mode=='yolo':
                row['fallback']=result.get('fallback')
        rows.append(row)
agg={}
for group in ('original','side','clone','shelf','hydrant','primary'):
    batch=[r for r in rows if (r['group']!='clone' if group=='primary' else r['group']==group)]
    agg[group]={}
    for mode in ('baseline','yolo'):
        eligible=[r for r in batch if r[mode]['status']!='not_registered']
        pos=[r for r in eligible if r['positive']]
        neg=[r for r in eligible if not r['positive']]
        agg[group][mode]=dict(planned=len(batch),tested=len(eligible),positive=len(pos),positive_approved=sum(r[mode]['status']=='approved' for r in pos),
             negative=len(neg),negative_approved=sum(r[mode]['status']=='approved' for r in neg),
             distribution=dict(Counter(r[mode]['status'] for r in batch)))
summary=dict(scope='clutter, new off-centre presence, independent shelf take and weather/replay hydrant; clone stress scored separately',
             metric='sequence; final_box_iou is a post-hoc spatial check against projected 3D bounds, not a pixel mask',
             summary=agg,rows=rows)
(folder/'paired-score.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
print(json.dumps(agg))
