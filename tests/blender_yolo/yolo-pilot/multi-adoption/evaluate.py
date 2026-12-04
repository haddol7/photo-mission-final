"""Paired local RGB replay. Ground truth and renderer information are not inputs to inference."""
import copy
import hashlib
import json
import platform
import statistics
import sys
import time
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
PILOT = HERE.parent
sys.path[:0] = [str(PILOT / 'v2-probe'), str(PILOT)]
import replay as lab
import appearance_shared as v5
import improved_candidates as candidate
import distinct_proposals

ARMS = ('baseline', 'central_guard', 'yolo')
MASK_KEYS = ('observed_mask_path', 'observed_mask_sha256', 'observed_mask_size',
             'observed_mask_pixels', 'observed_mask_box', 'acceptance_lane')


def read(path):
    return json.loads(path.read_bytes())


def normalized_box(seg):
    if seg is None or seg.bbox is None:
        return None
    return [float(v) for v in lab.boxed(seg.bbox)]


def evidence_mask(state, shift=(0, 0)):
    # Secondary shares the primary's prepared segmentation. The night lane can
    # have a different foreground, so record the mask of the actual winning lane.
    if getattr(state, 'channel_support', ()):
        seg = lab.current_mask(state.night)
        lane = 'night_recovery'
    else:
        seg = lab.current_mask(state)
        primary = getattr(state, 'primary', state)
        secondary = getattr(state, 'secondary', None)
        lane = 'secondary' if secondary and secondary.ready and not primary.ready else 'primary'
    if seg is None or seg.bbox is None:
        return {}
    mask = np.ascontiguousarray((seg.mask != 0).astype(np.uint8) * 255)
    height, width = mask.shape
    dx, dy = shift
    if dx or dy:
        mask = cv2.warpAffine(mask, np.float32([[1,0,-dx],[0,1,-dy]]), (width,height), flags=cv2.INTER_NEAREST)
    ok, image = cv2.imencode('.png', mask, [cv2.IMWRITE_PNG_COMPRESSION, 3])
    if not ok:
        raise RuntimeError('Could not encode segmentation mask')
    content = image.tobytes()
    digest = hashlib.sha256(content).hexdigest()
    path = HERE/'masks'/f'{digest}.png'
    if not path.exists():
        path.write_bytes(content)
    assert lab.sha(path) == digest
    x, y, w, h = cv2.boundingRect(mask)
    return dict(observed_mask_path=path.relative_to(HERE).as_posix(), observed_mask_sha256=digest,
                observed_mask_size=[width,height], observed_mask_pixels=int(cv2.countNonZero(mask)),
                observed_mask_box=[x/width, y/height, (x+w)/width, (y+h)/height], acceptance_lane=lane)


def final_evidence(result, step):
    if step:
        for k in ('observed_box', *MASK_KEYS):
            if k in step:
                result[k] = step[k]
    if result['status'] == 'approved' and 'observed_mask_path' in result:
        result['approved_mask_path'] = result['observed_mask_path']
        result['approved_mask_sha256'] = result['observed_mask_sha256']
        result['approved_mask_box'] = result['observed_mask_box']
    return result


def centered(target, frames, guard, retain_masks):
    cv2.setRNGSeed(lab.SEED)
    state = lab.capture.Verification(target)
    prior_conflicts = []
    veto = False
    trace = []
    prev = None
    for f in frames:
        rgb = lab.image_at(HERE, f)
        started = time.perf_counter()
        guide = state.observe(rgb, float(f['timestamp']))
        seg = lab.current_mask(state)
        box = normalized_box(seg)
        step = dict(**f, observed_box=box, direction=guide.direction, reason=guide.reason, ready=bool(guide.ready))
        if guard:
            # A new foreground cannot inherit evidence of a different object's
            # color conflict. Keep this appearance-only history separate from the
            # native verifier's unchanged multiview identity state.
            if box is None or prev is None or lab.iou(prev, box)<.35:
                prior_conflicts.clear()
                veto = False
            item = (v5.check(target, rgb, box, seg.mask) if box and seg.valid else
                    dict(available=False, conflict=False, fraction=0., reason='unmatched_extent'))
            if item['conflict']:
                hue = item['hue_bin']
                veto |= any(key!=f['sha256'] and min(abs(h-hue), 36-abs(h-hue))<=2 for key,h in prior_conflicts)
                prior_conflicts.append((f['sha256'], hue))
            step.update(appearance=item,appearance_veto=veto)
            if veto:
                step.update(ready=False, direction='closer', reason=v5.v3._retry)
        prev = box
        step['processing_ms'] = round(1000*(time.perf_counter()-started),3)
        if retain_masks:
            step.update(evidence_mask(state))
        trace.append(step)
    out = state.finish()
    vetoed = guard and veto and out.status=='approved'
    result = dict(status='retry' if vetoed else out.status, reason=v5.v3._retry if vetoed else out.reason,
                  native_status=out.status, trace=trace, observed_box=None, fallback=False,
                  selected_track=None, final_tracks=[], route='center_with_appearance' if guard else 'center')
    return final_evidence(result, trace[-1] if trace else None)


def via_detector(target, frames, detections, retain_masks):
    eligible = any(distinct_proposals.cluster(detections[f['sha256']]['dets'])[0] for f in frames)
    # Only an empty-proposal take may receive a baseline result, freshly executed
    # here so its cost is part of the actual fallback branch.
    control = {} if eligible else centered(target, frames, False, retain_masks)
    snapshots = []
    original = candidate.observe

    def inspect(t, rgb, stamp, d):
        guide = original(t,rgb,stamp,d)
        snapshots.append((stamp, d['box'], evidence_mask(t['state'],t['shift'])))
        return guide

    if retain_masks:
        with patch.object(candidate, 'observe', inspect):
            result = v5.guided(target,frames,HERE,detections,control)
        snapshots = iter(snapshots)
        for step in result['trace']:
            for tr in step['tracks']:
                stamp, box, evidence = next(snapshots)
                assert stamp == step['timestamp'] and tr['box'] == box
                tr.update(evidence)
        assert next(snapshots,None) is None
    else:
        result = v5.guided(target,frames,HERE,detections,control)
    assert result['fallback'] == (not eligible)
    if result['fallback']:
        for step, native in zip(result['trace'],control['trace'],strict=True):
            step.update({k:native[k] for k in ('observed_box',*MASK_KEYS) if k in native})
        return final_evidence(result, control)
    result['observed_box'] = None
    if not result['trace']:
        return result
    last = {t['track']:t for t in result['trace'][-1]['tracks']}
    for tr in result['final_tracks']:
        tr.update({k:last[tr['track']][k] for k in MASK_KEYS if k in last[tr['track']]})
    selected = last.get(result['selected_track'])
    if selected:
        result['selected_proposal_box'] = selected['box']
        final_evidence(result, selected)
    return result


def evaluate(target, frames, predictions, index):
    frame_keys = [f['sha256'] for f in frames]
    # Hash/path are solely for binding RGB/predictions and recording evidence.
    decoded = {f['sha256']:lab.image_at(HERE,f) for f in frames}
    def image_from_memory(base, f):
        assert base == HERE
        return decoded[f['sha256']]
    def run(name, masks):
        return (via_detector(target, frames, predictions, masks) if name=='yolo'
                else centered(target,frames,name=='central_guard',masks))

    order = ARMS[index%3:]+ARMS[:index%3]
    answers = {}
    with patch.object(lab, 'image_at', image_from_memory):
        # Also warm persistent segmentation/learned-feature caches on all input
        # images before profiling. This pass saves the actual evidence images.
        for name in reversed(order):
            answers[name] = run(name,True)
        for name in order:
            wall = time.perf_counter_ns()
            cpu = time.process_time_ns()
            verified = run(name,False)
            cpu_ms = (time.process_time_ns()-cpu)/1e6
            wall_ms = (time.perf_counter_ns()-wall)/1e6
            result = answers[name]
            assert result['status']==verified['status'] and result['selected_track']==verified['selected_track']
            assert [(f['direction'],f['ready'],f['reason']) for f in result['trace']]==[
                (f['direction'],f['ready'],f['reason']) for f in verified['trace']]
            for step, timed in zip(result['trace'], verified['trace'], strict=True):
                step['processing_ms'] = timed['processing_ms']
            assert [f['sha256'] for f in result['trace']]==frame_keys
            det_wall = sum(predictions[k]['ms'] for k in frame_keys) if name=='yolo' else 0
            det_cpu = sum(predictions[k]['cpu_ms'] for k in frame_keys) if name=='yolo' else 0
            result['timing'] = dict(verification_wall_ms=round(wall_ms,3), verification_process_cpu_ms=round(cpu_ms,3),
                                   detector_wall_ms=round(det_wall,3),detector_process_cpu_ms=round(det_cpu,3),
                                   serial_wall_ms=round(wall_ms+det_wall,3),serial_process_cpu_ms=round(cpu_ms+det_cpu,3),
                                   frame_count=len(frames),capture_span_s=round(frames[-1]['timestamp']-frames[0]['timestamp'],3),
                                   first_ready_at_s=next((round(f['timestamp']-frames[0]['timestamp'],3) for f in verified['trace'] if f['ready']),None),
                                   measured_order=order.index(name)+1)
    return answers


def timing_summary(rows):
    def distribution(values):
        return dict(median=round(statistics.median(values),3), p90=round(float(np.percentile(values,90)),3),
                    min=round(min(values),3),max=round(max(values),3))
    summary={}
    for name in ARMS:
        samples=[q[name]['timing'] for q in rows.values()]
        entry={key:distribution([m[key] for m in samples]) for key in
               ('verification_wall_ms','verification_process_cpu_ms','detector_wall_ms','detector_process_cpu_ms',
                'serial_wall_ms','serial_process_cpu_ms','capture_span_s')}
        entry['amortized_serial_wall_ms_per_frame']=distribution([m['serial_wall_ms']/m['frame_count'] for m in samples])
        entry['query_count']=len(samples)
        summary[name]=entry
    return summary


def main():
    (HERE/'masks').mkdir(exist_ok=True)
    manifest=HERE/'manifest.json'
    detpath=HERE/'detections.json'
    bankpath=PILOT/'bank-CokeCan.npz'
    frozen=read(PILOT/'replay-CokeCan.json')
    fixture=read(manifest)
    det=read(detpath)
    assert fixture['render_complete']
    assert det['manifests'][manifest.relative_to(lab.audit).as_posix()]==lab.sha(manifest)
    assert det['weights_sha256']=='8b3b748c1e592ddd8868022e8732fde20025197328490623cc16c6f24d0782ee'
    target=lab.capture.Target.decode(bankpath.read_bytes())
    registration=copy.deepcopy(frozen['registration'])
    assert lab.sha(bankpath)==registration['artifact_sha256']
    spec=fixture['targets'][0]
    for f,tr in zip(spec['registration'],registration['trace'],strict=True):
        assert lab.sha(HERE/f['path'])==f['sha256']==tr['sha256']
        tr['path']=f['path']
    modules=[Path(x.__file__) for x in (v5,v5.v4,v5.v3,candidate,distinct_proposals,lab)]
    fixed=read(PILOT/'improved-v5/replay-CokeCan.json')
    for path,key in zip(modules[:5],('shared_exposure_sha256','applicability_sha256','appearance_sha256',
                                     'algorithm_sha256','proposal_filter_sha256'),strict=True):
        assert lab.sha(path)==fixed[key],path
    engine=lab.engine_source_hashes(lab.root/'final_project/Edge_System')
    assert engine==frozen['engine_hashes']
    results=dict(model='CokeCan',manifest=manifest.relative_to(lab.audit).as_posix(),manifest_sha256=lab.sha(manifest),
                 bank_sha256=lab.sha(bankpath),bank_source='replay-CokeCan.json',registration=registration,
                 detections_sha256=lab.sha(detpath),weights_sha256=det['weights_sha256'],seed=lab.SEED,engine_hashes=engine,
                 code_sha256={p.name:lab.sha(p) for p in [*modules,Path(__file__)]},
                 timing_protocol=dict(environment=platform.system(),release=platform.release(),machine=platform.machine(),
                     opencv=cv2.__version__,detector=det['params'],detector_warmup_frames=len(det['warmup']),
                     note='One complete untimed evidence/cache warm-up per query per arm, then one measured replay per arm in cyclic order. Predecoded identical RGB. Masks written only outside measured pass. YOLO CPU detector is separately measured and added serially. No capture-device, network, or user timing.'),
                 queries={})
    starts=time.monotonic()
    checkpoint=HERE/'replay.inprogress'
    for i,q in enumerate(spec['queries']):
        frames=[{k:f[k] for k in ('path','sha256','timestamp')} for f in q['frames']]
        assert all(lab.sha(HERE/f['path'])==f['sha256'] for f in frames)
        answers=evaluate(target,frames,det['frames'],i)
        results['queries'][q['id']]=dict(label=q['label'],lighting=q.get('lighting'),**answers)
        lab.save(checkpoint,results)
        print(q['id'],{k:v['status'] for k,v in answers.items()},round(time.monotonic()-starts,1),flush=True)
    results['timing_summary']=timing_summary(results['queries'])
    lab.save(checkpoint,results)
    checkpoint.replace(HERE/'replay.json')


if __name__=='__main__':main()
