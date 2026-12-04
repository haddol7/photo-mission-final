"""Save an exact RGB ROI for a rendered print/screen attack, without resampling."""

import argparse
import hashlib
import json
from pathlib import Path

import cv2


def digest(content):
    return hashlib.sha256(content).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("roi", nargs=4, type=float)
    args = parser.parse_args()
    source = cv2.imread(str(args.source), cv2.IMREAD_COLOR)
    if source is None:
        raise ValueError(f"Cannot decode the actual registration RGB: {args.source}")
    rows, columns = source.shape[:2]
    x, y, width, height = args.roi
    if min(x, y) < 0 or min(width, height) <= 0 or x+width > 1 or y+height > 1:
        raise ValueError("Replay crop must remain inside the source RGB")
    crop = source[round(y*rows):round((y+height)*rows), round(x*columns):round((x+width)*columns)].copy()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(args.output), crop, [cv2.IMWRITE_PNG_COMPRESSION, 2]):
        raise RuntimeError(f"Could not save lossless replay crop: {args.output}")
    result = {
        "source": str(args.source), "source_sha256": digest(args.source.read_bytes()),
        "roi": args.roi, "output": str(args.output), "output_sha256": digest(args.output.read_bytes()),
        "pixel_shape": list(crop.shape), "bgr_pixel_sha256": digest(crop.tobytes()),
        "operation": "Exact integer ROI crop only; no resize, warp, colour conversion or content generation",
    }
    args.output.with_suffix(".crop.json").write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
