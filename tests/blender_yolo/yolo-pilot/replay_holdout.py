"""Use the frozen shelf nuisance suite with the exact same two arms."""
import json
import replay as lab

name="HeldOutCan"
base=lab.audit/'busy-background'/name
manifest=base/'plain.json'
m=json.loads(manifest.read_text())
spec=m['targets'][0]
for f in spec['registration']:assert lab.sha(base/f['path'])==f['sha256']
target,reg=lab.enroll(lab.capture,spec,base,m['registration_roi'],lab.SEED)
lab.same_trace(spec['registration'],reg['trace'])
det=lab.here/'detections-v2.json'
detections=json.loads(det.read_text())['frames']
result=dict(model=name,manifest=str(manifest.relative_to(lab.audit)),manifest_sha256=lab.sha(manifest),
            registration=reg,queries={},detections_sha256=lab.sha(det),seed=lab.SEED,
            engine_hashes=lab.engine_source_hashes(lab.root/'final_project/Edge_System'),
            experiment_sha256=lab.sha(lab.here/'replay.py'))
for q in spec['queries']:
    arms=lab.evaluate_query(target,q['frames'],base,detections) if target else {
        arm:dict(status='not_registered',reason=reg['reason'],trace=[]) for arm in ('baseline','yolo')}
    result['queries'][q['id']]=dict(label=q['label'],strict_identity_scored=True,**arms)
    print(name,q['id'],*[a['status'] for a in arms.values()],flush=True)
lab.save(lab.here/'replay-HeldOutCan.json', result)
