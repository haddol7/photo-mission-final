"""Compare preserved two-view registration with an adaptive five-to-seven-view bank.

Additional references are selected only by capture quality from fixed disjoint
angle pools. This reference-bank experiment bypasses the live guidance state
machine and does not establish live registration or physical camera motion.
"""

import argparse
import json
import time
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

import cv2

from benchmark_coil100 import CoilImages, REGISTRATION_ANGLES, SCENARIOS
from benchmark_multiview_coil import (
    POSITIVE_SCENARIOS, RESHOOT_POOLS, enroll_two, file_hash, frozen_pairs, load_engine,
)


def enroll_adaptive(images, identity, capture, matching, baseline, minimum):
    baseline_target, baseline_detail = baseline
    checks, chosen = [], []
    views = list(baseline_target.views) if baseline_target is not None else []
    colors = list(baseline_target.colors) if baseline_target is not None else []
    if baseline_target is not None and len(views) != 2:
        raise ValueError("Expected exactly two preserved baseline references")
    extractor = matching.FeatureExtractor()
    for group, pool in enumerate(RESHOOT_POOLS):
        for angle in pool:
            frame = extractor.describe(images.frame(identity, angle))
            quality = frame.quality(matching.DEFAULT_REGION)
            checks.append({"group": group, "angle": angle, "quality": quality})
            if quality == "clear":
                chosen.append(angle)
                views.append(frame.features.inside(matching.DEFAULT_REGION))
                colors.append(capture.color_signature(frame.image, matching.DEFAULT_REGION))
                break
    detail = {
        "preserved_baseline": baseline_detail, "minimum_required_views": minimum,
        "reshoot_pools": RESHOOT_POOLS, "view_checks": checks,
        "appended_retained_angles": chosen,
        "rejected_angles": [item for item in checks if item["quality"] != "clear"],
        "actual_views": len(views),
    }
    if baseline_target is None or len(views) < minimum:
        detail.update(status="retry", reason="Too few usable views after quality-only additional captures")
        return None, detail
    target = capture.Target(views, baseline_target.spatial, colors, registration_revision=2)
    content = target.encode()
    decoded = capture.Target.decode(content)
    detail.update(status="registered", artifact_bytes=len(content), reference_spatial=baseline_target.spatial)
    return decoded, detail


def evaluate(images, pairs, capture, matching, cache, minimum=None):
    totals = {name: Counter() for name in SCENARIOS}
    rows = []
    for identity in range(1, 101):
        similar, random = pairs[identity]
        if minimum is None:
            target, registration = enroll_two(images, identity, capture)
            cache[identity] = target, registration
        else:
            target, registration = enroll_adaptive(images, identity, capture, matching, cache[identity], minimum)
        row = {
            "target": identity, "similar_other": similar, "random_other": random,
            "registration": registration, "verdicts": {},
        }
        rows.append(row)
        if target is None:
            for values in totals.values():
                values["not_registered"] += 1
            continue
        for scenario, angles in SCENARIOS.items():
            state = capture.Verification(target)
            for index, angle in enumerate(angles):
                observed = identity
                if scenario == "different_similar_object" or (scenario == "swap_target_during_capture" and index >= 2):
                    observed = similar
                elif scenario == "different_random_object":
                    observed = random
                state.observe(images.frame(observed, angle, dim=scenario == "same_dimmer_composite"), index * 0.31)
            verdict = state.finish()
            totals[scenario][verdict.status] += 1
            row["verdicts"][scenario] = {"status": verdict.status, "reason": verdict.reason, "metrics": verdict.metrics}
    registered = [row for row in rows if row["registration"]["status"] == "registered"]
    return {
        "objects": len(rows), "registered": len(registered),
        "actual_view_count_distribution": dict(Counter(row["registration"].get("actual_views", 2) for row in registered)),
        "scenario_counts": {name: dict(values) for name, values in totals.items()}, "rows": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--edge-dir", type=Path, required=True)
    parser.add_argument("--baseline-dir", type=Path, required=True)
    parser.add_argument("--minimum-bank-views", type=int, choices=(5, 6, 7), default=5)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    positive_angles = {angle for name in POSITIVE_SCENARIOS for angle in SCENARIOS[name]}
    registration_angles = set(REGISTRATION_ANGLES) | {angle for pool in RESHOOT_POOLS for angle in pool}
    if positive_angles.intersection(registration_angles):
        raise ValueError("Reference pools overlap normal query source photographs")
    directories = {"baseline": args.baseline_dir.resolve(), "candidate": args.edge_dir.resolve()}
    hashes = {label: {name: file_hash(directory / name) for name in ("capture.py", "matching.py")} for label, directory in directories.items()}
    helpers = [Path(__file__), Path(__file__).with_name("benchmark_multiview_coil.py"), Path(__file__).with_name("benchmark_coil100.py")]
    helper_hashes = {path.name: file_hash(path) for path in helpers}
    baseline_capture, baseline_matching = load_engine(directories["baseline"], "adaptive_baseline")
    bank_capture, bank_matching = load_engine(directories["candidate"], "adaptive_bank")
    if bank_matching.MAX_REFERENCE_VIEWS < 7:
        raise ValueError("Candidate codec must support all seven available references")
    cv2.setNumThreads(1)
    started = time.perf_counter()
    with ZipFile(args.archive) as archive:
        images = CoilImages(archive)
        pairs = frozen_pairs(images)
        cache = {}
        cv2.setRNGSeed(5671)
        baseline = evaluate(images, pairs, baseline_capture, baseline_matching, cache)
        cv2.setRNGSeed(5671)
        bank = evaluate(images, pairs, bank_capture, bank_matching, cache, args.minimum_bank_views)
    for label, directory in directories.items():
        if hashes[label] != {name: file_hash(directory / name) for name in hashes[label]}:
            raise RuntimeError("Evaluation source changed during the benchmark")
    if helper_hashes != {path.name: file_hash(path) for path in helpers}:
        raise RuntimeError("Evaluation harness changed during the benchmark")
    common = {row["target"] for row in baseline["rows"] if row["registration"]["status"] == "registered"}
    common &= {row["target"] for row in bank["rows"] if row["registration"]["status"] == "registered"}
    paired = []
    for result in (baseline, bank):
        indexed = {row["target"]: row for row in result["rows"]}
        paired.append({name: sum(indexed[identity]["verdicts"][name]["status"] == "approved" for identity in common) for name in SCENARIOS})
    result = {
        "protocol": "preserved two-reference baseline plus quality-only additional reference pools",
        "minimum_bank_views": args.minimum_bank_views, "maximum_bank_views": 7,
        "preserve_baseline_views": True, "registration_reshoot_pools": RESHOOT_POOLS,
        "normal_query_source_overlap": [], "baseline": baseline, "reference_bank": bank,
        "common_registered_objects": len(common), "paired_approved_counts": paired,
        "archive_sha256": file_hash(args.archive), "source_sha256": hashes,
        "harness_sha256": helper_hashes, "elapsed_seconds": round(time.perf_counter() - started, 3),
        "limitations": [
            "Reference bank construction bypasses live directional guidance; bank count alone does not prove direction coverage.",
            "COIL still images are composited; this does not test physical camera motion or print/screen recapture.",
            "No 3D reconstruction is performed here. Baseline spatial flag is preserved exactly.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False, default=lambda value: value.item()), encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key not in {"baseline", "reference_bank"}}, indent=2))
    for name, values in (("baseline", baseline), ("reference_bank", bank)):
        print(name, values["registered"], values["actual_view_count_distribution"], values["scenario_counts"])


if __name__ == "__main__":
    main()
