import json
import os
import time
from pathlib import Path
import replay as lab

h=lab.here
base=lab.audit/'v5-lamp-protocol/fixture-lamp-append28-midday'
source=base/'manifest.json'
m=json.loads(source.read_text())
t=next(t for t in m['targets'] if t['id']=='hydrant')
out=h/'extra'
out.mkdir(exist_ok=True)
for frames in [t['registration'],*[q['frames'] for q in t['queries']]]:
    for f in frames:f['path']=os.path.relpath(base/f['path'],out)
m['targets']=[t]
manifest=out/'hydrant.json'
lab.save(manifest,m)
bank,reg=lab.enroll(lab.capture,t,out,m['registration_roi'],lab.SEED)
lab.same_trace(t['registration'],reg['trace'])
detfile=h/'extra-detections.json'
deadline=time.monotonic()+450
while not detfile.is_file():
    if time.monotonic()>deadline:raise TimeoutError(detfile)
    time.sleep(3)
det=json.loads(detfile.read_text())['frames']
result=dict(model='hydrant',manifest=str(manifest.relative_to(lab.audit)),manifest_sha256=lab.sha(manifest),registration=reg,
            detections_sha256=lab.sha(detfile),queries={})
for q in t['queries']:
    arms=lab.evaluate_query(bank,q['frames'],out,det) if bank else {k:dict(status='not_registered',trace=[],reason=reg['reason']) for k in ('baseline','yolo')}
    result['queries'][q['id']]=dict(label=q['label'],**arms)
    print(q['id'],arms['baseline']['status'],arms['yolo']['status'],flush=True)
lab.save(h/'replay-extra-hydrant.json',result)
