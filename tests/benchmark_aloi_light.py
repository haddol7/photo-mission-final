"""Verify the Edge on real illumination changes in the official quarter-resolution ALOI-ILL archive."""

import argparse
import hashlib
import json
import re
import sys
import tarfile
import time
from collections import Counter
from pathlib import Path

import cv2
import numpy as np


CONDITIONS = {
    "single_lamp": ((1, 1), (2, 1), (3, 1), (4, 1), (5, 1)),
    "oblique_lamps": ((6, 2), (7, 2), (6, 3), (7, 3)),
}
REGISTER_CONDITIONS = ((8, 1), (6, 1), (8, 2))


def group_images(archive):
    selected = {condition for group in CONDITIONS.values() for condition in group}
    selected.update(REGISTER_CONDITIONS)
    groups = {}
    total = 0
    for entry in archive:
        match = re.fullmatch(r"grey4/\d+/(\d+)_l([1-8])c([1-3])\.png", entry.name)
        if not entry.isfile() or not match:
            continue
        total += 1
        identity, light, camera = map(int, match.groups())
        if identity % 5 == 0 and (light, camera) in selected:
            with archive.extractfile(entry) as image:
                groups.setdefault(identity, {})[light, camera] = cv2.imdecode(
                    np.frombuffer(image.read(), np.uint8), cv2.IMREAD_GRAYSCALE,
                )
    if len(groups) != 200 or any(set(group) != selected for group in groups.values()):
        raise ValueError("Incomplete ALOI-ILL 200-object sample")
    return total, groups


def clip_for(reference):
    mask = (reference > 15).astype(np.uint8)
    x, y, width, height = cv2.boundingRect(mask)
    if width < 12 or height < 12:
        return np.s_[:, :]
    pad = max(2, round(max(width, height) * 0.05))
    return np.s_[max(0, y-pad):y+height+pad, max(0, x-pad):x+width+pad]


def scene(gray, clip, dx=0):
    roi = gray[clip]
    h, w = roi.shape
    zoom = 180 / max(h, w)
    patch = cv2.resize(roi, (round(w * zoom), round(h * zoom)), interpolation=cv2.INTER_CUBIC)
    output = np.full((310, 350), 95, dtype=np.uint8)
    y, x = (output.shape[0] - patch.shape[0]) // 2, (output.shape[1] - patch.shape[1]) // 2 + dx
    crop = output[y:y+patch.shape[0], x:x+patch.shape[1]]
    np.copyto(crop, patch, where=patch > 9)
    return cv2.cvtColor(output, cv2.COLOR_GRAY2BGR)


def run(groups, capture):
    counts = {scenario: Counter() for scenario in CONDITIONS}
    rows = []
    for identity, stack in sorted(groups.items()):
        clip = clip_for(stack[8, 1])
        registration = capture.Registration()
        for i, condition in enumerate(REGISTER_CONDITIONS):
            guide = registration.observe(scene(stack[condition], clip, -25 if i else 0), i * 0.4)
            if guide.ready:
                break
        enrolled = registration.finish()
        row = {"target": identity, "registration": enrolled.status, "registration_last_guide": guide.reason, "verdicts": {}}
        rows.append(row)
        for name, conditions in CONDITIONS.items():
            if enrolled.target is None:
                counts[name]["not_registered"] += 1
                continue
            state = capture.Verification(capture.Target.decode(enrolled.target))
            for i, condition in enumerate(conditions):
                state.observe(scene(stack[condition], clip), i * 0.31)
            result = state.finish()
            counts[name][result.status] += 1
            row["verdicts"][name] = {"status": result.status, "reason": result.reason, "metrics": result.metrics}
    return {"objects": len(rows), "registered": sum(r["registration"] == "registered" for r in rows),
            "scenario_counts": {name: dict(values) for name, values in counts.items()}, "rows": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--edge-dir", type=Path, default=Path(__file__).resolve().parents[1] / "Edge_System")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.edge_dir.resolve()))
    import capture

    started = time.perf_counter()
    hashes = {name: hashlib.sha256((args.edge_dir / name).read_bytes()).hexdigest() for name in ("capture.py", "matching.py")}
    cv2.setNumThreads(1)
    cv2.setRNGSeed(5671)
    with tarfile.open(args.archive) as tar:
        total, groups = group_images(tar)
    result = run(groups, capture)
    result.update(archive_images=total, unique_sample_images=sum(map(len, groups.values())))
    with args.archive.open("rb") as archive:
        result["archive_sha256"] = hashlib.file_digest(archive, "sha256").hexdigest()
    result["source_sha256"] = hashes
    result["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    if hashes != {name: hashlib.sha256((args.edge_dir / name).read_bytes()).hexdigest() for name in hashes}:
        raise RuntimeError("Candidate code changed while the evaluation was running")
    with args.output.open("w", encoding="utf-8") as out:
        json.dump(result, out, ensure_ascii=False, indent=2, default=lambda x: x.item())
    print(json.dumps({key: value for key, value in result.items() if key != "rows"}, indent=2))


if __name__ == "__main__":
    main()
