"""Record foreground and surrounding illumination proxies without modifying v3."""
import json, sys
from pathlib import Path
from collections import defaultdict

import cv2
import numpy as np

here = Path(__file__).resolve().parent
pilot = here.parent
sys.path.insert(0,str(pilot))
import replay as lab
import improved_candidates as candidate
import distinct_proposals as distinct
import appearance_conflict as v3


def stats(pixels):
    if len(pixels) < 16:
        return {}
    pix = np.asarray(pixels, np.float32)
    Y = pix @ np.float32([.114,.587,.299])
    lo,hi = np.percentile(Y,[75,95])
    bright = pix[(Y>=lo) & (Y<=hi)]
    chromaticity = np.median(bright/np.maximum(1,bright.sum(axis=1,keepdims=True)),axis=0)
    return dict(luma=np.percentile(Y,[25,50,75,90,95]).round(1).tolist(),
                bright_bgr=chromaticity.round(3).tolist())


def ambient(bgr):
    h,w = bgr.shape[:2]
    outside = np.ones((h,w),bool)
    outside[h//6:5*h//6,w//6:5*w//6] = False
    return stats(bgr[outside])


def read(p):
    return json.loads(p.read_text())


def run():
    target = lab.capture.Target.decode((pilot/'bank-CokeCan.npz').read_bytes())
    output = {'bank_foreground':[stats(ref.rgb[...,::-1][v3.interior(ref.mask)]) for ref in target.reference_images]}
    for case,base,specpath,detpath in [
        ('original',lab.audit/'clutter/CokeCan','solo.json',pilot/'detections-v2.json'),
        ('marked',here/'marked','manifest.json',here/'marked/detections.json'),
    ]:
        spec = read(base/specpath)['targets'][0]
        output[case] = {}
        detections = read(detpath)['frames']
        if case=='original':
            output['register_ambient']=[ambient(lab.image_at(base,f)) for f in spec['registration']]
        for q in spec['queries']:
            if case=='original' and q['label']!='same_instance': continue
            frames=q['frames']
            collected=defaultdict(list)
            def measure(t,image,timestamp,d):
                guide, box, ok=candidate.observe(t,image,timestamp,d)
                seg=lab.current_mask(t['state'])
                if ok and seg.valid:
                    dx,dy=t['shift']
                    shifted=image
                    if dx or dy:
                        shifted=cv2.warpAffine(image,np.float32([[1,0,dx],[0,1,dy]]),(image.shape[1],image.shape[0]),flags=cv2.INTER_NEAREST)
                    collected[timestamp].append(dict(foreground=stats(shifted[v3.interior(seg.mask)]),box=d['box'],ambient=ambient(image)))
                return guide,box,ok
            props={f['sha256']:{**detections[f['sha256']],'dets':distinct.cluster(detections[f['sha256']]['dets'])[0]} for f in frames}
            control=dict(status='retry',reason='diagnostic',trace=[])
            candidate.guided(target,frames,base,props,control,observer=measure)
            rows = [collected[float(f['timestamp'])] for f in frames]
            output[case][q['id']] = rows
            print(case,q['id'],[(r[0]['ambient']['luma'][3],r[0]['foreground']['luma'][3],r[0]['foreground']['bright_bgr']) if r else None for r in rows],flush=True)
    lab.save(here/'lighting-diagnostic.json',output)

if __name__=='__main__': run()
