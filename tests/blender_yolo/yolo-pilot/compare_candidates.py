"""Score completed candidate runs using projected boxes only after inference."""
import hashlib
import json
import argparse
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNS = ("baseline", "first_yolo", "improved-v1", "improved-v2", "improved-v3", "improved-v4", "improved-v5")
SERIES = ("CokeCan","barrel","iMacPro","side-CokeCan","side-iMacPro","HeldOutCan","extra-hydrant")


def load(path):
    return json.loads(path.read_bytes())


def iou(box, reference):
    if reference is None or box is None:
        return None
    x, y = reference["x"], reference["y_top"]
    truth = [max(0,x[0]),max(0,y[0]),min(1,x[1]),min(1,y[1])]
    def area(b):
        return max(0,b[2]-b[0])*max(0,b[3]-b[1])
    common = area([max(box[0],truth[0]),max(box[1],truth[1]),
                   min(box[2],truth[2]),min(box[3],truth[3])])
    return round(common/max(1e-9,area(box)+area(truth)-common),4)


def check_case(result, control, frames, positive):
    status = result["status"]
    fallback = result.get("fallback", False)
    if status == "not_registered":
        assert not result["trace"]
        return {"status":status}
    assert [f["sha256"] for f in frames] == [f["sha256"] for f in result["trace"]]
    decision = {"status":status,"central_fallback":fallback}
    if status != "approved":
        return decision
    if fallback or result is control:
        box = control["observed_box"]
    else:
        selected = result["selected_track"]
        tracks = [t for t in result["final_tracks"] if t["track"] == selected]
        assert len(tracks) == 1 and tracks[0]["status"] == "approved"
        box = tracks[0]["box"]
    if positive:
        last = frames[-1]
        truth = next(last[k] for k in ("target_bbox","central_bbox","evaluation_bbox","target_bbox_gt") if last.get(k))
        decision["approved_box_iou"] = iou(box,truth)
    return decision


def series_rows(series, stages):
    name = f"replay-{series}.json"
    old = load(HERE/name)
    variants = {run:load(HERE/run/name) for run in stages[2:]}
    for run in variants.values():
        assert run["registration"] == old["registration"]
        assert run["predecessor_sha256"] == hashlib.sha256((HERE/name).read_bytes()).hexdigest()
    manifest = load(HERE.parent/old["manifest"])["targets"][0]
    for q in manifest["queries"]:
        qid = q["id"]
        original = old["queries"][qid]
        control = original["baseline"]
        arms = {"baseline":control,"first_yolo":original["yolo"]}
        for run in variants:
            record = variants[run]["queries"][qid]
            assert record["baseline"] == control
            arms[run] = record["yolo"]
        positive = q["label"] == "same_instance"
        clone = qid.endswith("_target_at_side") or "clone_only" in qid
        yield {"series":series,"case":qid,"positive":positive,"clone":clone,
               "decisions":{k:check_case(v,control,q["frames"],positive) for k,v in arms.items()}}


def counts(rows, run):
    tested = [r for r in rows if r["decisions"][run]["status"] != "not_registered"]
    positives = [r["decisions"][run] for r in tested if r["positive"]]
    negatives = [r["decisions"][run] for r in tested if not r["positive"]]
    approved = [d for d in positives if d["status"] == "approved"]
    return dict(planned=len(rows),tested=len(tested),positive=len(positives),approved=len(approved),
                candidate_approved=sum(not d["central_fallback"] for d in approved) if run!="baseline" else None,
                negative=len(negatives),false_accepted=sum(d["status"]=="approved" for d in negatives),
                approved_at_correct_location=sum(d["approved_box_iou"]>=.5 for d in approved))


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through",choices=RUNS[2:],default=RUNS[-1])
    args=parser.parse_args()
    stages=RUNS[:RUNS.index(args.through)+1]
    rows=[r for s in SERIES for r in series_rows(s, stages)]
    summary={bucket:{run:counts([r for r in rows if r["clone"]==clone],run) for run in stages}
             for bucket,clone in (("primary",False),("clones",True))}
    out=HERE/args.through/"comparison.json"
    out.write_text(json.dumps({"summary":summary,"rows":rows},ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(summary))
