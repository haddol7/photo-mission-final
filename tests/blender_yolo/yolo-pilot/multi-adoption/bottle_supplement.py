"""Check whether the isolated bottle is enrollable, then compare the pre-specified takes."""
import json
from pathlib import Path

import evaluate
import replay as lab


OUT=Path(__file__).resolve().parent
PLANNED=("two_left_day","two_right_day","absent_two_day","absent_three_night","mixed_center_day")


def main():
    source=OUT/"clean-host"/"manifest.json"
    spec=json.loads(source.read_bytes())
    host=spec["targets"][0]
    for f in host["registration"]:
        assert lab.sha(source.parent/f["path"])==f["sha256"]
    bank,reg=lab.enroll(lab.capture,host,source.parent,spec["registration_roi"],lab.SEED)
    lab.same_trace(host["registration"],reg["trace"])
    result=dict(model=host["id"],manifest=source.relative_to(lab.audit).as_posix(),
                manifest_sha256=lab.sha(source),registration=reg,planned_query_ids=PLANNED,queries={})
    print(host["id"],reg["status"],reg["reason"],flush=True)
    if bank:
        (OUT/"masks").mkdir(exist_ok=True)
        fixture=OUT/"manifest.json"
        scenes=json.loads(fixture.read_bytes())["targets"][0]["queries"]
        pred=OUT/"detections.json"
        detections=json.loads(pred.read_bytes())["frames"]
        result.update(scene_manifest=fixture.relative_to(lab.audit).as_posix(),scene_manifest_sha256=lab.sha(fixture),detections_sha256=lab.sha(pred))
        for i,qid in enumerate(PLANNED):
            scene=next(s for s in scenes if s["id"]==qid)
            frames=[{k:f[k] for k in ("path","timestamp","sha256")} for f in scene["frames"]]
            assert all(lab.sha(OUT/f["path"])==f["sha256"] for f in frames)
            actual=any(a["id"]=="glass" for a in scene["frames"][0]["instances"])
            answers=evaluate.evaluate(bank,frames,detections,i)
            result["queries"][qid]=dict(target_id="glass" if actual else None,
                                        label="same_instance" if actual else "target_absent",**answers)
            print(qid,{k:v["status"] for k,v in answers.items()},flush=True)
    lab.save(OUT/"bottle-supplement.json",result)


if __name__=="__main__":
    main()
