"""V5: estimate exposure from the enrolled and observed surfaces' shared colors."""
import weakref
import numpy as np
import cv2

import appearance_conflict as v3
import appearance_applicable as v4
import distinct_proposals
import improved_candidates as candidate
import replay as lab


_ranges = {}


def shared_y90(bgr, mask, known):
    inside = v3.interior(mask)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    hue, _ = v3.chroma(hsv)
    # Estimate exposure on the shared appearance. An entirely novel saturated
    # patch must not determine whether the lighting is comparable.
    shared = inside & ((hsv[...,1] < 65) | known[hue])
    share = shared.sum() / max(1, inside.sum())
    return (v4.bright_luminance(bgr, shared) if share >= .40 else None), float(share)


def reference_range(target):
    key = id(target)
    memo = _ranges.get(key)
    if memo and memo[0]() is target:
        return memo[1]
    known, _ = v3.palette(target)
    values = [shared_y90(ref.rgb[...,::-1],ref.mask,known)[0] for ref in target.reference_images]
    values = [x for x in values if x is not None and x>0]
    result = (min(values),max(values)) if len(values)>=3 else None
    _ranges[key] = (weakref.ref(target, lambda ref: _ranges.pop(key,None)),result)
    return result


def check(target,bgr,bbox,mask=None):
    if mask is None:
        from foreground import segment
        seg = segment(bgr,lab.xywh(bbox))
        if not seg.valid:
            return dict(available=False,conflict=False,fraction=0.,reason='uncertain_segmentation')
        mask=seg.mask
    known,_ = v3.palette(target)
    reference = reference_range(target)
    lum,share = shared_y90(bgr,mask,known)
    if not reference or lum is None or lum <= 0:
        return dict(available=False,conflict=False,fraction=0.,reason='insufficient_shared_exposure_reference',shared_fraction=round(share,5))
    delta_ev = float(np.log2(lum/np.clip(lum,*reference)))
    metrics = dict(query_y90_linear=round(lum,5),bank_y90_linear=[round(v,5) for v in reference],
                   signed_ev_outside=round(delta_ev,4),shared_fraction=round(share,5))
    if abs(delta_ev)>.5:
        return dict(available=False,conflict=False,fraction=0.,reason='incomparable_foreground_exposure',**metrics)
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
