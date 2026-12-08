"""Replay a constant-frame-rate camera video against an exported v4 target, offline.

Run in the edge virtualenv: python tests/replay_camera_identity.py TARGET.npz VIDEO.mp4
Add --track to test reference correspondence tracking; --freeze-at 3.75 repeats
one decoded frame while advancing the video clock. The service never imports this file.
"""
import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
from time import perf_counter

os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Edge_System"))

import cv2
import numpy as np

from capture import Target, Verification
from learned_identity import LearnedIdentity, geometry, photometric_support


@dataclass
class Sample:
    image: np.ndarray
    mask: np.ndarray
    bbox: tuple


class TrackedIdentity(LearnedIdentity):
    anchor = None

    def match(self, frame, segmentation, timestamp):
        direct = super().match(frame, segmentation, timestamp)
        if direct[0].confirmed:
            if self.latest.get("accepted"):
                index = direct[1]
                recovery = self.latest.get("extraction") == "aliked-weak-feature-recovery"
                model = self.recovery_model if recovery else self.model
                bank = self.recovery_references if recovery else self.references
                observed = model.extract(frame.image, segmentation)
                start, end, _ = model.correspondences(bank[index], observed)
                self.anchor = timestamp, index, bank[index], start, end, frame.gray
            else:
                self.anchor = None
            return direct
        if self.anchor is None:
            return direct
        captured, index, reference, start, end, gray = self.anchor
        if not 0 < timestamp - captured <= 1 or gray.shape != frame.gray.shape:
            self.anchor = None
            return direct
        scale = np.array(gray.shape[::-1], np.float32)
        original = np.ascontiguousarray(end * scale).reshape(-1, 1, 2)
        current, forward, _ = cv2.calcOpticalFlowPyrLK(gray, frame.gray, original, None)
        if current is None:
            return direct
        returned, backward, _ = cv2.calcOpticalFlowPyrLK(frame.gray, gray, current, None)
        if returned is None:
            return direct
        error = np.linalg.norm((returned - original).reshape(-1, 2), axis=1)
        points = current.reshape(-1, 2)
        pixels = np.rint(points).astype(int)
        valid = (forward.ravel() > 0) & (backward.ravel() > 0) & (error < 1.25)
        valid &= (pixels >= 0).all(1) & (pixels < scale).all(1)
        valid[valid] &= segmentation.mask[pixels[valid, 1], pixels[valid, 0]] > 0
        observed = Sample(frame.image, segmentation.mask, segmentation.bbox)
        start, end = start[valid], points[valid] / scale
        fit = geometry(reference, observed, start, end, None)
        if fit.confirmed:
            photo = photometric_support(reference, observed, start, end, fit.matrix)
            if photo["informative_patches"] >= 12 and photo["median_ncc"] >= .8:
                self.latest = dict(source="tracked-reference", reference=index,
                                   informative_patches=photo["informative_patches"], median_ncc=photo["median_ncc"])
                return fit, index, False, frame.features
        return direct


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("video", type=Path)
    parser.add_argument("--track", action="store_true")
    parser.add_argument("--frame-step", type=int, default=6)
    parser.add_argument("--freeze-at", type=float)
    args = parser.parse_args()
    target = Target.decode(args.target.read_bytes())
    if target.registration_revision != 4 or args.frame_step < 1:
        parser.error("Expected a v4 target and positive frame step")
    cv2.setNumThreads(2)
    engine = Verification(target)
    if args.track:
        engine.provider = TrackedIdentity(target, engine.primary)
        engine.secondary.identity_provider = engine.provider
    video = cv2.VideoCapture(str(args.video))
    fps = video.get(cv2.CAP_PROP_FPS)
    if not video.isOpened() or fps <= 0:
        parser.error("Cannot read video timing")
    frame_number, frozen, samples = -1, None, 0
    try:
        while video.grab():
            frame_number += 1
            if frame_number % args.frame_step:
                continue
            timestamp = frame_number / fps
            if args.freeze_at is not None and timestamp < args.freeze_at:
                continue
            ok, image = video.retrieve()
            if not ok:
                raise ValueError(f"Could not decode frame {frame_number}")
            if args.freeze_at is not None:
                if frozen is None:
                    frozen = image.copy()
                image = frozen
            started = perf_counter()
            guide = engine.observe(image, timestamp)
            outcome = engine.finish()
            samples += 1
            print(json.dumps(dict(frame=frame_number, seconds=timestamp, ready=guide.ready,
                                  status=outcome.status, guidance=guide.reason,
                                  elapsed=round(perf_counter()-started, 3)), ensure_ascii=False), flush=True)
            if guide.ready and outcome.status == "approved":
                break
    finally:
        video.release()
    if not samples:
        parser.error("No samples at the requested timestamps")


if __name__ == "__main__":
    main()
