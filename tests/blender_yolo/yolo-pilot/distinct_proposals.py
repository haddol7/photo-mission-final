"""Resolve nearly coincident boxes for the same patch before tracking candidates."""
import improved_candidates as candidate
import replay as lab


def same_extent(a, b):
    """Only collapse practically identical extents; normal overlap stays ambiguous."""
    if lab.iou(a, b) < .85:
        return False
    for axis in (0, 1):
        span = min(a[axis+2] - a[axis], b[axis+2] - b[axis])
        centers = abs((a[axis]+a[axis+2]) - (b[axis]+b[axis+2])) / 2
        if span <= 0 or centers > .075 * span:
            return False
    return True


def cluster(detections):
    kept, aliases = [], []
    for proposal in sorted(detections, key=lambda p: -p["conf"]):
        if min(lab.xywh(proposal["box"])[2:]) < .15:
            continue
        match = next((i for i, prior in enumerate(kept)
                      if same_extent(proposal["box"], prior["box"])), None)
        if match is None:
            kept.append(proposal)
        else:
            aliases.append(dict(cls=proposal["cls"], box=proposal["box"],
                                representative=kept[match]["box"]))
    return kept, aliases


def guided(target, frames, base, detections, control):
    inputs, aliases = {}, {}
    for frame in frames:
        key = frame["sha256"]
        raw = detections[key]
        kept, aliases[key] = cluster(raw["dets"])
        inputs[key] = {**raw, "dets": kept}
    result = candidate.guided(target, frames, base, inputs, control)
    for entry in result["trace"]:
        entry["duplicate_proposals"] = aliases[entry["sha256"]]
    return result
