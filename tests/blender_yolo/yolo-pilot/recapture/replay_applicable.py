"""Evaluate exposure applicability on the same follow-up RGB and frozen v3 control."""
import json
import sys
from pathlib import Path

here=Path(__file__).resolve().parent
sys.path[:0]=[str(here.parent/'v2-probe'), str(here.parent)]
import replay as lab
import appearance_applicable


def main():
    parent=here/'replay-appearance.json'
    result=json.loads(parent.read_bytes())
    manifest=here/'manifest.json'
    detections=here/'detections.json'
    bank=here.parent/'bank-CokeCan.npz'
    assert result['manifest_sha256']==lab.sha(manifest)
    assert result['detections_sha256']==lab.sha(detections)
    assert result['bank_sha256']==lab.sha(bank)
    assert result['provenance']['appearance_conflict.py']==lab.sha(here.parent/'v2-probe/appearance_conflict.py')
    bank_data=lab.capture.Target.decode(bank.read_bytes())
    predictions=json.loads(detections.read_bytes())['frames']
    for q in json.loads(manifest.read_bytes())['targets'][0]['queries']:
        row=result['queries'][q['id']]
        frames=[{k:f[k] for k in ('sha256','timestamp','path')} for f in q['frames']]
        assert all(lab.sha(here/f['path'])==f['sha256'] for f in frames)
        if frames:
            boxes=any(lab.tracked_candidates(predictions[f['sha256']]['dets'],{})[0] for f in frames)
            row['yolo']=appearance_applicable.guided(bank_data,frames,here,predictions,{} if boxes else row['baseline'])
            assert not boxes or not row['yolo']['fallback']
        print(q['id'],row['yolo']['status'],flush=True)
    for p in (Path(__file__),Path(appearance_applicable.__file__)):
        result['provenance'][p.name]=lab.sha(p)
    result['v3_followup_sha256']=lab.sha(parent)
    lab.save(here/'replay-applicable.json',result)


if __name__=='__main__': main()
