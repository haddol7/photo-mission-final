"""Local, opt-in image evidence for frames passed to the verifier."""

from concurrent.futures import ThreadPoolExecutor
import json
import logging
from threading import BoundedSemaphore

import cv2
import numpy as np

from reference_images import unpack_reference


log = logging.getLogger(__name__)


def save_png(path, pixels):
    if not cv2.imwrite(str(path), pixels, [cv2.IMWRITE_PNG_COMPRESSION, 1]):
        raise OSError(f"Could not write {path}")


def foreground(image, mask):
    rgba = cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)
    rgba[mask == 0] = 0
    return rgba


class CaptureImages:
    def __init__(self, directory, target, artifact):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=False)
        (directory / "reference.npz").write_bytes(artifact)
        for index, reference in enumerate(target.reference_images):
            image, mask, _ = unpack_reference(reference)
            save_png(directory / f"reference-{index:02}.png", foreground(image, mask))
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="capture-images")
        self.slots = BoundedSemaphore(4)

    def record(self, frame_id, timestamp, image, capture, guide):
        primary = getattr(capture, "primary", capture)
        segmentation = getattr(primary, "last_segmentation", None)
        lanes = {}
        for name, lane in (("primary", primary), ("secondary", getattr(capture, "secondary", None))):
            if getattr(getattr(lane, "last_frame", None), "image", None) is not image:
                continue
            lanes[name] = {"matched": lane.currently_matched, "spatial": lane.spatial,
                           "matched_reference": lane.last_reference_index if lane.currently_matched else None}
        mask = segmentation.mask if segmentation is not None else None
        fields = dict(frame=frame_id, arrival_monotonic=timestamp, box=getattr(capture, "observed_region", None),
                      ready=guide.ready, guidance=guide.reason, lanes=lanes)
        # Backpressure keeps every analyzed frame without an unbounded image queue.
        self.slots.acquire()
        self.worker.submit(self._write, image, mask, fields)

    def _write(self, image, mask, fields):
        try:
            stem = f"frame-{fields['frame']:06}"
            fields["raw"] = stem + ".png"
            save_png(self.directory / fields["raw"], image)
            if mask is not None:
                fields["foreground"] = stem + "-foreground.png"
                save_png(self.directory / fields["foreground"], foreground(image, mask))
                fields["mask"] = stem + "-mask.png"
                save_png(self.directory / fields["mask"], np.where(mask != 0, 255, 0).astype(np.uint8))
            with (self.directory / "frames.jsonl").open("a", encoding="utf-8") as handle:
                print(json.dumps(fields, ensure_ascii=False), file=handle)
            log.info("session=%s capture_image=%s", self.directory.name, fields["raw"])
        except (OSError, ValueError, cv2.error):
            log.exception("session=%s failed to save frame=%s", self.directory.name, fields["frame"])
        finally:
            self.slots.release()

    def close(self):
        self.worker.shutdown(wait=True)
