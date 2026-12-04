"""Paired replay of new off-centre object-presence takes using the frozen host bank."""
import json
import sys
from pathlib import Path
import replay as lab

here=lab.here
def main(model):
    base=here/'side'/model
    manifest=base/'manifest.json'
    spec=json.loads(manifest.read_text())['targets'][0]
    reference=json.loads((here/f'replay-{model}.json').read_text())
    reg=dict(reference['registration'])
    reg['trace']=[dict(t,path=f['path']) for t,f in zip(reg['trace'],spec['registration'],strict=True)
                  if t['sha256']==f['sha256']]
    assert len(reg['trace'])==len(spec['registration'])
    detfile=here/'side-detections.json'
    det=json.loads(detfile.read_text())['frames']
    bank=here/f'bank-{model}.npz'
    if reg['status']=='registered':
        assert bank.exists()
        target=lab.capture.Target.decode(bank.read_bytes())
    else:
        target=None
    result=dict(model=model,manifest=str(manifest.relative_to(lab.audit)),
                manifest_sha256=lab.sha(manifest),registration=reg,
                bank_sha256=lab.sha(bank) if target else None,bank_source=f'replay-{model}.json',
                detections_sha256=lab.sha(detfile),seed=lab.SEED,queries={})
    for q in spec['queries']:
        if target:
            arms=lab.evaluate_query(target,q['frames'],base,det)
        else:
            arms={k:dict(status='not_registered',trace=[],reason=reg['reason']) for k in ('baseline','yolo')}
        result['queries'][q['id']]=dict(label=q['label'],scene_label='clone_stress' if 'clone_only' in q['id'] else q['label'],
            lighting=q['lighting'],**arms)
        print(model,q['id'],arms['baseline']['status'],arms['yolo']['status'],flush=True)
    lab.save(here/f'replay-side-{model}.json',result)

if __name__=='__main__':
    for model in sys.argv[1:]:main(model)
