"""Attribute the accepted mask to the visible Blender instance after inference has finished."""
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import pixel_audit


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def verdict(frame, decision, target):
    if decision['status']=='approved':
        out = pixel_audit.attribution(frame,decision,target,'approved')
    else:
        out = dict(status='not_approved',actual_id=None,target_id=target)
    return {**out, 'verification_status':decision['status'], 'timestamp':frame['timestamp'], 'rgb_sha256':frame['sha256']}


def main():
    replay=HERE/'replay.json'
    data=json.loads(replay.read_bytes())
    mp=HERE/'manifest.json'
    assert sha(mp)==data['manifest_sha256']
    result=dict(manifest_sha256=sha(mp),replay_sha256=sha(replay),script_sha256=sha(Path(__file__)),
                attribution_sha256=sha(Path(pixel_audit.__file__)),queries={},summary={})
    counts={}
    fixture=json.loads(mp.read_bytes())
    with patch.object(pixel_audit,'base',HERE):
        for q in fixture['targets'][0]['queries']:
            target=q.get('target_instance_id',q.get('target_id'))
            assert (target is not None)==(q['label']=='same_instance')
            rows=result['queries'][q['id']]={}
            sample=data['queries'][q['id']]
            for name in pixel_audit.arms:
                full=sample[name]
                frames=q['frames']
                assert [f['sha256'] for f in frames]==[s['sha256'] for s in full['trace']]
                end=verdict(frames[-1],full,target)
                info=sample['first_finish'][name]
                if info['tested']:
                    f=frames[info['frame_index']]
                    assert f['sha256']==info['rgb_sha256']
                    first=verdict(f,info['first_finish'],target)
                else:
                    first=dict(status='no_ready_signal',verification_status='not_run',actual_id=None,target_id=target)
                rows[name]=dict(final=end,first=first)
                # An engine can report appearance agreement and ask for more
                # depth evidence. Confirm which actual foreground it inspected
                # for debugging, without counting it as physical approval.
                if full.get('observed_mask_path'):
                    rows[name]['last_observed_foreground']=pixel_audit.attribution(frames[-1],full,target,'observed')
                if name=='yolo':
                    rows[name]['last_candidate_foregrounds']={str(tr['track']):pixel_audit.attribution(frames[-1],tr,target,'observed')
                        for tr in full['final_tracks'] if tr.get('observed_mask_path')}
                for mode,decision in [('final',end),('first',first)]:
                    key=(q['action'],name,mode)
                    counts.setdefault(key,Counter())[decision['status']]+=1
    for (action,name,mode),count in counts.items():
        result['summary'].setdefault(action,{}).setdefault(name,{})[mode]=dict(count)
    (HERE/'judgments.json').write_text(json.dumps(result,ensure_ascii=False,indent=1)+'\n',encoding='utf8')
    print(json.dumps(result['summary']),flush=True)


if __name__=='__main__':main()
