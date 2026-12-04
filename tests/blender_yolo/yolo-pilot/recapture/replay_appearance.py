"""Fresh v3 inference, same camera follow-up RGB and v1 frozen negative control."""
import json
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here.parent/'v2-probe'), str(here.parent)]
import replay as lab
import appearance_conflict


def main():
    first = json.loads((here/'replay.json').read_bytes())
    fixture = json.loads((here/'manifest.json').read_bytes())
    assert first['manifest_sha256'] == lab.sha(here/'manifest.json')
    assert first['detections_sha256'] == lab.sha(here/'detections.json')
    assert first['bank_sha256'] == lab.sha(here.parent/'bank-CokeCan.npz')
    bank = lab.capture.Target.decode((here.parent/'bank-CokeCan.npz').read_bytes())
    predictions = json.loads((here/'detections.json').read_bytes())['frames']
    versions = {p.name:lab.sha(p) for p in [here.parent/'improved_candidates.py',here.parent/'distinct_proposals.py',
                                            here.parent/'v2-probe/appearance_conflict.py',Path(__file__)]}
    previous = dict(first)
    previous['algorithm_sha256']=versions['improved_candidates.py']
    previous['provenance']=versions
    previous['v1_followup_sha256']=lab.sha(here/'replay.json')
    previous['queries']={}
    for q in fixture['targets'][0]['queries']:
        prior=first['queries'][q['id']]
        frames=[{k:f[k] for k in ('path','sha256','timestamp')} for f in q['frames']]
        assert all(lab.sha(here/f['path'])==f['sha256'] for f in frames)
        current=prior['yolo']
        if frames:
            has_proposal=any(lab.tracked_candidates(predictions[f['sha256']]['dets'],{})[0] for f in frames)
            current=appearance_conflict.guided(bank,frames,here,predictions,{} if has_proposal else prior['baseline'])
            assert not has_proposal or not current['fallback']
        previous['queries'][q['id']]={**prior,'yolo':current}
        print(q['id'],current['status'],flush=True)
    lab.save(here/'replay-appearance.json', previous)


if __name__=='__main__': main()
