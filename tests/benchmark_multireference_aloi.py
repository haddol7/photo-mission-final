"""Compare two-reference enrollment with a disjoint seven-illumination ALOI bank.

ALOI-ILL maintains object aspect while changing light direction. This runner tests
richer illumination references, not actual multi-angle or reconstructed 3D input.
"""

import argparse
import json
import re
import tarfile
import time
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

import benchmark_aloi_color_holdout as color_protocol
import benchmark_aloi_holdout as gray_protocol
from benchmark_aloi_light import CONDITIONS, REGISTER_CONDITIONS
from benchmark_multiview_coil import file_hash, load_engine


BANK_CONDITIONS = ((8, 1), (6, 1), (8, 2), (8, 3), (7, 1), (1, 2), (2, 2))


def read_groups(archive, color, holdout):
    selected = {condition for group in CONDITIONS.values() for condition in group}
    selected.update(BANK_CONDITIONS)
    selected.update(REGISTER_CONDITIONS)
    prefix = "png4" if color else "grey4"
    pattern = re.compile(rf"{prefix}/\d+/(\d+)_l([1-8])c([1-3])\.png")
    remainder = 1 if holdout else 0
    groups, total = {}, 0
    for member in archive:
        match = pattern.fullmatch(member.name)
        if not member.isfile() or not match:
            continue
        total += 1
        identity, light, camera = map(int, match.groups())
        if identity % 5 != remainder or (light, camera) not in selected:
            continue
        with archive.extractfile(member) as source:
            image = cv2.imdecode(np.frombuffer(source.read(), np.uint8), cv2.IMREAD_COLOR if color else cv2.IMREAD_GRAYSCALE)
        if image is None:
            raise ValueError(f"Invalid source image {member.name}")
        groups.setdefault(identity, {})[light, camera] = image
    if len(groups) != 200 or any(set(stack) != selected for stack in groups.values()):
        raise ValueError("Incomplete fixed 200-object reference cohort")
    return total, groups


def enroll_two(groups, identity, clip, protocol, capture):
    registration = capture.Registration()
    used = []
    for index, condition in enumerate(REGISTER_CONDITIONS):
        used.append(condition)
        guide = registration.observe(protocol.scene(groups[identity][condition], clip, -25 if index else 0), index * 0.4)
        if guide.ready:
            break
    outcome = registration.finish()
    detail = {"conditions": used, "status": outcome.status, "reason": outcome.reason}
    return (capture.Target.decode(outcome.target) if outcome.target else None), detail


def enroll_bank(groups, identity, clip, protocol, capture, matching):
    extractor = matching.FeatureExtractor()
    checks, views, colors = [], [], []
    for condition in BANK_CONDITIONS:
        frame = extractor.describe(protocol.scene(groups[identity][condition], clip))
        quality = frame.quality(matching.DEFAULT_REGION)
        checks.append({"condition": condition, "quality": quality})
        if quality == "clear":
            views.append(frame.features.inside(matching.DEFAULT_REGION))
            colors.append(capture.color_signature(frame.image, matching.DEFAULT_REGION))
    detail = {
        "requested_conditions": BANK_CONDITIONS, "view_checks": checks,
        "retained_conditions": [item["condition"] for item in checks if item["quality"] == "clear"],
        "rejected_conditions": [item for item in checks if item["quality"] != "clear"], "actual_views": len(views),
    }
    if len(views) != len(BANK_CONDITIONS):
        detail.update(status="retry", reason="At least one required registration condition is unusable")
        return None, detail
    spatial = matching.has_spatial_evidence(views[0], views[1])
    target = capture.Target(views, spatial, colors, registration_revision=2)
    content = target.encode()
    target = capture.Target.decode(content)
    detail.update(status="registered", artifact_bytes=len(content), reference_spatial=spatial)
    return target, detail


def evaluate(groups, pairings, clips, protocol, capture, matching, bank):
    counts = {name: Counter() for name in protocol.SCENARIOS}
    rows = []
    for identity, clip in clips.items():
        similar, random = pairings[identity]
        if bank:
            target, detail = enroll_bank(groups, identity, clip, protocol, capture, matching)
        else:
            target, detail = enroll_two(groups, identity, clip, protocol, capture)
        row = {"target": identity, "similar_other": similar, "random_other": random, "registration": detail, "verdicts": {}}
        rows.append(row)
        if target is None:
            for values in counts.values():
                values["not_registered"] += 1
            continue
        for name in protocol.SCENARIOS:
            state = capture.Verification(target)
            frames = protocol.frames_for(name, identity, similar, random, groups, clips)
            for index, frame in enumerate(frames):
                state.observe(frame, index * 0.31)
            result = state.finish()
            counts[name][result.status] += 1
            row["verdicts"][name] = {"status": result.status, "reason": result.reason, "metrics": result.metrics}
    return {
        "objects": len(rows), "registered": sum(row["registration"]["status"] == "registered" for row in rows),
        "scenario_counts": {name: dict(values) for name, values in counts.items()}, "rows": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--edge-dir", type=Path, required=True)
    parser.add_argument("--baseline-dir", type=Path, required=True)
    parser.add_argument("--color", action="store_true")
    parser.add_argument("--holdout", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    query_conditions = {condition for group in CONDITIONS.values() for condition in group}
    if query_conditions.intersection(BANK_CONDITIONS):
        raise ValueError("Registration bank contains a normal query source image")
    protocol = color_protocol if args.color else gray_protocol
    directories = {"baseline": args.baseline_dir.resolve(), "candidate": args.edge_dir.resolve()}
    hashes = {label: {name: file_hash(directory / name) for name in ("capture.py", "matching.py")} for label, directory in directories.items()}
    baseline_capture, baseline_matching = load_engine(directories["baseline"], "aloi_two")
    bank_capture, bank_matching = load_engine(directories["candidate"], "aloi_seven")
    if bank_matching.MAX_REFERENCE_VIEWS < len(BANK_CONDITIONS):
        raise ValueError("Candidate codec does not support a complete seven-reference bank")
    cv2.setNumThreads(1)
    started = time.perf_counter()
    with tarfile.open(args.archive) as archive:
        total, groups = read_groups(archive, args.color, args.holdout)
    identities = sorted(groups)
    pairings = protocol.frozen_other_objects(identities, groups)
    clips = {identity: protocol.clip_for(groups[identity][8, 1]) for identity in identities}
    cv2.setRNGSeed(5671)
    baseline = evaluate(groups, pairings, clips, protocol, baseline_capture, baseline_matching, False)
    cv2.setRNGSeed(5671)
    bank = evaluate(groups, pairings, clips, protocol, bank_capture, bank_matching, True)
    for label, directory in directories.items():
        if hashes[label] != {name: file_hash(directory / name) for name in hashes[label]}:
            raise RuntimeError("Evaluation source changed during the benchmark")
    common = {
        row["target"] for row in baseline["rows"] if row["registration"]["status"] == "registered"
    } & {row["target"] for row in bank["rows"] if row["registration"]["status"] == "registered"}
    paired = []
    for values in (baseline, bank):
        indexed = {row["target"]: row for row in values["rows"]}
        paired.append({name: sum(indexed[i]["verdicts"][name]["status"] == "approved" for i in common) for name in protocol.SCENARIOS})
    result = {
        "protocol": "two-view state-machine enrollment vs complete seven-illumination reference bank",
        "cohort": "ALOI identity % 5 == 1" if args.holdout else "ALOI identity % 5 == 0",
        "color": args.color, "archive_images": total, "unique_sample_images": sum(map(len, groups.values())),
        "registration_bank_conditions": BANK_CONDITIONS, "normal_query_source_overlap": [],
        "baseline": baseline, "seven_reference_bank": bank,
        "common_registered_objects": len(common), "paired_approved_counts": paired,
        "archive_sha256": file_hash(args.archive), "source_sha256": hashes,
        "harness_sha256": file_hash(Path(__file__)), "elapsed_seconds": round(time.perf_counter() - started, 3),
        "limitations": [
            "ALOI-ILL changes illumination while preserving object aspect and is not a multiview 3D input.",
            "Reference bank construction bypasses live guidance and does not establish its usability.",
            "Still-image compositing does not establish physical camera motion or print/screen replay resistance.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False, default=lambda x: x.item()), encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key not in {"baseline", "seven_reference_bank"}}, indent=2))
    for name, values in (("baseline", baseline), ("seven_reference_bank", bank)):
        print(name, values["registered"], values["scenario_counts"])


if __name__ == "__main__":
    main()
