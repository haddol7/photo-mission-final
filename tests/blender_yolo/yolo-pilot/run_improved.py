"""Replay one frozen set. No renderer metadata or evaluation labels enter guided()."""
import argparse
import json
import sys
from pathlib import Path

import replay as lab


SERIES = ("CokeCan", "barrel", "side-CokeCan", "HeldOutCan",
          "extra-hydrant", "iMacPro", "side-iMacPro")


def load(path):
    return json.loads(path.read_bytes())


def bank_for(registration, manifest, spec, base, output):
    if registration["status"] != "registered":
        return None
    expected = registration["artifact_sha256"]
    for path in (*lab.here.glob("bank-*.npz"), *output.glob("bank-*.npz")):
        if lab.sha(path) == expected:
            return lab.capture.Target.decode(path.read_bytes())
    target, current = lab.enroll(lab.capture, spec, base, manifest["registration_roi"], lab.SEED)
    if not target or current["artifact_sha256"] != expected:
        raise ValueError("Re-enrollment did not reproduce the frozen artifact")
    payload = target.encode()
    path = output / f"bank-{expected}.npz"
    path.write_bytes(payload)
    if lab.sha(path) != expected:
        raise ValueError("Re-encoded registration differs from the original")
    return target


def run(name, output, bank_only=False, mode="tracking"):
    previous_path = lab.here / f"replay-{name}.json"
    previous = load(previous_path)
    manifest_path = lab.audit / previous["manifest"]
    if lab.sha(manifest_path) != previous["manifest_sha256"]:
        raise ValueError(f"Fixture changed: {name}")
    manifest = load(manifest_path)
    spec = manifest["targets"][0]
    base = manifest_path.parent
    for frame in spec["registration"]:
        assert lab.sha(base / frame["path"]) == frame["sha256"]
    bank = bank_for(previous["registration"], manifest, spec, base, output)
    if bank_only:
        print(name, previous["registration"]["status"], flush=True)
        return
    if mode in ("shared", "applicable", "appearance"):
        sys.path.insert(0, str(lab.here/"v2-probe"))
    if mode == "shared":
        from appearance_shared import guided
    elif mode == "applicable":
        from appearance_applicable import guided
    elif mode == "appearance":
        from appearance_conflict import guided
    elif mode == "deduplicate":
        from distinct_proposals import guided
    else:
        from improved_candidates import guided

    detector_name = ("side-detections.json" if name.startswith("side-") else
                     "extra-detections.json" if name == "extra-hydrant" else "detections-v2.json")
    detector_file = lab.here / detector_name
    assert lab.sha(detector_file) == previous["detections_sha256"]
    detections = load(detector_file)["frames"]
    result = {k: previous[k] for k in ("model","manifest","manifest_sha256","registration","detections_sha256")}
    result.update(seed=lab.SEED, predecessor_sha256=lab.sha(previous_path),
                  algorithm_sha256=lab.sha(lab.here / "improved_candidates.py"),
                  engine_hashes=lab.engine_source_hashes(lab.root/"final_project/Edge_System"),
                  queries={})
    if mode != "tracking":
        result["proposal_filter_sha256"] = lab.sha(lab.here/"distinct_proposals.py")
    if mode in ("appearance","applicable","shared"):
        result["appearance_sha256"] = lab.sha(lab.here/"v2-probe/appearance_conflict.py")
        result["parent_v2_sha256"] = lab.sha(lab.here/"improved-v2"/previous_path.name)
    if mode in ("applicable","shared"):
        result["applicability_sha256"] = lab.sha(lab.here/"v2-probe/appearance_applicable.py")
        result["parent_v3_sha256"] = lab.sha(lab.here/"improved-v3"/previous_path.name)
    if mode == "shared":
        result["shared_exposure_sha256"] = lab.sha(lab.here/"v2-probe/appearance_shared.py")
        result["parent_v4_sha256"] = lab.sha(lab.here/"improved-v4"/previous_path.name)
    if previous.get("engine_hashes") and result["engine_hashes"] != previous["engine_hashes"]:
        raise ValueError("The identity engine differs from the frozen control")
    for query in spec["queries"]:
        old = previous["queries"][query["id"]]
        control = old["baseline"]
        frames = [{k: f[k] for k in ("path","sha256","timestamp")} for f in query["frames"]]
        for frame in frames:
            assert lab.sha(base / frame["path"]) == frame["sha256"]
        if bank is None:
            current = dict(status="not_registered",reason=previous["registration"]["reason"],trace=[])
        else:
            assert [f["sha256"] for f in frames] == [f["sha256"] for f in control["trace"]]
            has_proposal = any(lab.tracked_candidates(detections[f["sha256"]]["dets"], {})[0] for f in frames)
            current = guided(bank, frames, base, detections, {} if has_proposal else control)
            if has_proposal and current.get("fallback"):
                raise ValueError("Unexpected central replacement on an eligible proposal")
            assert [f["sha256"] for f in frames] == [f["sha256"] for f in current["trace"]]
        result["queries"][query["id"]] = {**old, "yolo":current}
        print(name,query["id"],old["yolo"]["status"],current["status"],flush=True)
    lab.save(output/f"replay-{name}.json",result)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="improved-v1")
    parser.add_argument("--bank-only",action="store_true")
    mode = parser.add_mutually_exclusive_group()
    for name in ("deduplicate","appearance","applicable","shared"):
        mode.add_argument("--"+name,dest="mode",action="store_const",const=name)
    parser.set_defaults(mode="tracking")
    parser.add_argument("series", choices=SERIES, nargs="+")
    args=parser.parse_args()
    output=lab.here/args.output
    output.mkdir(exist_ok=True)
    for series in args.series:
        run(series,output,args.bank_only,args.mode)
