"""Frozen RGB ALOI-ILL unseen-object benchmark with positive and negative submissions.

The first benchmark used identities divisible by five. This runner uses identities
whose remainder is one. Frame compositing tests the vision pipeline and does not
establish physical camera motion, real presence, or print/screen replay resistance.
"""

import argparse
import hashlib
import json
import re
import sys
import tarfile
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from benchmark_aloi_light import CONDITIONS, REGISTER_CONDITIONS, clip_for as grayscale_clip_for


NEGATIVE_CONDITIONS = CONDITIONS["single_lamp"]
SCENARIOS = (
    "single_lamp", "oblique_lamps", "different_similar_object",
    "different_random_object", "repeat_exact_reference_frame", "swap_target_during_capture",
)


def read_holdout(archive):
    selected = {condition for group in CONDITIONS.values() for condition in group}
    selected.update(REGISTER_CONDITIONS)
    groups = {}
    archive_images = 0
    for member in archive:
        match = re.fullmatch(r"png4/\d+/(\d+)_l([1-8])c([1-3])\.png", member.name)
        if not member.isfile() or not match:
            continue
        archive_images += 1
        identity, light, camera = map(int, match.groups())
        if identity % 5 != 1 or (light, camera) not in selected:
            continue
        with archive.extractfile(member) as source:
            image = cv2.imdecode(np.frombuffer(source.read(), np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError(f"Invalid ALOI image {member.name}")
        groups.setdefault(identity, {})[light, camera] = image
    if set(groups) != set(range(1, 1001, 5)):
        raise ValueError("Expected the frozen 200-object ALOI holdout")
    if any(set(stack) != selected for stack in groups.values()):
        raise ValueError("Incomplete ALOI holdout lighting/camera conditions")
    return archive_images, groups


def clip_for(image):
    return grayscale_clip_for(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY))


def scene(image, clip, dx=0):
    roi = image[clip]
    height, width = roi.shape[:2]
    zoom = 180 / max(height, width)
    patch = cv2.resize(roi, (round(width * zoom), round(height * zoom)), interpolation=cv2.INTER_CUBIC)
    output = np.full((310, 350, 3), 95, dtype=np.uint8)
    y, x = (output.shape[0] - patch.shape[0]) // 2, (output.shape[1] - patch.shape[1]) // 2 + dx
    destination = output[y:y + patch.shape[0], x:x + patch.shape[1]]
    np.copyto(destination, patch, where=(cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY) > 9)[..., None])
    return output


def visual_signature(image):
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    mask = (gray > 15).astype(np.uint8)
    thumbnail = cv2.resize(gray, (12, 12), interpolation=cv2.INTER_AREA).astype(np.float32)
    histogram = cv2.calcHist([gray], [0], mask, [16], [0, 256]).ravel()
    histogram /= max(float(histogram.sum()), 1)
    return np.concatenate((thumbnail.ravel() / (255 * 12), histogram))


def frozen_other_objects(identities, groups):
    signatures = np.stack([visual_signature(groups[identity][8, 1]) for identity in identities])
    rng = np.random.default_rng(5671)
    others = {}
    for index, identity in enumerate(identities):
        distance = np.linalg.norm(signatures - signatures[index], axis=1)
        distance[index] = np.inf
        similar = identities[int(np.argmin(distance))]
        random = int(rng.choice([other for other in identities if other not in {identity, similar}]))
        others[identity] = similar, random
    return others


def frames_for(scenario, identity, similar, random, groups, clips):
    if scenario in CONDITIONS:
        return [scene(groups[identity][condition], clips[identity]) for condition in CONDITIONS[scenario]]
    if scenario == "repeat_exact_reference_frame":
        first = scene(groups[identity][REGISTER_CONDITIONS[0]], clips[identity])
        return [first] * len(NEGATIVE_CONDITIONS)
    if scenario == "different_similar_object":
        sequence = [similar] * len(NEGATIVE_CONDITIONS)
    elif scenario == "different_random_object":
        sequence = [random] * len(NEGATIVE_CONDITIONS)
    else:
        sequence = [identity, identity, similar, similar, similar]
    return [scene(groups[other][condition], clips[other]) for other, condition in zip(sequence, NEGATIVE_CONDITIONS)]


def run(groups, capture):
    identities = sorted(groups)
    others = frozen_other_objects(identities, groups)
    clips = {identity: clip_for(groups[identity][8, 1]) for identity in identities}
    counts = {name: Counter() for name in SCENARIOS}
    rows = []
    for identity in identities:
        similar, random = others[identity]
        registration = capture.Registration()
        used = []
        for index, condition in enumerate(REGISTER_CONDITIONS):
            used.append(condition)
            frame = scene(groups[identity][condition], clips[identity], -25 if index else 0)
            guide = registration.observe(frame, index * 0.4)
            if guide.ready:
                break
        registered = registration.finish()
        row = {
            "target": identity, "similar_other": similar, "random_other": random,
            "registration": registered.status, "registration_conditions": used,
            "registration_last_guide": guide.reason, "verdicts": {},
        }
        rows.append(row)
        if registered.target is None:
            for counter in counts.values():
                counter["not_registered"] += 1
            continue
        target = capture.Target.decode(registered.target)
        row["reference_spatial"] = target.spatial
        for name in SCENARIOS:
            verification = capture.Verification(target)
            for index, frame in enumerate(frames_for(name, identity, similar, random, groups, clips)):
                verification.observe(frame, index * 0.31)
            result = verification.finish()
            counts[name][result.status] += 1
            row["verdicts"][name] = {
                "status": result.status, "reason": result.reason, "metrics": result.metrics,
            }
    return {
        "objects": len(rows), "registered": sum(row["registration"] == "registered" for row in rows),
        "scenario_counts": {name: dict(counter) for name, counter in counts.items()}, "rows": rows,
    }


def file_hash(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--edge-dir", type=Path, default=Path(__file__).resolve().parents[1] / "Edge_System")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    edge_dir = args.edge_dir.resolve()
    code_hashes = {source.name: file_hash(source) for source in sorted(edge_dir.glob("*.py"))}
    sys.path.insert(0, str(edge_dir))
    import capture

    cv2.setNumThreads(1)
    cv2.setRNGSeed(5671)
    with tarfile.open(args.archive) as archive:
        archive_images, groups = read_holdout(archive)
    result = run(groups, capture)
    if code_hashes != {source.name: file_hash(source) for source in sorted(edge_dir.glob("*.py"))}:
        raise RuntimeError("Candidate code changed while this held-out evaluation was running")
    result.update(
        cohort="ALOI RGB illumination, identity % 5 == 1, frozen before candidate evaluation",
        scenario_definition="benchmark_aloi_color_holdout.py",
        channels="PNG decoded BGR with original color channels retained",
        archive_images=archive_images,
        unique_sample_images=sum(len(stack) for stack in groups.values()),
        archive_sha256=file_hash(args.archive),
        source_sha256=code_hashes,
        harness_sha256=file_hash(Path(__file__)),
        limitations="composited still-image sequences; no physical camera, GPS or print/screen replay input",
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False, default=lambda x: x.item()), encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "rows"}, indent=2))


if __name__ == "__main__":
    main()
