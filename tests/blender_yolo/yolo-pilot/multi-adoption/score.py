"""Score frozen replay decisions using visible-instance masks only after inference."""
from collections import Counter
import hashlib
import json
from pathlib import Path
from statistics import median


HERE = Path(__file__).resolve().parent
MIN_PIXELS = 64
MIN_IOU = .5


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def iou(a, b):
    if a is None or b is None:
        return 0.
    def area(box):
        return max(0., box[2]-box[0]) * max(0., box[3]-box[1])
    joint = area((max(a[0],b[0]),max(a[1],b[1]),min(a[2],b[2]),min(a[3],b[3])))
    return joint / max(1e-12, area(a) + area(b) - joint)


def assignment(instances, dets, indices, by_class=False):
    # State is a bit mask of matched ground-truth instances. Each detection is
    # visited exactly once, so the same box cannot count for two adjacent bottles.
    states = {0:(0., ())}
    for di in indices:
        det = dets[di]
        pairs = []
        for gi, obj in enumerate(instances):
            if by_class and det["cls"] != obj["coco"]:
                continue
            overlap = iou(obj["box"], det["box"])
            if overlap >= MIN_IOU:
                pairs.append((gi, overlap))
        after = dict(states)
        for used, (total, matches) in states.items():
            for gi, overlap in pairs:
                if used & (1 << gi):
                    continue
                mask = used | (1 << gi)
                if mask not in after or total + overlap > after[mask][0]:
                    after[mask] = (total+overlap, matches+((gi,di,overlap),))
        states = after
    best = max(states, key=lambda mask:(mask.bit_count(),states[mask][0]))
    return [dict(instance_id=instances[g]["id"], detection_index=d, iou=round(score,4))
            for g,d,score in states[best][1]]


def score_frame(frame, raw, recorded, target):
    objects = []
    for instance in frame["instances"]:
        box, pixels = instance["visible_box"], instance["visible_pixels"]
        objects.append(dict(id=instance["id"], coco=instance["coco"], box=box,
                            visible_pixels=pixels, visible_fraction=instance.get("visibility_fraction"),
                            eligible=box is not None and pixels>=MIN_PIXELS))
    assert len(objects)==len({o["id"] for o in objects})
    eligible = [o for o in objects if o["eligible"]]
    considered = []
    for t in recorded["tracks"]:
        di = next(i for i,d in enumerate(raw) if i not in considered and d["cls"]==t["cls"] and
                  d["box"]==t["box"] and d["conf"]==t["conf"])
        considered.append(di)
    assert len(considered)<=3
    all_indices=list(range(len(raw)))
    matches=assignment(eligible,raw,all_indices)
    class_matches=assignment([o for o in eligible if o["coco"]],raw,all_indices,True)
    policy_matches=assignment(eligible,raw,considered)
    unmatched = [i for i in all_indices if i not in {m["detection_index"] for m in matches}]
    return dict(sha256=frame["sha256"],objects=objects,matches=matches,class_matches=class_matches,
                unmatched_detection_indices=unmatched,policy_matches=policy_matches,
                considered_detection_indices=considered, target_id=target)


def closest(box, frame):
    scores = sorted(((iou(box,o["box"]),o["id"]) for o in frame["objects"] if o["eligible"]),reverse=True)
    if not scores or scores[0][0] < MIN_IOU:
        return None
    if len(scores)>1 and scores[1][0]>=MIN_IOU and abs(scores[0][0]-scores[1][0])<.05:
        return None
    return scores[0][1]


def evaluate_decision(result, frames, target, center, yolo):
    correct_cues = wrong_cues = unmapped_cues = 0
    for step, frame in zip(result["trace"],frames,strict=True):
        assert frame["sha256"]==step["sha256"]
        chosen=next((t for t in step.get("tracks",[]) if t["track"]==step.get("chosen_track")),None)
        if (chosen and chosen.get("visual_ready") and not chosen["aimed"]
                and step["direction"]=="closer" and "가운데" in step["reason"]):
            proposed = closest(chosen["box"],frame)
            if proposed is None:
                unmapped_cues+=1
            elif proposed==target:
                correct_cues+=1
            else:
                wrong_cues+=1
    approved=result["status"]=="approved"
    box=None
    observed=None
    if approved:
        if yolo and not result["fallback"]:
            selected=next(t for t in result["final_tracks"] if t["track"]==result["selected_track"])
            assert selected["status"]=="approved"
            box=selected["box"]
        else:
            box=result.get("observed_box") or center["observed_box"]
        observed=result.get("approved_mask_box")
    last=frames[-1]
    target_box=next((o["box"] for o in last["objects"] if o["id"]==target and o["eligible"]),None)
    actual=closest(box,last) if approved else None
    foreground=closest(observed,last) if approved else None
    correct=(actual==target and foreground==target and target is not None) if approved else None
    wrong=approved and (target is None or any(obj!=target for obj in (actual,foreground) if obj is not None))
    return dict(status=result["status"],route=("central_fallback" if result.get("fallback") else
                "candidate" if yolo else "center"),approved_instance_id=actual,approved_target=correct,
                selected_box=box,selected_target_iou=round(iou(box,target_box),4) if box and target_box else None,
                approved_foreground_id=foreground,physical_false_accept=wrong,
                unattributed_approval=approved and (actual is None or foreground is None),
                correct_guidance_frames=correct_cues,wrong_guidance_frames=wrong_cues,
                unattributed_guidance_frames=unmapped_cues)


def summarize_frames(frames):
    totals=Counter()
    for f in frames:
        obj=[o for o in f["objects"] if o["eligible"]]
        ids={o["id"] for o in obj}
        bottles={o["id"] for o in obj if o["coco"]=="bottle"}
        located={m["instance_id"] for m in f["matches"]}
        named={m["instance_id"] for m in f["class_matches"]}
        policy={m["instance_id"] for m in f["policy_matches"]}
        totals.update(frames=1,visible=len(obj),excluded=len(f["objects"])-len(obj),
                      localized=len(located),classifiable=sum(bool(o["coco"]) for o in obj),
                      classified=len(named),policy_localized=len(policy),
                      unassigned_detections=len(f["unmatched_detection_indices"]))
        if len(ids)>=2:
            totals.update(multi_frames=1,at_least_two=len(located)>=2,all_visible=located==ids,
                          policy_at_least_two=len(policy)>=2,policy_all_visible=policy==ids)
        if len(bottles)>=2:
            totals.update(multi_bottle_frames=1,all_bottles_located=bottles<=located,
                          all_bottles_named=bottles<=named,at_least_two_bottles_named=len(bottles&named)>=2)
        if len(bottles)>=3:
            totals.update(three_bottle_frames=1,all_three_named=bottles<=named)
        if f["target_id"] is not None and f["target_id"] in ids:
            totals.update(target_visible_frames=1,target_located=f["target_id"] in located,
                          target_in_policy=f["target_id"] in policy)
    return dict(totals)


def compare_correctness(queries, other_arm):
    gained, lost = [], []
    for qid,q in queries.items():
        if q["target_id"] is None:
            continue
        previous=q["decisions"][other_arm]["approved_target"] is True
        yolo=q["decisions"]["yolo"]["approved_target"] is True
        if yolo and not previous:
            gained.append(qid)
        elif previous and not yolo:
            lost.append(qid)
    return dict(new_correct_approvals=gained,lost_correct_approvals=lost)


def summarize_instances(frames):
    counts = {}
    for frame in frames:
        located = {m['instance_id'] for m in frame['matches']}
        named = {m['instance_id'] for m in frame['class_matches']}
        selected = {m['instance_id'] for m in frame['policy_matches']}
        for obj in frame['objects']:
            if obj['eligible']:
                key = obj['id']
                counts.setdefault(key, Counter()).update(
                    visible=1, localized=key in located, in_policy=key in selected,
                    classifiable=bool(obj['coco']), classified=key in named)
    return counts


def summarize_queries(queries, arm):
    total=Counter()
    for q in queries:
        d=q["decisions"][arm]
        present=q["target_id"] is not None
        total.update(sequences=1,positive=present,negative=not present,approved=d["status"]=="approved",
                     correct_approvals=d["approved_target"] is True,false_approvals=d["physical_false_accept"],
                     negative_approvals=not present and d["status"]=="approved",
                     wrong_object_in_positive=present and d["physical_false_accept"],
                     unresolved_positive=present and d["status"]!="approved",
                     fallback_approvals=d["route"]=="central_fallback" and d["status"]=="approved",
                     correct_cue_sequences=d["correct_guidance_frames"]>0,
                     wrong_cue_sequences=d["wrong_guidance_frames"]>0,
                     unattributed_approvals=d["unattributed_approval"])
    return dict(total)


def main():
    manifest=read(HERE/"manifest.json")
    detector=read(HERE/"detections.json")
    replay=read(HERE/"replay.json")
    assert replay["manifest_sha256"]==sha(HERE/"manifest.json")
    assert replay["detections_sha256"]==sha(HERE/"detections.json")
    rows={}
    times={}
    for q in manifest["targets"][0]["queries"]:
        key=q["id"]
        raw=replay["queries"][key]
        target=q["target_id"]
        assert (target is not None)==(q["label"]=="same_instance")
        frames=[score_frame(f,detector["frames"][f["sha256"]]["dets"],t,target)
                for f,t in zip(q["frames"],raw["yolo"]["trace"],strict=True)]
        arms={k:v for k,v in raw.items() if isinstance(v,dict) and "status" in v and "trace" in v}
        decisions={k:evaluate_decision(v,frames,target,raw["baseline"],k=="yolo") for k,v in arms.items()}
        for arm,result in arms.items():
            timing=result["timing"]
            times.setdefault(arm,[]).append(timing["serial_wall_ms"]/timing["frame_count"])
        rows[key]=dict(target_id=target,lighting=q["lighting"],scene_kind=q["scene_kind"],
                       frames=frames,decisions=decisions,localization=summarize_frames(frames))
    assert len(rows)==len(replay["queries"])
    all_frames=[f for q in rows.values() for f in q["frames"]]
    totals=summarize_frames(all_frames)
    summary={arm:summarize_queries(rows.values(),arm) for arm in decisions}
    latency={arm:dict(sequence_median_ms_per_frame=round(median(samples),1),
                      min_ms_per_frame=round(min(samples),1),max_ms_per_frame=round(max(samples),1))
             for arm,samples in times.items()}
    lighting={light:summarize_frames([f for q in rows.values() if q["lighting"]==light for f in q["frames"]])
              for light in sorted({q["lighting"] for q in rows.values()})}
    paired={name:compare_correctness(rows,name) for name in decisions if name!="yolo"}
    output=dict(protocol_sha256=sha(HERE/"PROTOCOL.md"),manifest_sha256=replay["manifest_sha256"],
                replay_sha256=sha(HERE/"replay.json"),visible_pixel_min=MIN_PIXELS,iou_min=MIN_IOU,
                localization=totals,by_lighting=lighting,by_instance=summarize_instances(all_frames),authentication=summary,
                paired_changes=paired,latency=latency,queries=rows)
    (HERE/"score.json").write_text(json.dumps(output,indent=1,ensure_ascii=False)+"\n",encoding="utf8")
    print(json.dumps({"localization":totals,"authentication":summary,"latency":latency}))


if __name__=="__main__":
    main()
