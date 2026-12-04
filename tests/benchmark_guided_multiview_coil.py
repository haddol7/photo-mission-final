"""Exercise real guided enrollment on COIL, then the unchanged eight query scenarios.

The registration input is a fixed sequence of real COIL rotation photographs and
synthetic centered projective warps. It exercises Registration.observe/finish and
the target codec; it does not establish physical 3D, phone capture, or live guide
usability. No reference Target is constructed directly by this harness.
"""

import argparse
import json
import time
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

import cv2
import numpy as np

from benchmark_coil100 import CoilImages, REGISTRATION_ANGLES, SCENARIOS
from benchmark_multiview_coil import (
    POSITIVE_SCENARIOS, enroll_two, file_hash, frozen_pairs, load_engine,
)


# These source photographs exclude every normal positive-query angle. The 0-degree
# reference intentionally remains in the exact-reference-replay attack scenario.
# The complete stream is fixed before any registration or verification is run.
REGISTRATION_PLAN = (
    (0, 0.0, 0.0),
    (355, 0.4, 0.0),
    (0, -0.4, 0.0),
    (0, 0.0, 0.4),
    (0, 0.0, -0.4),
    (335, 0.0, 0.0),
    (305, 0.0, 0.0),
    (65, 0.0, 0.0),
    (60, 0.0, 0.0),
)
REGISTRATION_RETRY_PLAN = (
    (0, 0.4, 0.0),
    (0, -0.4, 0.0),
    (0, 0.0, 0.4),
    (0, 0.0, -0.4),
)


def projected(image, horizontal, vertical):
    """Apply the same normalized keystone definition used in registration tests."""
    if horizontal == 0.0 and vertical == 0.0:
        return image
    rows, columns = image.shape[:2]
    to_center = np.array([[1, 0, -0.5], [0, 1, -0.5], [0, 0, 1]], dtype=float)
    from_center = np.array([[1, 0, 0.5], [0, 1, 0.5], [0, 0, 1]], dtype=float)
    camera = np.array([[1, 0, 0], [0, 1, 0], [horizontal, vertical, 1]], dtype=float)
    normalizer = np.diag([1 / columns, 1 / rows, 1])
    pixels = np.linalg.inv(normalizer) @ from_center @ camera @ to_center @ normalizer
    return cv2.warpPerspective(image, pixels, (columns, rows), borderValue=(155, 155, 155))


def enroll_guided(images, identity, capture, plan=REGISTRATION_PLAN):
    registration = capture.Registration()
    trace = []
    accepted = []
    for index, (angle, horizontal, vertical) in enumerate(plan):
        before = len(registration.views)
        image = projected(images.frame(identity, angle), horizontal, vertical)
        guide = registration.observe(image, index * 0.5)
        entry = {
            "input_index": index, "source_angle": angle,
            "synthetic_horizontal": horizontal, "synthetic_vertical": vertical,
            "timestamp": index * 0.5, "direction": guide.direction,
            "reason": guide.reason, "ready": guide.ready,
            "captured_views": guide.captured_views, "required_views": guide.required_views,
            "accepted": guide.captured_views > before,
        }
        trace.append(entry)
        if entry["accepted"]:
            accepted.append(index)
    outcome = registration.finish()
    detail = {
        "status": outcome.status, "reason": outcome.reason, "trace": trace,
        "attempted_frames": len(trace), "accepted_input_indices": accepted,
        "actual_views": len(registration.views), "finish_metrics": outcome.metrics,
        "used_actual_guidance_state_machine": True,
    }
    if outcome.target is None:
        return None, detail
    # finish() performs the actual encode. An additional roundtrip exercises the
    # public decoder and encoder without manufacturing a different reference bank.
    decoded = capture.Target.decode(outcome.target)
    roundtrip = capture.Target.decode(decoded.encode())
    if (len(roundtrip.views), roundtrip.spatial, roundtrip.registration_revision) != (
            len(decoded.views), decoded.spatial, decoded.registration_revision):
        raise AssertionError("Guided target metadata changed in codec roundtrip")
    detail.update(
        artifact_bytes=len(outcome.target), actual_views=len(roundtrip.views),
        reference_spatial=roundtrip.spatial,
        registration_revision=roundtrip.registration_revision,
        codec_roundtrip=True,
    )
    return roundtrip, detail


def evaluate(images, pairs, capture, guided, plan=REGISTRATION_PLAN):
    totals = {name: Counter() for name in SCENARIOS}
    rows = []
    for identity in range(1, 101):
        target, registration = (
            enroll_guided(images, identity, capture, plan) if guided
            else enroll_two(images, identity, capture)
        )
        if target is not None:
            registration.update(actual_views=len(target.views), reference_spatial=target.spatial)
        similar, random = pairs[identity]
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
            frame_trace = []
            for index, angle in enumerate(angles):
                observed = identity
                if scenario == "different_similar_object" or (
                        scenario == "swap_target_during_capture" and index >= 2):
                    observed = similar
                elif scenario == "different_random_object":
                    observed = random
                guide = state.observe(
                    images.frame(observed, angle, dim=scenario == "same_dimmer_composite"),
                    index * 0.31,
                )
                frame_trace.append({
                    "source_identity": observed, "source_angle": angle,
                    "ready": guide.ready, "reason": guide.reason,
                })
            verdict = state.finish()
            totals[scenario][verdict.status] += 1
            row["verdicts"][scenario] = {
                "status": verdict.status, "reason": verdict.reason,
                "metrics": verdict.metrics, "frame_trace": frame_trace,
            }
    registered = [row for row in rows if row["registration"]["status"] == "registered"]
    return {
        "objects": len(rows), "registered": len(registered),
        "actual_view_count_distribution": dict(Counter(
            row["registration"]["actual_views"] for row in registered)),
        "reference_spatial_distribution": dict(Counter(
            str(row["registration"]["reference_spatial"]).lower() for row in registered)),
        "scenario_counts": {name: dict(values) for name, values in totals.items()},
        "scenario_attempts_including_unregistered": {name: sum(values.values()) for name, values in totals.items()},
        "rows": rows,
    }


def paired_summary(baseline, candidate):
    old = {row["target"]: row for row in baseline["rows"]}
    new = {row["target"]: row for row in candidate["rows"]}
    common = sorted(identity for identity in old if
                    old[identity]["registration"]["status"] == "registered" and
                    new[identity]["registration"]["status"] == "registered")
    counts = []
    for indexed in (old, new):
        counts.append({name: sum(indexed[identity]["verdicts"][name]["status"] == "approved"
                                 for identity in common) for name in SCENARIOS})
    spatial_changed = [{
        "target": identity,
        "baseline": old[identity]["registration"]["reference_spatial"],
        "guided": new[identity]["registration"]["reference_spatial"],
    } for identity in common if old[identity]["registration"]["reference_spatial"] !=
                               new[identity]["registration"]["reference_spatial"]]
    spatial_groups = {}
    for before, after in ((False, False), (False, True), (True, False), (True, True)):
        identities = [identity for identity in common
                      if old[identity]["registration"]["reference_spatial"] == before and
                      new[identity]["registration"]["reference_spatial"] == after]
        spatial_groups[f"{str(before).lower()}_to_{str(after).lower()}"] = {
            "objects": len(identities), "ids": identities,
            "baseline_approved_counts": {name: sum(
                old[identity]["verdicts"][name]["status"] == "approved"
                for identity in identities) for name in SCENARIOS},
            "guided_approved_counts": {name: sum(
                new[identity]["verdicts"][name]["status"] == "approved"
                for identity in identities) for name in SCENARIOS},
        }
    return {
        "common_registered_objects": len(common), "common_registered_ids": common,
        "paired_approved_counts": counts, "paired_spatial_flag_changes": spatial_changed,
        "paired_spatial_subgroups": spatial_groups,
        "baseline_only_registered": sorted(identity for identity in old if
            old[identity]["registration"]["status"] == "registered" and identity not in common),
        "guided_only_registered": sorted(identity for identity in new if
            new[identity]["registration"]["status"] == "registered" and identity not in common),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--edge-dir", type=Path, required=True)
    parser.add_argument("--baseline-dir", type=Path, required=True)
    parser.add_argument("--registration-retries", action="store_true",
                        help="Append four fixed synthetic re-capture opportunities after the original nine frames")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    plan = REGISTRATION_PLAN + (REGISTRATION_RETRY_PLAN if args.registration_retries else ())
    normal_queries = {angle for name in POSITIVE_SCENARIOS for angle in SCENARIOS[name]}
    registration_sources = set(REGISTRATION_ANGLES) | {item[0] for item in plan}
    overlap = sorted(normal_queries & registration_sources)
    if overlap:
        raise ValueError(f"Registration source photographs overlap normal queries: {overlap}")
    directories = {"baseline": args.baseline_dir.resolve(), "candidate": args.edge_dir.resolve()}
    source_hashes = {label: {name: file_hash(directory / name) for name in ("capture.py", "matching.py")}
                     for label, directory in directories.items()}
    helpers = [Path(__file__), Path(__file__).with_name("benchmark_coil100.py"),
               Path(__file__).with_name("benchmark_multiview_coil.py")]
    harness_hashes = {path.name: file_hash(path) for path in helpers}
    archive_hash = file_hash(args.archive)
    old_capture, _ = load_engine(directories["baseline"], "guided_coil_baseline")
    new_capture, _ = load_engine(directories["candidate"], "guided_coil_candidate")
    if new_capture.Registration.REQUIRED_VIEWS < 5:
        raise ValueError("Candidate must use the new minimum-five-view guided workflow")
    cv2.setNumThreads(1)
    started = time.perf_counter()
    with ZipFile(args.archive) as archive:
        images = CoilImages(archive)
        pairs = frozen_pairs(images)
        cv2.setRNGSeed(5671)
        baseline = evaluate(images, pairs, old_capture, guided=False)
        cv2.setRNGSeed(5671)
        candidate = evaluate(images, pairs, new_capture, guided=True, plan=plan)
    for label, directory in directories.items():
        if source_hashes[label] != {name: file_hash(directory / name) for name in source_hashes[label]}:
            raise RuntimeError("Evaluation source changed during the benchmark")
    if harness_hashes != {path.name: file_hash(path) for path in helpers}:
        raise RuntimeError("Evaluation harness changed during the benchmark")
    result = {
        "protocol": "actual two-view baseline and actual guided multiview registration, fixed COIL query protocol",
        "registration_plan": [{"source_angle": angle, "synthetic_horizontal": horizontal,
                               "synthetic_vertical": vertical}
                              for angle, horizontal, vertical in plan],
        "registration_retries": args.registration_retries,
        "registration_stream_policy": f"Attempt all {len(plan)} fixed frames in order regardless of readiness; no query-driven selection",
        "normal_query_source_overlap": overlap,
        "baseline": baseline, "guided_registration": candidate,
        **paired_summary(baseline, candidate),
        "archive_sha256": archive_hash, "source_sha256": source_hashes,
        "harness_sha256": harness_hashes,
        "elapsed_seconds": round(time.perf_counter() - started, 3),
        "limitations": [
            "Registration uses real COIL object rotations plus synthetic keystone projections on composited still images.",
            "The real guidance state machine and codec are exercised; no direct Target/reference-bank construction is used.",
            "Synthetic projective diversity does not establish physical 3D, real phone motion, live guide usability, or anti-recapture security.",
            "The optional four retries reuse the zero-degree source with fixed warps; they model another guide attempt, not independent real observations.",
            "The actual first accepted pair determines the spatial flag. Baseline/candidate flag changes are reported and may affect verification.",
            "Old/new registration differ in input acquisition and reference count; this experiment does not isolate reference count alone.",
            "Fixed registration stills and all query scenarios come from one public dataset; no additional held-out deployment claim is made.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False,
                                      default=lambda value: value.item()), encoding="utf-8")
    for label, values in (("baseline", baseline), ("guided_registration", candidate)):
        print(label, values["registered"], values["actual_view_count_distribution"], values["scenario_counts"])
    print(json.dumps({key: value for key, value in result.items()
                      if key not in {"baseline", "guided_registration"}}, indent=2))


if __name__ == "__main__":
    main()
