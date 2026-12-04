"""Compare fresh verification after a camera action, without supplying scene truth to a verifier."""
from pathlib import Path
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
PARENT = HERE.parent
sys.path.insert(0, str(PARENT))
import evaluate as trial
import replay as lab


def first_finish(bank, frames, det, name, full):
    i = next((i for i,s in enumerate(full['trace']) if s['ready']),None)
    if i is None:
        return dict(tested=False,reason='no_ready_signal',full_status=full['status'])
    prefix = frames[:i+1]
    result = (trial.via_detector(bank,prefix,det,True) if name=='yolo' else
              trial.centered(bank,prefix,name=='central_guard',True))
    assert result['trace'][-1]['ready']
    return dict(tested=True,frame_index=i,timestamp=prefix[-1]['timestamp'],rgb_sha256=prefix[-1]['sha256'],
                elapsed_from_recapture_s=round(prefix[-1]['timestamp']-frames[0]['timestamp'],3),
                full_status=full['status'],first_finish=result)


def main():
    (HERE/'masks').mkdir(exist_ok=True)
    first=trial.read(PARENT/'replay.json')
    for module in (trial,trial.v5,trial.v5.v4,trial.v5.v3,trial.candidate,trial.distinct_proposals,lab):
        p=Path(module.__file__)
        assert lab.sha(p)==first['code_sha256'][p.name],p
    manifest=HERE/'manifest.json'
    detfile=HERE/'detections.json'
    take=trial.read(manifest)
    detections=trial.read(detfile)
    assert take['render_complete']
    assert take['source_manifest_sha256']==lab.sha(PARENT/'manifest.json')
    assert take['source_replay_sha256']==lab.sha(PARENT/'replay.json')
    assert take['source_detections_sha256']==lab.sha(PARENT/'detections.json')
    assert detections['weights_sha256']==first['weights_sha256']
    assert lab.sha(manifest) in detections['manifests'].values()
    bankfile=PARENT.parent/'bank-CokeCan.npz'
    assert lab.sha(bankfile)==first['bank_sha256']
    bank=lab.capture.Target.decode(bankfile.read_bytes())
    spec=take['targets'][0]
    triggered={k for k,v in take['selection'].items() if v['status']=='triggered'}
    pairs={(q['source_query'],q['action']) for q in spec['queries']}
    assert pairs=={(source,action) for source in triggered for action in ('candidate','center')}
    assert len(pairs)==len(spec['queries'])
    old_reg=first['registration']
    registration=dict(old_reg,trace=[])
    for f,s in zip(spec['registration'],old_reg['trace'],strict=True):
        assert lab.sha(HERE/f['path'])==f['sha256']==s['sha256']
        registration['trace'].append(dict(s,path=f['path']))
    result=dict(model=first['model'],registration=registration,bank_sha256=first['bank_sha256'],
                manifest=manifest.relative_to(lab.audit).as_posix(),manifest_sha256=lab.sha(manifest),
                detections_sha256=lab.sha(detfile),parent_replay_sha256=lab.sha(PARENT/'replay.json'),
                code_sha256={**first['code_sha256'],'evaluate_search.py':lab.sha(Path(__file__))},
                timing_protocol=first['timing_protocol'],state='Fresh state per follow-up. No evidence from the initial find contributes to approval.',
                queries={})
    with patch.object(trial, 'HERE', HERE):
        for i,q in enumerate(spec['queries']):
            frames=[{k:f[k] for k in ('path','sha256','timestamp')} for f in q['frames']]
            assert len(frames)==5 and len({f['sha256'] for f in frames})==len(frames)
            assert all(lab.sha(HERE/f['path'])==f['sha256'] for f in frames)
            det=detections['frames']
            answers=trial.evaluate(bank,frames,det,i)
            early={name:first_finish(bank,frames,det,name,answers[name]) for name in trial.ARMS}
            result['queries'][q['id']]=dict(source_query=q['source_query'],action=q['action'],label=q['label'],
                                            lighting=q.get('lighting'),**answers,first_finish=early)
            print(q['id'],[(n,answers[n]['status'],early[n]['first_finish']['status'] if early[n]['tested'] else 'no_ready')
                            for n in trial.ARMS],flush=True)
            lab.save(HERE/'replay.inprogress',result)
    result['timing_summary']=trial.timing_summary(result['queries'])
    lab.save(HERE/'replay.inprogress',result)
    (HERE/'replay.inprogress').replace(HERE/'replay.json')


if __name__=='__main__':main()
