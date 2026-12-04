"""Run the Edge registration and verification states on official COIL-100 views."""

import argparse
import hashlib
import json
import re
import sys
import time
from collections import Counter
from functools import lru_cache
from pathlib import Path
from zipfile import ZipFile

import cv2
import numpy as np


REGISTRATION_ANGLES = (0, 355, 350, 345)
SCENARIOS = {
    "same_5_to_20_deg": (5, 10, 15, 20),
    "same_20_to_35_deg": (20, 25, 30, 35),
    "same_40_to_55_deg": (40, 45, 50, 55),
    "same_dimmer_composite": (5, 10, 15, 20),
    "different_similar_object": (5, 10, 15, 20),
    "different_random_object": (5, 10, 15, 20),
    "repeat_exact_reference_frame": (0, 0, 0, 0),
    "swap_target_during_capture": (5, 10, 5, 10, 15, 20),
}


class CoilImages:
    def __init__(self, archive):
        self.archive = archive
        self.index = {}
        for name in archive.namelist():
            match = re.fullmatch(r"obj(\d+)__(\d+)\.png", name.rsplit("/", 1)[-1])
            if match:
                self.index[tuple(map(int, match.groups()))] = name
        expected = {(i, angle) for i in range(1, 101) for angle in range(0, 360, 5)}
        if set(self.index) != expected:
            raise ValueError("Expected all 7,200 COIL-100 images")

    @lru_cache(maxsize=300)
    def raw(self, identity, angle):
        data = self.archive.read(self.index[identity, angle])
        result = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        if result is None:
            raise ValueError(f"Invalid image for object {identity}, {angle} degrees")
        return result

    def signature(self, identity):
        image = self.raw(identity, 0)
        nonzero = (image.max(axis=2) > 8).astype(np.uint8)
        thumbnail = cv2.resize(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), (12, 12), interpolation=cv2.INTER_AREA)
        color = cv2.calcHist([cv2.cvtColor(image, cv2.COLOR_BGR2HSV)], [0, 1], nonzero, [8, 4], [0, 180, 0, 256])
        return np.concatenate((thumbnail.ravel() / 255 / 12, color.ravel() / max(1, color.sum())))

    def frame(self, identity, angle, *, shift=0, dim=False):
        image = self.raw(identity, angle)
        mask = (image.max(axis=2) > 4).astype(np.uint8)
        rect = cv2.boundingRect(mask)
        height, width = image.shape[:2]
        # Keep a constant magnification across the real turntable views.
        canvas = np.full((320, 360, 3), 100, dtype=np.uint8)
        patch = cv2.resize(image, (204, 204), interpolation=cv2.INTER_CUBIC)
        alpha = cv2.resize(mask.astype(np.float32), (204, 204), interpolation=cv2.INTER_LINEAR)
        if not rect[2] or not rect[3] or height != 128 or width != 128:
            raise ValueError("Unexpected COIL image shape")
        if dim:
            patch = np.clip(patch.astype(np.float32) * 0.53, 0, 255).astype(np.uint8)
        x, y = 78 + shift, 58
        background = canvas[y:y + 204, x:x + 204]
        background[:] = np.rint(patch * alpha[..., None] + background * (1 - alpha[..., None]))
        return canvas


def run(images, capture):
    rng = np.random.default_rng(5671)
    identities = list(range(1, 101))
    signatures = np.stack([images.signature(i) for i in identities])
    totals = {scenario: Counter() for scenario in SCENARIOS}
    rows = []
    for identity in identities:
        feature_scores = np.linalg.norm(signatures - signatures[identity - 1], axis=1)
        feature_scores[identity - 1] = np.inf
        similar = int(np.argmin(feature_scores)) + 1
        other = int(rng.choice([candidate for candidate in identities if candidate != identity and candidate != similar]))
        registration = capture.Registration()
        guide = None
        registration_angles_used = []
        for index, angle in enumerate(REGISTRATION_ANGLES):
            guide = registration.observe(images.frame(identity, angle, shift=-23 - index * 3 if index else 0), index * 0.4)
            registration_angles_used.append(angle)
            if guide.ready:
                break
        result = registration.finish()
        row = {
            "target": identity, "similar_other": similar, "random_other": other,
            "registration": result.status, "registration_reason": result.reason,
            "registration_last_guide": guide.reason, "registration_angles": registration_angles_used,
            "verdicts": {},
        }
        rows.append(row)
        if result.target is None:
            for counts in totals.values():
                counts["not_registered"] += 1
            continue
        target = capture.Target.decode(result.target)
        row["reference_spatial"] = target.spatial
        for scenario, angles in SCENARIOS.items():
            state = capture.Verification(target)
            for index, angle in enumerate(angles):
                observed = identity
                if scenario == "different_similar_object" or (scenario == "swap_target_during_capture" and index >= 2):
                    observed = similar
                elif scenario == "different_random_object":
                    observed = other
                image = images.frame(observed, angle, dim=scenario == "same_dimmer_composite")
                state.observe(image, index * 0.31)
            judged = state.finish()
            totals[scenario][judged.status] += 1
            row["verdicts"][scenario] = {"status": judged.status, "reason": judged.reason, "metrics": judged.metrics}
    return {
        "objects": len(rows), "archive_images": len(images.index),
        "registered": sum(row["registration"] == "registered" for row in rows),
        "scenario_counts": {k: dict(v) for k, v in totals.items()}, "rows": rows,
    }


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
    with ZipFile(args.archive) as archive:
        result = run(CoilImages(archive), capture)
    with args.archive.open("rb") as archive:
        result["archive_sha256"] = hashlib.file_digest(archive, "sha256").hexdigest()
    result["source_sha256"] = hashes
    result["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    if hashes != {name: hashlib.sha256((args.edge_dir / name).read_bytes()).hexdigest() for name in hashes}:
        raise RuntimeError("Candidate code changed while the evaluation was running")
    with args.output.open("w", encoding="utf-8") as output:
        json.dump(result, output, indent=2, ensure_ascii=False, default=lambda x: x.item())
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, indent=2))


if __name__ == "__main__":
    main()
