"""Offline, candidate-associated verification on real RGB. No scene metadata is consumed."""
import time

import cv2
import numpy as np

import replay as lab


def aimed(box):
    return box[0] <= .5 <= box[2] and box[1] <= .5 <= box[3]


def thumbnail(image, box):
    rows, cols = image.shape[:2]
    x, y, r, b = np.rint(np.clip(box, 0, 1) * np.array([cols, rows, cols, rows])).astype(int)
    patch = image[y:b, x:r]
    if not patch.size:
        return None
    return cv2.resize(cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY), (24, 24), interpolation=cv2.INTER_AREA)


def resembles(a, b):
    if a is None or b is None or min(float(a.std()), float(b.std())) < 4:
        return False
    return float(cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)[0, 0]) >= .65


def continuation(boxes, patches, prior):
    # Class confidence can fluctuate as the viewpoint changes. Only allow a class
    # switch with strong spatial overlap and positive, independently measured RGB correlation.
    links = []
    for i, d in enumerate(boxes):
        for tid, t in prior.items():
            overlap = lab.iou(d['box'], t['box'])
            if overlap >= .35 and (d['cls'] == t['cls'] or
                    (overlap >= .55 and resembles(patches[i], t['patch']))):
                links.append((i, tid))
    # Crossings, ambiguous assignments, and detection gaps initiate independent banks.
    return {i: tid for i, tid in links if sum(j == i for j, _ in links) == 1
            and sum(k == tid for _, k in links) == 1}


def new_track(target, detection, image):
    rows, cols = image.shape[:2]
    x, y, r, b = detection['box']
    # An aimed object already lies in the verifier's default capture area. For a
    # peripheral object, translate the whole RGB once per track. Never track-center
    # each frame or resize the crop, which can manufacture apparent motion.
    shift = (0, 0) if aimed(detection['box']) else (round(cols * (.5 - (x+r)/2)),
                                                    round(rows * (.5 - (y+b)/2)))
    return dict(state=lab.capture.Verification(target), count=0, aimed_count=0, shift=shift)


def observe(t, image, timestamp, d):
    rows, cols = image.shape[:2]
    dx, dy = t['shift']
    centered = image
    if dx or dy:
        affine = np.float32([[1, 0, dx], [0, 1, dy]])
        centered = cv2.warpAffine(image, affine, (cols, rows), flags=cv2.INTER_NEAREST,
                                  borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))
    guide = t['state'].observe(centered, timestamp)
    seg = lab.current_mask(t['state'])
    box = None
    if seg is not None and seg.bbox is not None:
        x, y, w, h = seg.bbox
        box = [float(x-dx/cols), float(y-dy/rows), float(x+w-dx/cols), float(y+h-dy/rows)]
    # The detector box, independent object-mask extent and identity evidence must
    # refer to the same region. A mismatch invalidates the entire current bank.
    consistent = box is not None and lab.iou(d['box'], box) >= .30
    if consistent:
        t['count'] += 1
        if aimed(d['box']):
            t['aimed_count'] += 1
    return guide, box, consistent


def guided(target, frames, base, detections, control, *, observer=None):
    observe_candidate = observer or observe
    cv2.setRNGSeed(lab.SEED)
    previous = {}
    uid = 0
    trace = []
    any_box = False
    for frame in frames:
        started = time.perf_counter()
        rgb = lab.image_at(base, frame)
        props = detections[frame['sha256']]
        boxes, _ = lab.tracked_candidates(props['dets'], {})
        any_box |= bool(boxes)
        patches = [thumbnail(rgb, d['box']) for d in boxes]
        matches = continuation(boxes, patches, previous)
        report = []
        updated = {}
        for i, d in enumerate(boxes):
            tid = matches.get(i)
            if tid is None:
                uid += 1
                tid = uid
                t = new_track(target, d, rgb)
            else:
                t = previous[tid]
            guide, box, consistent = observe_candidate(t, rgb, float(frame['timestamp']), d)
            t.update(box=d['box'], cls=d['cls'], patch=patches[i])
            if consistent:
                updated[tid] = t
            aimed_now = aimed(d['box'])
            aligned = aimed_now and t['aimed_count'] >= 2
            visual = bool(guide.ready and consistent)
            direction, reason = guide.direction, guide.reason
            if visual and not aligned:
                direction = 'closer'
                reason = '등록 모습과 닮은 후보입니다. 해당 물체를 가운데에 두고 고유한 무늬를 가까이 촬영해 주세요.'
            report.append(dict(track=tid, cls=d['cls'], box=d['box'], conf=d['conf'],
                               observed_box=box, count=t['count'], consistent=consistent,
                               aimed=aimed_now, aimed_count=t['aimed_count'], shift_px=list(t['shift']),
                               visual_ready=visual, ready=visual and aligned,
                               direction=direction, reason=reason))
        previous = updated
        ready = [r for r in report if r['ready']]
        visual = [r for r in report if r['visual_ready']]
        chosen = ready[0] if len(ready) == len(visual) == 1 else None
        hint = chosen or (visual[0] if len(visual) == 1 else
                          (report[0] if len(report) == 1 and report[0]['consistent'] else None))
        trace.append(dict(path=frame['path'],sha256=frame['sha256'],timestamp=frame['timestamp'],
                          tracks=report,chosen_track=hint['track'] if hint else None,ready=bool(chosen),
                          direction=hint['direction'] if hint else 'closer',
                          reason=hint['reason'] if hint else '후보가 겹치거나 불명확합니다. 한 물체에 가까이 이동해 주세요.',
                          detector_ms=props['ms'],processing_ms=round(props['ms']+(time.perf_counter()-started)*1000,3)))

    decisions = []
    for tid, t in previous.items():
        result = t['state'].finish()
        r = next(x for x in trace[-1]['tracks'] if x['track'] == tid)
        status = result.status
        if status == 'approved' and not r['ready']:
            status = 'retry'
        decisions.append(dict(track=tid,count=t['count'],cls=t['cls'],box=t['box'],observed_box=r['observed_box'],
                              visual_status=result.status,status=status,reason=r['reason'] if status!=result.status else result.reason))
    candidates = [d for d in decisions if d['visual_status'] in ('approved', 'review')]
    selected = None
    if not any_box:
        status = control['status']
        reason = '후보가 없어 기존 중앙 인증기를 적용했습니다. ' + control['reason']
        for entry, prior in zip(trace, control['trace'], strict=True):
            entry.update(direction=prior['direction'],reason='중앙 대체: '+prior['reason'],ready=prior['ready'],
                         processing_ms=round(entry['processing_ms']+prior['processing_ms'],3))
    elif len(candidates) == 1 and candidates[0]['status'] == 'approved':
        selected = candidates[0]['track']
        status, reason = 'approved', candidates[0]['reason']
    elif len(decisions) == 1:
        status, reason = decisions[0]['status'], decisions[0]['reason']
    else:
        status, reason = 'retry', '후보가 둘 이상이거나 연속 근거가 부족합니다. 한 물체의 다른 각도를 가까이 촬영해 주세요.'
    return dict(status=status,reason=reason,trace=trace,final_tracks=decisions,selected_track=selected,
                fallback=not any_box,route='central_fallback' if not any_box else 'candidate')
