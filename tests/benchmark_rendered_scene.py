"""Run the actual capture pipeline on rendered outdoor 3D camera sequences.

The renderer supplies a frozen JSON manifest and RGB frames. Object IDs, depth,
camera poses and masks may be recorded as evaluation metadata, but are never
passed to Registration or Verification. This is a virtual-scene experiment, not
physical phone capture or proof that an object was reconstructed from photos.

Manifest version 1::

    {
      "schema_version": 1,
      "scene": {"name": "outdoor-scene", "assets": [], "renderer": "..."},
      "registration_roi": [0.2, 0.2, 0.6, 0.6],
      "targets": [{
        "id": "target-a",
        "registration": [
          {"path": "rgb/a/reg/000.png", "timestamp": 0.0},
          {"path": "rgb/a/reg/001.png", "timestamp": 0.5}
        ],
        "queries": [{
          "id": "near-day", "label": "same_instance", "condition": "near_day",
          "frames": [
            {"path": "rgb/a/near/000.png", "timestamp": 0.0},
            {"path": "rgb/a/near/001.png", "timestamp": 0.5}
          ]
        }]
      }]
    }

Each sequence needs at least two frames with strictly increasing timestamps.
Normal query decoded RGB pixels must be disjoint from all registration pixels,
including images with different container metadata or lossless encodings. Replay
cases intentionally may reuse registration RGB. Paths resolve under the manifest
directory. The supplied ROI is one fixed framing region shared by all targets.
"""

import argparse
import hashlib
import json
import math
import os
import platform
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

from benchmark_multiview_coil import file_hash, load_engine


LABELS = {
    "same_instance", "different_instance", "target_absent", "replay",
    "print_replay", "screen_replay", "insufficient_motion",
}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}


def engine_source_hashes(directory):
    names = ["capture.py", "matching.py"]
    names += [name for name in ("foreground.py", "object_matching.py", "registration_quality.py",
                               "parallax.py", "reference_images.py", "learned_matching.py",
                               "photometric.py", "learned_identity.py", "object_capture.py", "fusion_capture.py")
              if (directory / name).is_file()]
    return {name: file_hash(directory / name) for name in names}


def frozen_model_metadata(value, label):
    """Snapshot claims so a cached dictionary cannot mutate a previous audit."""
    if not isinstance(value, dict):
        raise RuntimeError(f"{label} model provenance must be a dictionary")
    try:
        return json.loads(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError) as error:
        raise RuntimeError(f"{label} model provenance must contain finite JSON values") from error


def python_source_tree_hash(directory):
    """Fingerprint installed Python source independently of metadata caches."""
    digest = hashlib.sha256()
    directory = Path(directory)
    files = sorted(directory.rglob("*.py"))
    if not files:
        raise RuntimeError("Learned model source directory has no Python files")
    for path in files:
        digest.update(path.relative_to(directory).as_posix().encode("utf-8")
                      + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest(), len(files)


def learned_runtime_artifacts(module):
    """Audit optional learned checkpoints and their installed source revision.

    model_provenance() should return checkpoints={name:{path,sha256}}, plus
    source_commit, source_path and source_sha256. No checkpoint declaration
    means this optional runtime is disabled and the SAM-only contract applies.
    """
    provenance = getattr(module, "model_provenance", None)
    if not callable(provenance):
        return None
    metadata = frozen_model_metadata(provenance(), "Learned matcher")
    checkpoints = metadata.get("checkpoints")
    if not checkpoints:
        return None
    if isinstance(checkpoints, list):
        entries = {}
        for index, entry in enumerate(checkpoints):
            if not isinstance(entry, dict):
                raise RuntimeError("Learned matcher checkpoint entries must be dictionaries")
            name = entry.get("name", str(index))
            if name in entries:
                raise RuntimeError("Learned matcher checkpoint names must be unique")
            entries[name] = entry
    elif isinstance(checkpoints, dict):
        entries = checkpoints
    else:
        raise RuntimeError("Learned matcher checkpoints must be a dictionary or list")
    actual = {}
    for name, entry in sorted(entries.items()):
        if not isinstance(entry, dict) or not entry.get("path"):
            raise RuntimeError("Learned matcher checkpoint requires a local path and SHA256")
        path = Path(entry["path"]).resolve()
        if not path.is_file():
            raise RuntimeError("Learned matcher checkpoint is missing before evaluation: " + str(name))
        digest = file_hash(path)
        if entry.get("sha256") != digest:
            raise RuntimeError("Learned matcher checkpoint does not match its declared SHA256: " + str(name))
        actual[name] = {"actual_file_path": str(path), "actual_file_sha256": digest,
                        "actual_file_bytes": path.stat().st_size}
    source_path = metadata.get("source_path", metadata.get("package_path", metadata.get("installed_package")))
    declared_source = metadata.get("source_sha256", metadata.get("source_tree_sha256", metadata.get("installed_python_tree_sha256")))
    commit = metadata.get("source_commit")
    if (not isinstance(commit, str) or len(commit) != 40
            or any(letter not in "0123456789abcdefABCDEF" for letter in commit)):
        raise RuntimeError("Learned matcher must declare its pinned 40-character source commit")
    if not source_path:
        raise RuntimeError("Learned matcher must declare its installed source path")
    directory = Path(source_path).resolve()
    if directory.is_file():
        directory = directory.parent
    if not directory.is_dir():
        raise RuntimeError("Learned matcher installed source directory is missing")
    source_digest, count = python_source_tree_hash(directory)
    if declared_source != source_digest:
        raise RuntimeError("Learned matcher installed Python source does not match its declared SHA256")
    return {"declared": metadata, "actual_checkpoints": actual,
            "actual_source_path": str(directory), "actual_source_sha256": source_digest,
            "actual_source_python_files": count, "declared_source_commit": commit}


def runtime_artifacts(capture):
    """Record local model provenance without exposing unrelated environment."""
    modules = getattr(capture, "__benchmark_dependency_modules__", {})
    foreground = modules.get("foreground")
    artifacts = {}
    if foreground is not None:
        provenance = getattr(foreground, "model_provenance", None)
        if not callable(provenance):
            raise RuntimeError("Foreground engine must expose local model_provenance()")
        metadata = frozen_model_metadata(provenance(), "Foreground")
        # Make an independent digest rather than trusting a cached model claim.
        path = Path(metadata["path"]).resolve() if metadata.get("path") else None
        digest = file_hash(path) if path is not None and path.is_file() else None
        effective = os.environ.get("PHOTO_MISSION_SEGMENTER", "mobile_sam")
        if effective != "grabcut" and digest is None:
            raise RuntimeError("Foreground model checkpoint is missing before evaluation")
        if metadata.get("sha256") != digest:
            raise RuntimeError("Foreground model checkpoint does not match its declared SHA256")
        artifacts["foreground"] = {"declared": metadata, "actual_file_sha256": digest,
                                   "actual_file_path": str(path) if path is not None else None,
                                   "effective_segmenter": effective,
                                   "cache_enabled": bool(os.environ.get("PHOTO_MISSION_SEGMENT_CACHE"))}
    learned = modules.get("learned_matching")
    if learned is not None:
        learned_artifacts = learned_runtime_artifacts(learned)
        if learned_artifacts is not None:
            artifacts["learned_matching"] = learned_artifacts
    return artifacts


def decoded_frame_fingerprint(path):
    """Fingerprint exactly the BGR uint8 input that image_at sends to the engine.

    Only the hash and dimensions survive this call. No decoded image cache is
    retained, so preflight memory does not grow with the number of frames.
    """
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"Could not decode RGB frame {path}")
    if image.dtype != np.uint8 or image.ndim != 3 or image.shape[2] != 3:
        raise ValueError(f"Expected a decoded BGR uint8 frame: {path}")
    image = np.ascontiguousarray(image)
    height, width, channels = image.shape
    digest = hashlib.sha256(f"BGR|uint8|{height}|{width}|{channels}\0".encode("ascii"))
    digest.update(memoryview(image).cast("B"))
    return {
        "sha256": digest.hexdigest(), "width": width, "height": height,
        "channels": channels, "dtype": "uint8", "color_order": "BGR",
    }


def validate_sequence(frames, base, files, decoded_frames, context):
    if not isinstance(frames, list) or len(frames) < 2:
        raise ValueError(f"{context}: at least two frames are required")
    last_time = -math.inf
    for frame in frames:
        if not isinstance(frame, dict) or not isinstance(frame.get("path"), str):
            raise ValueError(f"{context}: each frame needs a relative path")
        timestamp = frame.get("timestamp")
        if (not isinstance(timestamp, (int, float)) or isinstance(timestamp, bool)
                or not math.isfinite(timestamp) or timestamp < 0 or timestamp <= last_time):
            raise ValueError(f"{context}: timestamps must be finite, nonnegative and increasing")
        last_time = timestamp
        path = (base / frame["path"]).resolve()
        if not path.is_relative_to(base) or path.suffix.lower() not in IMAGE_SUFFIXES:
            raise ValueError(f"{context}: RGB frames must be image files inside the manifest directory")
        if not path.is_file():
            raise ValueError(f"{context}: missing frame {path}")
        if path not in files:
            files[path] = file_hash(path)
            decoded_frames[path] = decoded_frame_fingerprint(path)
        if frame.get("sha256") not in (None, files[path]):
            raise ValueError(f"{context}: frame hash mismatch {path.name}")


def validate_manifest(manifest, base, decoded_frames=None):
    if manifest.get("schema_version") != 1:
        raise ValueError("Unsupported rendered-scene manifest version")
    if not isinstance(manifest.get("scene"), dict):
        raise ValueError("Scene provenance must be recorded in scene")
    targets = manifest.get("targets")
    if not isinstance(targets, list) or not targets:
        raise ValueError("At least one target is required")
    roi = manifest.get("registration_roi", [0.2, 0.2, 0.6, 0.6])
    if (not isinstance(roi, list) or len(roi) != 4
            or any(not isinstance(value, (int, float)) or not math.isfinite(value) for value in roi)):
        raise ValueError("registration_roi must be four finite values")
    x, y, width, height = roi
    if x < 0 or y < 0 or width < 0.15 or height < 0.15 or x + width > 1 or y + height > 1:
        raise ValueError("registration_roi is outside the frame or too small")
    if decoded_frames is None:
        decoded_frames = {}
    else:
        decoded_frames.clear()
    files, ids, registration_hashes = {}, set(), set()
    for target in targets:
        identity = target.get("id")
        if not isinstance(identity, str) or not identity or identity in ids:
            raise ValueError("Target IDs must be unique nonempty strings")
        ids.add(identity)
        validate_sequence(target.get("registration"), base, files, decoded_frames,
                          f"{identity}/registration")
        for frame in target["registration"]:
            registration_hashes.add(decoded_frames[(base / frame["path"]).resolve()]["sha256"])
        queries, query_ids = target.get("queries"), set()
        if not isinstance(queries, list) or not queries:
            raise ValueError(f"{identity}: at least one query is required")
        for query in queries:
            query_id = query.get("id")
            if not isinstance(query_id, str) or not query_id or query_id in query_ids:
                raise ValueError(f"{identity}: query IDs must be unique nonempty strings")
            query_ids.add(query_id)
            if query.get("label") not in LABELS:
                raise ValueError(f"{identity}/{query_id}: unsupported ground-truth label")
            if not isinstance(query.get("condition"), str) or not query["condition"]:
                raise ValueError(f"{identity}/{query_id}: condition is required")
            validate_sequence(query.get("frames"), base, files, decoded_frames,
                              f"{identity}/{query_id}")
    # Compare decoded pixels, not file bytes: different PNG compression or
    # metadata can change a file SHA without creating a new RGB observation.
    for target in targets:
        for query in target["queries"]:
            if query["label"] == "same_instance":
                shared = [frame["path"] for frame in query["frames"]
                          if decoded_frames[(base / frame["path"]).resolve()]["sha256"]
                          in registration_hashes]
                if shared:
                    raise ValueError(
                        f"{target['id']}/{query['id']}: normal query reuses decoded registration RGB: {shared}"
                    )
    return tuple(roi), files


def image_at(base, frame):
    image = cv2.imread(str(base / frame["path"]), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"Could not decode RGB frame {frame['path']}")
    return image


def view_count(state):
    if hasattr(state, "views"):
        return len(state.views)
    if getattr(state, "ready_target", None) is not None:
        return len(state.ready_target.views)
    return int(getattr(state, "view", None) is not None)


def observe_sequence(state, frames, base, registration=False):
    trace = []
    for frame in frames:
        # This explicit call boundary intentionally excludes renderer metadata.
        image = image_at(base, frame)
        before = view_count(state) if registration else None
        started = time.perf_counter()
        guide = state.observe(image, float(frame["timestamp"]))
        elapsed = (time.perf_counter() - started) * 1000
        entry = {
            "path": frame["path"], "timestamp": frame["timestamp"],
            "direction": guide.direction, "reason": guide.reason,
            "ready": bool(guide.ready), "processing_ms": round(elapsed, 3),
        }
        if registration:
            after = view_count(state)
            entry.update(views=after, accepted=after > before)
        trace.append(entry)
    return trace


def enroll(capture, target_spec, base, roi, seed):
    # Reset the same public seed for every case. Evaluation IDs and ground truth
    # must not change even the random state used by feature geometry estimation.
    cv2.setRNGSeed(seed)
    state = capture.Registration()
    state.set_region(roi)
    trace = observe_sequence(state, target_spec["registration"], base, registration=True)
    outcome = state.finish()
    result = {
        "status": outcome.status, "reason": outcome.reason,
        "metrics": outcome.metrics, "trace": trace,
        "attempted_frames": len(trace),
    }
    if outcome.target is None:
        return None, result
    # The only target comes from actual Registration.finish(), never object IDs.
    decoded = capture.Target.decode(outcome.target)
    roundtrip = capture.Target.decode(decoded.encode())
    if (len(decoded.views), decoded.spatial) != (len(roundtrip.views), roundtrip.spatial):
        raise AssertionError("Target metadata changed in codec roundtrip")
    result.update(
        actual_views=len(roundtrip.views), reference_spatial=bool(roundtrip.spatial),
        artifact_bytes=len(outcome.target), artifact_sha256=hashlib.sha256(outcome.target).hexdigest(),
        codec_roundtrip=True,
    )
    return roundtrip, result


def evaluate(capture, manifest, base, roi, seed):
    rows = []
    by_condition, by_label = defaultdict(Counter), defaultdict(Counter)
    for target_spec in manifest["targets"]:
        target, registration = enroll(capture, target_spec, base, roi, seed)
        row = {"target": target_spec["id"], "registration": registration, "queries": {}}
        rows.append(row)
        for query in target_spec["queries"]:
            if target is None:
                result = {"status": "not_registered", "reason": registration["reason"], "trace": []}
            else:
                cv2.setRNGSeed(seed)
                state = capture.Verification(target)
                trace = observe_sequence(state, query["frames"], base)
                verdict = state.finish()
                result = {
                    "status": verdict.status, "reason": verdict.reason,
                    "metrics": verdict.metrics, "trace": trace,
                }
            result.update(
                label=query["label"], condition=query["condition"],
                expected="approve" if query["label"] == "same_instance" else "do_not_approve",
            )
            row["queries"][query["id"]] = result
            by_condition[query["condition"]][result["status"]] += 1
            by_label[query["label"]][result["status"]] += 1
    positives, negatives = Counter(), Counter()
    for label, counts in by_label.items():
        (positives if label == "same_instance" else negatives).update(counts)
    negative_evaluated = sum(count for status, count in negatives.items() if status != "not_registered")
    processing = [frame["processing_ms"] for row in rows for frame in row["registration"]["trace"]]
    processing += [frame["processing_ms"] for row in rows for query in row["queries"].values()
                   for frame in query["trace"]]
    return {
        "targets_attempted": len(rows),
        "registered": sum(row["registration"]["status"] == "registered" for row in rows),
        "positive_attempts_including_unregistered": sum(positives.values()),
        "positive_approved": positives["approved"],
        "negative_attempts_including_unregistered": sum(negatives.values()),
        "negative_evaluated": negative_evaluated,
        "negative_not_evaluated_due_registration": negatives["not_registered"],
        "negative_approved": negatives["approved"],
        "counts_by_condition": {name: dict(counts) for name, counts in by_condition.items()},
        "counts_by_label": {name: dict(counts) for name, counts in by_label.items()},
        "processing_ms_excluding_decode": {
            "p50": round(float(np.percentile(processing, 50)), 3),
            "p95": round(float(np.percentile(processing, 95)), 3),
            "max": max(processing),
        },
        "rows": rows,
    }


def paired_results(baseline, candidate):
    old = {row["target"]: row for row in baseline["rows"]}
    new = {row["target"]: row for row in candidate["rows"]}
    common = [identity for identity in old if old[identity]["registration"]["status"] == "registered"
              and new[identity]["registration"]["status"] == "registered"]
    results = []
    for indexed in (old, new):
        positive, negative = Counter(), Counter()
        for identity in common:
            for query in indexed[identity]["queries"].values():
                (positive if query["label"] == "same_instance" else negative)[query["status"]] += 1
        results.append({"positive_counts": dict(positive), "negative_counts": dict(negative)})
    return {"common_registered_targets": common, "paired_counts": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--edge-dir", type=Path, default=Path(__file__).resolve().parents[1] / "Edge_System")
    parser.add_argument("--baseline-dir", type=Path)
    parser.add_argument("--seed", type=int, default=5671)
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not 0 <= args.seed <= 0x7FFFFFFF:
        parser.error("--seed must be in the range 0..2147483647")
    if sys.platform != "linux" or sys.prefix == sys.base_prefix or Path(sys.prefix).is_relative_to("/mnt"):
        raise RuntimeError("Run this benchmark in the Linux project virtualenv inside WSL2 Ubuntu")
    path = args.manifest.resolve()
    manifest_hash = file_hash(path)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    decoded_frames = {}
    roi, files = validate_manifest(manifest, path.parent, decoded_frames)
    if args.validate_only:
        print(json.dumps({"valid": True, "targets": len(manifest["targets"]),
                          "unique_rgb_files": len(files),
                          "unique_decoded_rgb_frames": len({item["sha256"] for item in decoded_frames.values()}),
                          "decoded_pixel_format": "BGR uint8; dimensions included in SHA256",
                          "manifest_sha256": manifest_hash}))
        return
    if args.output is None:
        parser.error("--output is required unless --validate-only is used")
    directories = {"candidate": args.edge_dir.resolve()}
    if args.baseline_dir is not None:
        directories = {"baseline": args.baseline_dir.resolve(), **directories}
    hashes = {label: engine_source_hashes(directory)
              for label, directory in directories.items()}
    helper = Path(__file__).with_name("benchmark_multiview_coil.py")
    harness_hashes = {name.name: file_hash(name) for name in (Path(__file__), helper)}
    cv2.setNumThreads(1)
    started = time.perf_counter()
    runs = {}
    artifacts = {}
    for label, directory in directories.items():
        capture, _ = load_engine(directory, f"rendered_scene_{label}")
        artifacts[label] = runtime_artifacts(capture)
        runs[label] = evaluate(capture, manifest, path.parent, roi, args.seed)
        if artifacts[label] != runtime_artifacts(capture):
            raise RuntimeError("Local model checkpoint or configuration changed during evaluation")
    if manifest_hash != file_hash(path) or any(digest != file_hash(image) for image, digest in files.items()):
        raise RuntimeError("Render input changed while the experiment was running")
    for label, directory in directories.items():
        if hashes[label] != engine_source_hashes(directory):
            raise RuntimeError("Evaluation source changed during the experiment")
    if harness_hashes != {name.name: file_hash(name) for name in (Path(__file__), helper)}:
        raise RuntimeError("Benchmark harness changed during the experiment")
    result = {
        "protocol": "Frozen outdoor 3D renders through real Registration.finish and Verification",
        "input_manifest": str(path), "manifest_sha256": manifest_hash,
        "scene": manifest["scene"], "registration_roi": roi,
        "image_sha256": {str(image.relative_to(path.parent)): digest for image, digest in files.items()},
        "decoded_pixel_sha256": {
            str(image.relative_to(path.parent)): item["sha256"] for image, item in decoded_frames.items()
        },
        "decoded_image_sizes": {
            str(image.relative_to(path.parent)): {
                key: item[key] for key in ("width", "height", "channels", "dtype", "color_order")
            } for image, item in decoded_frames.items()
        },
        "source_sha256": hashes, "harness_sha256": harness_hashes,
        "runtime_artifacts": artifacts,
        "versions": {"python": sys.version, "opencv": cv2.__version__, "platform": platform.platform()},
        "seed": args.seed, "runs": runs,
        "elapsed_seconds": round(time.perf_counter() - started, 3),
        "limitations": [
            "Rendered 3D camera motion is not an actual phone or outdoor field measurement.",
            "Depth, pose, masks and object identities are evaluation metadata, never recognition input.",
            "Only RGB and timestamps, plus one fixed registration ROI, enter the tested engine.",
            "The same fixed RNG seed is reset for every registration and query, independently of evaluation IDs.",
            "Enrollment failures stay in normal-attempt denominators; negative unevaluated cases are explicit.",
            "A few registered scenes do not establish accuracy over arbitrary objects, lighting or physical replay attacks.",
        ],
    }
    if "baseline" in runs:
        result["paired"] = paired_results(runs["baseline"], runs["candidate"])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    summary = {label: {name: value for name, value in run.items() if name != "rows"}
               for label, run in runs.items()}
    print(json.dumps({"output": str(args.output), "runs": summary,
                      "elapsed_seconds": result["elapsed_seconds"]}, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
