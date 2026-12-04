"""Blender-only experiment: use enrolled masked RGB to flag a new local surface color."""
from collections import defaultdict
import weakref

import cv2
import numpy as np

import distinct_proposals
import improved_candidates as candidate
import replay as lab


_palettes = {}
_bins = 36
_retry = '등록 전경에서 보지 못한 색상의 무늬가 여러 장면에 보입니다. 해당 부분을 가까이 다시 촬영해 주세요.'


def interior(mask):
    mask = (mask != 0).astype(np.uint8)
    _, _, w, h = cv2.boundingRect(mask)
    radius = max(1, round(min(w, h) * .025))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1,) * 2)
    return cv2.erode(mask, kernel, borderType=cv2.BORDER_CONSTANT, borderValue=0) != 0


def chroma(hsv):
    h, s, v = cv2.split(hsv)
    # In shadows and nearly neutral pixels small RGB noise can yield any hue.
    ok = (s >= 65) & (v >= 60) & (s.astype(float) * v / 255 >= 30)
    return h.astype(int) // 5, ok


def palette(target):
    key = id(target)
    memo = _palettes.get(key)
    if memo and memo[0]() is target:
        return memo[1]
    occupied = np.zeros(_bins, bool)
    views = 0
    for ref in target.reference_images:
        inside = interior(ref.mask)
        if inside.sum() < 64:
            continue
        h, reliable = chroma(cv2.cvtColor(ref.rgb, cv2.COLOR_RGB2HSV))
        hist = np.bincount(h[inside & reliable], minlength=_bins)
        occupied |= hist >= max(5, inside.sum() * .002)
        views += 1
    # Permit modest hue changes and quantization drift across lighting/cameras.
    known = np.logical_or.reduce([np.roll(occupied, k) for k in range(-2, 3)])
    result = (known, views)
    _palettes[key] = (weakref.ref(target, lambda ref: _palettes.pop(key, None)), result)
    return result


def check(target, bgr, bbox, mask=None):
    def result(available, conflict=False, fraction=0., reason='', **kw):
        return dict(available=available, conflict=conflict, fraction=round(float(fraction), 5), reason=reason, **kw)
    known, views = palette(target)
    if views < 3 or bbox is None:
        return result(False, reason='missing_reference_or_extent')
    if mask is None:
        from foreground import segment
        seg = segment(bgr, lab.xywh(bbox))
        if not seg.valid:
            return result(False, reason='uncertain_segmentation')
        mask = seg.mask
    if mask.shape != bgr.shape[:2]:
        return result(False, reason='incompatible_mask')
    rows, cols = mask.shape
    x, y, r, b = np.rint(np.clip(bbox, 0, 1) * [cols, rows, cols, rows]).astype(int)
    clipped = np.zeros_like(mask)
    clipped[y:b, x:r] = mask[y:b, x:r]
    region = interior(clipped)
    area = int(region.sum())
    if area < 192:
        return result(False, reason='insufficient_interior')
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    if (hsv[..., 2][region] >= 60).mean() < .45:
        return result(False, reason='low_light')
    hue, reliable = chroma(hsv)
    novel = (region & reliable & ~known[hue]).astype(np.uint8)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(novel, connectivity=8)
    if len(stats) < 2:
        return result(True, reason='no_local_novel_color')
    component = int(np.argmax(stats[1:, cv2.CC_STAT_AREA])) + 1
    fraction = stats[component, cv2.CC_STAT_AREA] / area
    dominant = int(np.bincount(hue[labels == component], minlength=_bins).argmax())
    # Reject a local contradiction only. A global illuminant change is inconclusive.
    conflict = bool(.045 <= fraction <= .36)
    return result(True, conflict, fraction, 'novel_patch' if conflict else 'small_or_global_shift',
                  hue_bin=dominant)


def guided(target, frames, base, detections, control):
    times = [float(frame['timestamp']) for frame in frames]
    if any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError('Expected increasing capture timestamps')
    samples = defaultdict(list)
    def inspect(t, image, timestamp, d):
        guide, box, consistent = candidate.observe(t, image, timestamp, d)
        seg = lab.current_mask(t['state'])
        evidence = dict(available=False, conflict=False, fraction=0., reason='unmatched_extent')
        if consistent and seg.valid:
            rows, cols = image.shape[:2]
            dx, dy = t['shift']
            shifted = image
            if dx or dy:
                affine = np.float32([[1,0,dx],[0,1,dy]])
                shifted = cv2.warpAffine(image,affine,(cols,rows),flags=cv2.INTER_NEAREST)
            a, b, c, e = d['box']
            evidence = check(target, shifted, [a+dx/cols,b+dy/rows,c+dx/cols,e+dy/rows], seg.mask)
        samples[timestamp].append(evidence)
        return guide, box, consistent
    inputs, aliases = {}, {}
    for f in frames:
        key = f['sha256']
        raw = detections[key]
        kept, aliases[key] = distinct_proposals.cluster(raw['dets'])
        inputs[key] = {**raw, 'dets': kept}
    output = candidate.guided(target, frames, base, inputs, control, observer=inspect)
    conflicts = defaultdict(list)
    vetoed = set()
    for entry in output['trace']:
        entry['duplicate_proposals'] = aliases[entry['sha256']]
        for track, sample in zip(entry['tracks'], samples[float(entry['timestamp'])], strict=True):
            tid = track['track']
            track['appearance'] = sample
            if sample['conflict']:
                prior = conflicts[tid]
                if any(s != entry['sha256'] and min(abs(h-sample['hue_bin']), _bins-abs(h-sample['hue_bin'])) <= 2 for s,h in prior):
                    vetoed.add(tid)
                prior.append((entry['sha256'],sample['hue_bin']))
            if tid in vetoed:
                track.update(ready=False, direction='closer', reason=_retry)
                if entry['chosen_track'] == tid:
                    entry.update(ready=False,direction='closer',reason=_retry)
    for item in output['final_tracks']:
        if item['track'] in vetoed and item['status']=='approved':
            item.update(status='retry',reason=_retry)
    if output['status']=='approved' and output['selected_track'] in vetoed:
        output.update(status='retry',reason=_retry,selected_track=None)
    output['appearance_veto_tracks'] = sorted(vetoed)
    return output
