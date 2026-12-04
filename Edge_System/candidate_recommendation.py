"""Find a unique registered-object hint without changing the actual capture session."""
from dataclasses import dataclass, field
from hashlib import blake2s

import cv2
import numpy as np

from capture import Verification
from candidate_appearance import RegisteredSurface


def overlap(a, b):
    width = max(0., min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0., min(a[3], b[3]) - max(a[1], b[1]))
    intersection = width * height
    union = (a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1]) - intersection
    return intersection / union if union > 0 else 0.


@dataclass
class _Track:
    verifier: object
    box: tuple
    dx: int
    dy: int
    label: str
    patch: object
    conflicts: dict = field(default_factory=dict)
    veto: bool = False

    def follows(self, box, label, patch):
        iou = overlap(self.box, box)
        if label == self.label:
            return iou >= .35
        if iou < .55 or min(patch.std(), self.patch.std()) < 4:
            return False
        return cv2.matchTemplate(patch, self.patch, cv2.TM_CCOEFF_NORMED)[0, 0] >= .65

    def observe(self, image, timestamp, box, surface):
        rows, cols = image.shape[:2]
        if self.dx or self.dy:
            # The fixed translation retains real camera motion across a track.
            transform = np.float32([[1, 0, self.dx], [0, 1, self.dy]])
            image = cv2.warpAffine(image, transform, (cols, rows), flags=cv2.INTER_NEAREST)
        guide = self.verifier.observe(image, timestamp)
        lane = getattr(self.verifier, "primary", self.verifier)
        seg = getattr(lane, "last_segmentation", None)
        if seg is None or seg.bbox is None:
            return False, False
        x, y, w, h = seg.bbox
        x -= self.dx / cols
        y -= self.dy / rows
        consistent = overlap(box, (x, y, x+w, y+h)) >= .30
        if consistent and seg.valid and not self.veto:
            offset = np.array([self.dx / cols, self.dy / rows] * 2)
            hue = surface.novel_hue(image, seg.mask, offset + box)
            if hue is not None:
                digest = blake2s(image, digest_size=12).digest()
                self.veto = any(key != digest and min(abs(hue-k),36-abs(hue-k)) <= 2
                                for k, key in self.conflicts.items())
                self.conflicts[hue] = digest
        self.box = tuple(box)
        return consistent, consistent and guide.ready and not self.veto


class CandidateRecommendation:
    """A fresh visual verifier belongs to each unambiguous candidate trajectory."""

    def __init__(self, target):
        self.target = target
        self.surface = RegisteredSurface(target)
        self.tracks = []
        self.last_time = None
        self.shape = None

    def observe(self, bgr, timestamp, boxes):
        rows, cols = bgr.shape[:2]
        if (self.shape != (rows, cols) or self.last_time is None
                or not 0 < timestamp - self.last_time <= 2.0):
            self.tracks = []
        self.shape = (rows, cols)
        self.last_time = timestamp
        # Do not nominate a winner from only a subset of plausible objects.
        # A busy scene still offers manual selection of the displayed boxes.
        if not boxes or len(boxes) > 4:
            self.tracks = []
            return None
        patches = []
        for d in boxes:
            x,y,r,b = np.rint(np.clip(d['box'],0,1) * [cols,rows,cols,rows]).astype(int)
            patch = cv2.cvtColor(bgr[y:b,x:r], cv2.COLOR_BGR2GRAY)
            patches.append(cv2.resize(patch,(24,24),interpolation=cv2.INTER_AREA))
        predecessors = [[i for i,t in enumerate(self.tracks) if t.follows(d['box'],d['label'],patch)]
                        for d,patch in zip(boxes,patches)]
        next_tracks, matching_ids = [], []
        for detection, patch, previous in zip(boxes, patches, predecessors):
            box = detection["box"]
            if len(previous) == 1 and sum(previous[0] in ids for ids in predecessors) == 1:
                track = self.tracks[previous[0]]
            else:
                left, top, right, bottom = box
                aimed = left <= .5 <= right and top <= .5 <= bottom
                dx = 0 if aimed else round(cols * (.5 - (left+right)/2))
                dy = 0 if aimed else round(rows * (.5 - (top+bottom)/2))
                track = _Track(Verification(self.target), tuple(box), dx, dy, detection['label'], patch)
            consistent, ready = track.observe(bgr, timestamp, box, self.surface)
            track.label, track.patch = detection['label'], patch
            if consistent:
                next_tracks.append(track)
            if ready:
                matching_ids.append(detection["id"])
        self.tracks = next_tracks
        return matching_ids[0] if len(matching_ids) == 1 else None
