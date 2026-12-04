"""Call the frozen verifier's real finish() at the first recorded ready signal."""
import json
from pathlib import Path

import evaluate as trial
import replay as lab

HERE = Path(__file__).resolve().parent


def main():
    original=trial.read(HERE/'replay.json')
    assert original['manifest_sha256']==lab.sha(HERE/'manifest.json')
    assert original['detections_sha256']==lab.sha(HERE/'detections.json')
    bank=HERE.parent/'bank-CokeCan.npz'
    assert original['bank_sha256']==lab.sha(bank)
    assert original['code_sha256']['evaluate.py']==lab.sha(HERE/'evaluate.py')
    for module in (trial.v5,trial.v5.v3,trial.v5.v4,trial.candidate,trial.distinct_proposals,lab):
        path=Path(module.__file__)
        assert original['code_sha256'][path.name]==lab.sha(path)
    target=lab.capture.Target.decode(bank.read_bytes())
    detector=trial.read(HERE/'detections.json')['frames']
    fixture=trial.read(HERE/'manifest.json')['targets'][0]
    results=dict(replay_sha256=lab.sha(HERE/'replay.json'),manifest_sha256=original['manifest_sha256'],
                 detections_sha256=original['detections_sha256'],bank_sha256=original['bank_sha256'],
                 code_sha256=lab.sha(Path(__file__)),queries={})
    for q in fixture['queries']:
        rows=results['queries'][q['id']]={}
        for name in trial.ARMS:
            full=original['queries'][q['id']][name]
            idx=next((i for i,f in enumerate(full['trace']) if f['ready']),None)
            if idx is None:
                rows[name]=dict(tested=False,reason='no_ready_signal',full_status=full['status'])
                continue
            frames=[{k:f[k] for k in ('path','sha256','timestamp')} for f in q['frames'][:idx+1]]
            assert [f['sha256'] for f in frames]==[s['sha256'] for s in full['trace'][:idx+1]]
            assert all(lab.sha(HERE/f['path'])==f['sha256'] for f in frames)
            data=(trial.via_detector(target,frames,detector,True) if name=='yolo' else
                  trial.centered(target,frames,name=='central_guard',True))
            assert data['trace'][-1]['ready'],(q['id'],name,'prefix did not reproduce ready')
            row=dict(tested=True,frame_index=idx,timestamp=frames[-1]['timestamp'],rgb_sha256=frames[-1]['sha256'],
                     full_status=full['status'],first_finish=data)
            rows[name]=row
            print(q['id'],name,'t=',frames[-1]['timestamp'],'finish=',data['status'],'full=',full['status'],flush=True)
    lab.save(HERE/'first-finish.json',results)


if __name__=='__main__':main()
