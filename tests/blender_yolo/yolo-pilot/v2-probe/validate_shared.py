"""Replay the RGB exposure applicability check with frozen enrollment, detector and control."""
import json,sys
from pathlib import Path

here=Path(__file__).resolve().parent
pilot=here.parent
sys.path.insert(0,str(pilot))
import replay as lab
import appearance_shared as v4


def read(p):
    return json.loads(p.read_bytes())


def run(base):
    original = read(base/'replay-appearance.json')
    manifest = base/'manifest.json'
    assert lab.sha(manifest)==original['manifest_sha256']
    bank=pilot/'bank-CokeCan.npz'
    assert lab.sha(bank)==original['bank_sha256']
    detfile=base/'detections.json'
    assert lab.sha(detfile)==original['detections_sha256']
    target=lab.capture.Target.decode(bank.read_bytes())
    det=read(detfile)['frames']
    result=dict(original)
    result['queries']={}
    result['parent_v3_sha256']=lab.sha(base/'replay-appearance.json')
    result['applicability_sha256']=lab.sha(Path(v4.__file__))
    result['algorithm_sha256']=result['applicability_sha256']
    result['dependency_hashes']={p.name:lab.sha(p) for p in (here/'appearance_conflict.py',here/'appearance_applicable.py',pilot/'improved_candidates.py',
                                                           pilot/'distinct_proposals.py',pilot/'replay.py',Path(__file__).resolve())}
    for q in read(manifest)['targets'][0]['queries']:
        previous=original['queries'][q['id']]
        control=previous['baseline']
        frames=[{k:f[k] for k in ('sha256','path','timestamp')} for f in q['frames']]
        assert all(lab.sha(base / f['path'])==f['sha256'] for f in frames)
        current=v4.guided(target,frames,base,det,control)
        print(q['id'],control['status'],current['status'],[(t['appearance'].get('signed_ev_outside'),t['appearance']['fraction']) for e in current['trace'] for t in e['tracks'] if t['consistent']],flush=True)
        result['queries'][q['id']]={**previous,'yolo':current}
    lab.save(base/'replay-shared.json',result)

if __name__=='__main__':
    run(Path(sys.argv[1]).resolve() if len(sys.argv)>1 else here/'marked')
