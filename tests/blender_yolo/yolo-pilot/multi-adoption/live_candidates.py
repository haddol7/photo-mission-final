"""Exercise the shipping detector and advisory controller on the frozen camera frames."""
import hashlib
import json
import os
from pathlib import Path
import sys
import time

base = Path(__file__).resolve().parent
audit = base.parents[1]
os.environ.setdefault('OMP_NUM_THREADS','2')
os.environ.setdefault('PHOTO_MISSION_SEGMENT_CACHE', str(audit/'foreground-cache'))
os.environ.setdefault('PHOTO_MISSION_LEARNED_CACHE', str(audit/'clutter/feature-cache'))
project = audit.parents[1]/'final_project'
sys.path.insert(0, str(project/'Edge_System'))
import cv2
from capture import Target
from candidate_search import load_detector
from candidate_recommendation import CandidateRecommendation, overlap

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def main():
    cv2.setNumThreads(2)
    spec=json.loads((base/'manifest.json').read_bytes())['targets'][0]
    bank=base.parent/'bank-CokeCan.npz'
    target=Target.decode(bank.read_bytes())
    detector=load_detector()
    results={'bank':digest(bank), 'manifest':digest(base/'manifest.json'),
             'model':detector.meta['model_sha256'],
             'code':{m:digest(project/'Edge_System'/m) for m in ('candidate_search.py','candidate_recommendation.py','candidate_appearance.py')},'queries':{}}
    for case in spec['queries']:
        observer=CandidateRecommendation(target)
        frames=[]
        for f in case['frames']:
            path=base/f['path']
            assert digest(path)==f['sha256']
            im=cv2.imread(str(path))
            start=time.monotonic()
            boxes=detector.detect(im)
            pick=observer.observe(im, f['timestamp'], boxes)
            duration=time.monotonic()-start
            actual=None
            if pick is not None:
                box=next(b['box'] for b in boxes if b['id']==pick)
                iou, physical=max(((overlap(box,i['visible_box']),i['id']) for i in f['instances'] if i['visible_box']), default=(0,None))
                actual=physical if iou>=.5 else 'unresolved'
            frames.append(dict(sha256=f['sha256'],timestamp=f['timestamp'],boxes=boxes,
                               recommended=pick,matched_instance=actual,computation_s=round(duration,3)))
        results['queries'][case['id']]=frames
        print(case['id'],[(len(f['boxes']),f['recommended'],f['matched_instance']) for f in frames],flush=True)
    out=base/'live-candidates-v2.json'
    out.with_suffix('.tmp').write_text(json.dumps(results,ensure_ascii=False,indent=1,allow_nan=False)+'\n')
    out.with_suffix('.tmp').replace(out)

if __name__=='__main__':
    main()
