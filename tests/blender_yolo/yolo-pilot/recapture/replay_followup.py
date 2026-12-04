"""Score a new capture session following the initial visual recenter cue."""
import json
import sys
from pathlib import Path

here=Path(__file__).resolve().parent
sys.path.insert(0,str(here.parent))
import replay as lab
from improved_candidates import guided


def main():
    first=here.parent/'improved-v1/replay-side-CokeCan.json'
    old=json.loads(first.read_bytes())
    manifest=here/'manifest.json'
    fixture=json.loads(manifest.read_bytes())
    assert lab.sha(first)==fixture['first_run_sha256']
    spec=fixture['targets'][0]
    bank=here.parent/'bank-CokeCan.npz'
    assert old['registration']['artifact_sha256']==lab.sha(bank)
    target=lab.capture.Target.decode(bank.read_bytes())
    detfile=here/'detections.json'
    predictions=json.loads(detfile.read_bytes())
    assert predictions['manifests'][str(manifest.relative_to(lab.audit))]==lab.sha(manifest)
    assert predictions['weights_sha256']=='8b3b748c1e592ddd8868022e8732fde20025197328490623cc16c6f24d0782ee'
    registration=dict(old['registration'])
    registration['trace']=[dict(t, path=f['path']) for t,f in zip(old['registration']['trace'], spec['registration'], strict=True)
                           if t['sha256']==f['sha256']==lab.sha(here/f['path'])]
    assert len(registration['trace'])==len(spec['registration'])
    result = dict(model='CokeCan',manifest=str(manifest.relative_to(lab.audit)),manifest_sha256=lab.sha(manifest),
                  registration=registration,bank_sha256=lab.sha(bank),detections_sha256=lab.sha(detfile),
                  algorithm_sha256=lab.sha(here.parent/'improved_candidates.py'),first_run_sha256=lab.sha(first),queries={})
    assert result['algorithm_sha256']==old['algorithm_sha256']
    for q in spec['queries']:
        frames=[{k:f[k] for k in ('sha256','path','timestamp')} for f in q['frames']]
        assert all(f['sha256']==lab.sha(here/f['path']) for f in frames)
        if not frames:
            assert q['trigger'] is None
            control=current=dict(status='not_run',reason=q['not_run'],trace=[])
        else:
            control=lab.baseline(target,frames,here)
            det=predictions['frames']
            eligible=any(lab.tracked_candidates(det[f['sha256']]['dets'], {})[0] for f in frames)
            current=guided(target,frames,here,det,{} if eligible else control)
            assert not eligible or not current['fallback']
        result['queries'][q['id']]=dict(label=q['label'],scene_label=old['queries'][q['source_query']].get('scene_label',q['label']),
                                       lighting=q['lighting'],trigger=q['trigger'],source_query=q['source_query'],
                                       baseline=control,yolo=current)
        print(q['id'],control['status'],current['status'],flush=True)
    lab.save(here/'replay.json',result)


if __name__=='__main__': main()
