"""Simulation v4. Abstain from the color veto under incomparable exposure."""
import weakref
import numpy as np
import cv2

import appearance_conflict as v3
import distinct_proposals
import improved_candidates as candidate
import replay as lab


# Linearized sRGB relative luminance, BGR order. Assumes ordinary sRGB rendering.
_s = np.arange(256, dtype=np.float64) / 255.
_linear = np.where(_s <= .04045, _s/12.92, ((_s+.055)/1.055)**2.4)
_weights = np.array([.0722,.7152,.2126])
_enrollment = {}


def bright_luminance(bgr, inside):
    if np.count_nonzero(inside)<192:
        return None
    # A high percentile of the visible surface reduces the influence of deep
    # shadows and isolated specular highlights, but is not a lux measurement.
    return float(np.percentile(_linear[bgr[inside]] @ _weights, 90))


def reference_range(target):
    key = id(target)
    memo = _enrollment.get(key)
    if memo and memo[0]() is target:
        return memo[1]
    values = [bright_luminance(ref.rgb[...,::-1], v3.interior(ref.mask)) for ref in target.reference_images]
    values = [x for x in values if x is not None and x>0]
    result = (min(values),max(values)) if len(values)>=3 else None
    _enrollment[key] = (weakref.ref(target, lambda ref: _enrollment.pop(key,None)),result)
    return result


def check(target,bgr,bbox,mask=None):
    if mask is None:
        from foreground import segment
        seg = segment(bgr,lab.xywh(bbox))
        if not seg.valid:
            return dict(available=False,conflict=False,fraction=0.,reason='uncertain_segmentation')
        mask=seg.mask
    reference = reference_range(target)
    lum = bright_luminance(bgr, v3.interior(mask))
    if not reference or lum is None or lum <= 0:
        return dict(available=False,conflict=False,fraction=0.,reason='missing_exposure_reference')
    near = np.clip(lum, *reference)
    delta_ev = float(np.log2(lum / near))
    metrics = dict(query_y90_linear=round(lum,5), bank_y90_linear=[round(v,5) for v in reference],
                   signed_ev_outside=round(delta_ev,4))
    # A half-stop relative to the nearest enrolled endpoint is a conservative
    # applicability policy. No simulated time-of-day or known surface ID is read.
    if abs(delta_ev) > .5:
        return dict(available=False,conflict=False,fraction=0., reason='incomparable_foreground_exposure',**metrics)
    return {**v3.check(target,bgr,bbox,mask),**metrics}


def guided(target,frames,base,detections,control):
    # Use the v2 observer hook and evaluate the color signal on the exact frame
    # and mask consumed by the candidate's identity track.
    samples = iter(frames)
    evidence = []
    def observe(t,image,timestamp,d):
        guide, box, ok = candidate.observe(t,image,timestamp,d)
        seg = lab.current_mask(t['state'])
        item = dict(available=False,conflict=False,fraction=0.,reason='unmatched_extent')
        if ok and seg.valid:
            rows,cols=image.shape[:2]
            dx,dy=t['shift']
            shifted=image
            if dx or dy:
                shifted=cv2.warpAffine(image,np.float32([[1,0,dx],[0,1,dy]]),(cols,rows),flags=cv2.INTER_NEAREST)
            a,b,c,e=d['box']
            item=check(target,shifted,[a+dx/cols,b+dy/rows,c+dx/cols,e+dy/rows],seg.mask)
        evidence.append((timestamp,item))
        return guide,box,ok
    inputs,aliases={},{}
    for f in frames:
        key=f['sha256']
        raw=detections[key]
        kept,aliases[key]=distinct_proposals.cluster(raw['dets'])
        inputs[key]={**raw,'dets':kept}
    result=candidate.guided(target,frames,base,inputs,control,observer=observe)
    ev=iter(evidence)
    history={}
    veto=set()
    for entry in result['trace']:
        if next(samples)['sha256']!=entry['sha256']:
            raise ValueError('Unexpected frame order')
        entry['duplicate_proposals']=aliases[entry['sha256']]
        for track in entry['tracks']:
            timestamp,item=next(ev)
            if timestamp!=float(entry['timestamp']):
                raise ValueError('Unexpected observation order')
            tid=track['track']
            track['appearance']=item
            if item['conflict']:
                prior=history.setdefault(tid,[])
                hue=item['hue_bin']
                if any(key!=entry['sha256'] and min(abs(h-hue),36-abs(h-hue))<=2 for key,h in prior):
                    veto.add(tid)
                prior.append((entry['sha256'],hue))
            if tid in veto:
                track.update(ready=False,direction='closer',reason=v3._retry)
                if entry['chosen_track']==tid:
                    entry.update(ready=False,direction='closer',reason=v3._retry)
    if next(ev,None) is not None:
        raise ValueError('Unattached appearance observation')
    for t in result['final_tracks']:
        if t['track'] in veto and t['status']=='approved':
            t.update(status='retry',reason=v3._retry)
    if result['status']=='approved' and result['selected_track'] in veto:
        result.update(status='retry',reason=v3._retry,selected_track=None)
    result['appearance_veto_tracks']=sorted(veto)
    return result
