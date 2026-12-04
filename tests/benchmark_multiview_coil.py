"""Compare guided two-view enrollment with a disjoint seven-view COIL reference bank.

The bank isolates the effect of richer reference data. It does not execute the
live guidance state machine and cannot establish live registration usability.
"""

import argparse
import hashlib
import importlib.util
import json
import sys
import time
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

import cv2
import numpy as np

from benchmark_coil100 import CoilImages, REGISTRATION_ANGLES, SCENARIOS


BANK_ANGLES = (0, 335, 305, 275, 95, 65, 60)
APPENDED_BANK_ANGLES = (335, 305, 275, 65, 60)
RESHOOT_POOLS = ((335, 330, 325), (305, 300, 295), (275, 270, 265), (65, 70, 75), (60, 80, 85))
POSITIVE_SCENARIOS = (
    "same_5_to_20_deg", "same_20_to_35_deg", "same_40_to_55_deg", "same_dimmer_composite",
)


def file_hash(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def load_engine(directory, prefix):
    """Load one engine with its own optional segmentation/matching helpers.

    Engines use the same unqualified local import names in production. Keep
    those aliases local to this import transaction so a candidate's foreground
    or object matcher cannot leak into an older baseline loaded in this process.
    The returned capture module keeps the dependency module objects it imported.
    """
    modules = {}
    source_names = ("foreground", "matching", "object_matching", "registration_quality",
                    "parallax", "reference_images", "learned_matching", "photometric",
                    "learned_identity", "object_capture", "fusion_capture", "capture")
    previous = {name: sys.modules.get(name) for name in source_names}
    try:
        for name in source_names:
            sys.modules.pop(name, None)
        for source_name in source_names:
            source_path = directory / f"{source_name}.py"
            if not source_path.is_file() and source_name not in {"matching", "capture"}:
                continue
            module_name = f"{prefix}_{source_name}"
            spec = importlib.util.spec_from_file_location(module_name, source_path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            sys.modules[source_name] = module
            spec.loader.exec_module(module)
            modules[source_name] = module
    finally:
        for name, original in previous.items():
            if original is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original
    modules["capture"].__benchmark_dependency_modules__ = modules.copy()
    return modules["capture"], modules["matching"]


def frozen_pairs(images):
    rng = np.random.default_rng(5671)
    identities = list(range(1, 101))
    signatures = np.stack([images.signature(identity) for identity in identities])
    result = {}
    for identity in identities:
        distance = np.linalg.norm(signatures - signatures[identity - 1], axis=1)
        distance[identity - 1] = np.inf
        similar = int(np.argmin(distance)) + 1
        random = int(rng.choice([other for other in identities if other not in {identity, similar}]))
        result[identity] = similar, random
    return result


def enroll_two(images, identity, capture):
    registration = capture.Registration()
    used = []
    for index, angle in enumerate(REGISTRATION_ANGLES):
        used.append(angle)
        frame = images.frame(identity, angle, shift=-23 - index * 3 if index else 0)
        guide = registration.observe(frame, index * 0.4)
        if guide.ready:
            break
    result = registration.finish()
    detail = {"angles": used, "status": result.status, "reason": result.reason}
    return (capture.Target.decode(result.target) if result.target is not None else None), detail


def enroll_bank(images, identity, capture, matching):
    extractor = matching.FeatureExtractor()
    views, colors, checks = [], [], []
    for angle in BANK_ANGLES:
        frame = extractor.describe(images.frame(identity, angle))
        quality = frame.quality(matching.DEFAULT_REGION)
        checks.append({"angle": angle, "quality": quality})
        if quality == "clear":
            views.append(frame.features.inside(matching.DEFAULT_REGION))
            colors.append(capture.color_signature(frame.image, matching.DEFAULT_REGION))
    detail = {
        "requested_angles": list(BANK_ANGLES), "view_checks": checks,
        "retained_angles": [item["angle"] for item in checks if item["quality"] == "clear"],
        "rejected_angles": [item for item in checks if item["quality"] != "clear"],
        "actual_views": len(views),
    }
    if len(views) != len(BANK_ANGLES):
        detail.update(status="retry", reason="At least one required registration view is unusable")
        return None, detail
    # Use the same existing spatial-evidence policy for the first two retained views.
    # This is not a reconstructed 3D model.
    spatial = matching.has_spatial_evidence(views[0], views[1])
    target = capture.Target(views, spatial, colors, registration_revision=2)
    content = target.encode()
    target = capture.Target.decode(content)
    detail.update(status="registered", artifact_bytes=len(content), reference_spatial=spatial)
    return target, detail


def extend_baseline(images, identity, capture, matching, cached, reshoot):
    baseline_target, baseline_detail = cached
    checks, views, colors = [], [], []
    if baseline_target is not None:
        if len(baseline_target.views) != 2:
            raise ValueError("Baseline must contain exactly two reference views")
        views = list(baseline_target.views)
        colors = list(baseline_target.colors)
    extractor = matching.FeatureExtractor()
    pools = RESHOOT_POOLS if reshoot else tuple((angle,) for angle in APPENDED_BANK_ANGLES)
    chosen = []
    for group, pool in enumerate(pools):
        for angle in pool:
            frame = extractor.describe(images.frame(identity, angle))
            quality = frame.quality(matching.DEFAULT_REGION)
            checks.append({"group": group, "angle": angle, "quality": quality})
            if quality == "clear":
                views.append(frame.features.inside(matching.DEFAULT_REGION))
                colors.append(capture.color_signature(frame.image, matching.DEFAULT_REGION))
                chosen.append(angle)
                break
    detail = {
        "preserved_baseline": baseline_detail,
        "appended_requested_angles": list(APPENDED_BANK_ANGLES), "view_checks": checks,
        "reshoot_pools": pools,
        "appended_retained_angles": chosen,
        "rejected_angles": [item for item in checks if item["quality"] != "clear"],
        "actual_views": len(views),
    }
    if baseline_target is None or len(views) != 7:
        detail.update(status="retry", reason="Baseline or an additional required view is unusable")
        return None, detail
    target = capture.Target(views, baseline_target.spatial, colors, registration_revision=2)
    content = target.encode()
    target = capture.Target.decode(content)
    detail.update(status="registered", artifact_bytes=len(content), reference_spatial=baseline_target.spatial)
    return target, detail


def evaluate(images, pairings, capture, matching, bank, cache=None, preserve_baseline=False, reshoot=False):
    totals = {name: Counter() for name in SCENARIOS}
    rows = []
    for identity in range(1, 101):
        similar, other = pairings[identity]
        if bank and preserve_baseline:
            target, registration = extend_baseline(images, identity, capture, matching, cache[identity], reshoot)
        elif bank:
            target, registration = enroll_bank(images, identity, capture, matching)
        else:
            target, registration = enroll_two(images, identity, capture)
            if cache is not None:
                cache[identity] = target, registration
        row = {
            "target": identity, "similar_other": similar, "random_other": other,
            "registration": registration, "verdicts": {},
        }
        rows.append(row)
        if target is None:
            for counts in totals.values():
                counts["not_registered"] += 1
            continue
        for name, angles in SCENARIOS.items():
            state = capture.Verification(target)
            for index, angle in enumerate(angles):
                observed = identity
                if name == "different_similar_object" or (name == "swap_target_during_capture" and index >= 2):
                    observed = similar
                elif name == "different_random_object":
                    observed = other
                state.observe(images.frame(observed, angle, dim=name == "same_dimmer_composite"), index * 0.31)
            outcome = state.finish()
            totals[name][outcome.status] += 1
            row["verdicts"][name] = {"status": outcome.status, "reason": outcome.reason, "metrics": outcome.metrics}
    return {
        "objects": 100,
        "registered": sum(row["registration"]["status"] == "registered" for row in rows),
        "scenario_counts": {name: dict(count) for name, count in totals.items()},
        "rows": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--edge-dir", type=Path, required=True)
    parser.add_argument("--baseline-dir", type=Path, required=True)
    parser.add_argument("--preserve-baseline-views", action="store_true")
    parser.add_argument("--registration-reshoot", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.registration_reshoot and not args.preserve_baseline_views:
        parser.error("--registration-reshoot requires --preserve-baseline-views")
    positive_angles = {angle for name in POSITIVE_SCENARIOS for angle in SCENARIOS[name]}
    additions = {angle for pool in RESHOOT_POOLS for angle in pool} if args.registration_reshoot else set(APPENDED_BANK_ANGLES)
    registration_angles = set(REGISTRATION_ANGLES) | additions if args.preserve_baseline_views else set(BANK_ANGLES)
    if positive_angles.intersection(registration_angles):
        raise ValueError("Registration bank contains a normal query source image")
    baseline_dir, edge_dir = args.baseline_dir.resolve(), args.edge_dir.resolve()
    hashes = {
        label: {name: file_hash(directory / name) for name in ("capture.py", "matching.py")}
        for label, directory in (("baseline", baseline_dir), ("candidate", edge_dir))
    }
    baseline_capture, baseline_matching = load_engine(baseline_dir, "two_view")
    bank_capture, bank_matching = load_engine(edge_dir, "seven_view")
    if bank_matching.MAX_REFERENCE_VIEWS < len(BANK_ANGLES):
        raise ValueError("Candidate codec does not support the complete seven-reference bank")
    cv2.setNumThreads(1)
    cv2.setRNGSeed(5671)
    started = time.perf_counter()
    with ZipFile(args.archive) as archive:
        images = CoilImages(archive)
        pairings = frozen_pairs(images)
        cache = {}
        baseline = evaluate(images, pairings, baseline_capture, baseline_matching, False, cache)
        cv2.setRNGSeed(5671)
        bank = evaluate(images, pairings, bank_capture, bank_matching, True, cache, args.preserve_baseline_views, args.registration_reshoot)
    for label, directory in (("baseline", baseline_dir), ("candidate", edge_dir)):
        if hashes[label] != {name: file_hash(directory / name) for name in hashes[label]}:
            raise RuntimeError("Evaluation source changed during the benchmark")
    common = {
        row["target"] for row in baseline["rows"] if row["registration"]["status"] == "registered"
    } & {row["target"] for row in bank["rows"] if row["registration"]["status"] == "registered"}
    paired = []
    for result in (baseline, bank):
        indexed = {row["target"]: row for row in result["rows"]}
        paired.append({name: sum(indexed[i]["verdicts"][name]["status"] == "approved" for i in common) for name in SCENARIOS})
    result = {
        "protocol": "guided two-view baseline vs disjoint seven-view reference-bank recognition experiment",
        "registration_bank_angles": [] if args.preserve_baseline_views else list(BANK_ANGLES),
        "normal_query_source_overlap": [],
        "preserve_baseline_views": args.preserve_baseline_views,
        "registration_reshoot": args.registration_reshoot,
        "appended_registration_angles": list(APPENDED_BANK_ANGLES) if args.preserve_baseline_views else [],
        "registration_reshoot_pools": RESHOOT_POOLS if args.registration_reshoot else [],
        "baseline": baseline, "seven_view_bank": bank,
        "common_registered_objects": len(common), "paired_approved_counts": paired,
        "archive_sha256": file_hash(args.archive), "source_sha256": hashes,
        "harness_sha256": file_hash(Path(__file__)), "elapsed_seconds": round(time.perf_counter() - started, 3),
        "limitations": [
            "Reference bank construction bypasses live guidance and does not validate its user experience.",
            "COIL source images are composited into a fixed frame; no physical camera or print/screen replay input.",
            "No reconstruction performed here. Spatial flag uses the same existing first-pair geometric test.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False, default=lambda x: x.item()), encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key not in {"baseline", "seven_view_bank"}}, indent=2))
    for name, value in (("baseline", baseline), ("seven_view_bank", bank)):
        print(name, value["registered"], value["scenario_counts"])


if __name__ == "__main__":
    main()
