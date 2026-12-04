"""Post-hoc instance attribution against integer render passes at two stopping points."""
import hashlib,json
from collections import Counter
from pathlib import Path
import cv2
import numpy as np


base=Path(__file__).resolve().parent
arms=('baseline','central_guard','yolo')
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p): return json.loads(p.read_bytes())


def attribution(frame, info, target, key):
    mask_path=info.get(key+'_mask_path')
    if not mask_path:
        return dict(status='unattributed',reason='missing_foreground_mask',target_id=target)
    p=base/mask_path
    assert sha(p)==info[key+'_mask_sha256']
    ip=base/frame['index_mask_path']
    assert sha(ip)==frame['index_sha256']
    ids=np.load(ip,allow_pickle=False)['index']
    estimated=cv2.imread(str(p),cv2.IMREAD_GRAYSCALE)
    assert estimated is not None and estimated.shape==ids.shape
    estimated=estimated>0
    counts={}
    for obj in frame['instances']:
        exact=(ids==obj['pass_index'])
        assert int(exact.sum())==obj['visible_pixels']
        if obj['visible_pixels']<64: continue
        intersection=int(np.count_nonzero(estimated & exact))
        union=int(np.count_nonzero(estimated | exact))
        counts[obj['id']]=dict(iou=round(intersection/max(1,union),6),
            mask_purity=round(intersection/max(1,int(estimated.sum())),6),intersection=intersection,union=union)
    ordered=sorted(counts,key=lambda i:-counts[i]['iou'])
    best=ordered[0] if ordered else None
    second=counts[ordered[1]]['iou'] if len(ordered)>1 else 0.
    clear=best is not None and counts[best]['iou']>=.5 and (second<.5 or counts[best]['iou']-second>=.05)
    actual=best if clear else None
    return dict(status=('correct_target' if actual==target and target is not None else 'wrong_object') if clear else 'unattributed',
        actual_id=actual,target_id=target,objects=counts,foreground_mask=mask_path,frame=frame['path'],frame_sha256=frame['sha256'],
        rendered_index=frame['index_mask_path'],rendered_index_sha256=frame['index_sha256'],timestamp=frame['timestamp'])


def main():
    mp=base/'manifest.json';rp=base/'replay.json'
    manifest=read(mp); replay=read(rp)
    assert replay['manifest_sha256']==sha(mp) and len(replay['queries'])==16
    summary={arm:{mode:Counter() for mode in ('approved_at_finish','first_ready')} for arm in arms}
    cases={}
    for q in manifest['targets'][0]['queries']:
        frames=q['frames'];target=q['target_id']
        rows={}
        for arm in arms:
            a=replay['queries'][q['id']][arm]
            assert [f['sha256'] for f in a['trace']]==[f['sha256'] for f in frames]
            final=None
            if a['status']=='approved':
                final=attribution(frames[-1],a,target,'approved')
                summary[arm]['approved_at_finish'][final['status']]+=1
            first=None
            for index,(step,f) in enumerate(zip(a['trace'],frames,strict=True)):
                if not step['ready']:continue
                selected=None
                details=step
                if arm=='yolo' and not a.get('fallback'):
                    selected=step['chosen_track']
                    details=next(t for t in step['tracks'] if t['track']==selected)
                    assert details['ready']
                first=attribution(f,details,target,'observed')
                first.update(frame_index=index,selected_track=selected)
                summary[arm]['first_ready'][first['status']]+=1
                break
            rows[arm]=dict(final_status=a['status'],approved_at_finish=final,first_ready=first)
        cases[q['id']]=rows
    result=dict(manifest_sha256=sha(mp),replay_sha256=sha(rp),script_sha256=sha(Path(__file__)),
        method='Final approved foreground PNG or first ready foreground PNG vs each eligible object pixel ID. Winner requires pixel IoU >=0.5; if runner-up also meets 0.5, require margin >=0.05. All query arms see exactly five frames. First ready indicates an available UI cue, not a replay of user stopping at that moment; a finish message can cause one final fresh frame to be analyzed.',
        summary=summary,queries=cases)
    out=base/'pixel-audit.json'
    out.write_text(json.dumps(result,indent=1)+chr(10))
    print(json.dumps(summary))

if __name__=='__main__':main()
