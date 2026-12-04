"""Check v5 on the same recentered views, including the identical-looking twin."""
import json
import sys
from pathlib import Path

here=Path(__file__).resolve().parent
sys.path[:0]=[str(here.parent/'v2-probe'),str(here.parent)]
import appearance_shared
import replay as lab


def main():
    parent=here/'replay-applicable.json'
    result=json.loads(parent.read_bytes())
    source=json.loads((here/'manifest.json').read_bytes())
    detpath=here/'detections.json'
    bank=here.parent/'bank-CokeCan.npz'
    assert result['manifest_sha256']==lab.sha(here/'manifest.json')
    assert result['detections_sha256']==lab.sha(detpath) and result['bank_sha256']==lab.sha(bank)
    assert result['provenance']['appearance_applicable.py']==lab.sha(here.parent/'v2-probe/appearance_applicable.py')
    target=lab.capture.Target.decode(bank.read_bytes())
    detections=json.loads(detpath.read_bytes())['frames']
    for q in source['targets'][0]['queries']:
        row=result['queries'][q['id']]
        frames=[{k:f[k] for k in ('sha256','timestamp','path')} for f in q['frames']]
        assert all(lab.sha(here/f['path'])==f['sha256'] for f in frames)
        if frames:
            boxes=any(lab.tracked_candidates(detections[f['sha256']]['dets'],{})[0] for f in frames)
            row['yolo']=appearance_shared.guided(target,frames,here,detections,{} if boxes else row['baseline'])
            assert not boxes or not row['yolo']['fallback']
        print(q['id'],row['yolo']['status'],flush=True)
    for p in (Path(__file__),Path(appearance_shared.__file__)):
        result['provenance'][p.name]=lab.sha(p)
    result['v4_followup_sha256']=lab.sha(parent)
    lab.save(here/'replay-shared.json',result)


if __name__=='__main__':main()
