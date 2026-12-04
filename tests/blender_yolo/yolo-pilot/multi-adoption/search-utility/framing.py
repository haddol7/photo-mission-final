"""Measure where the registered object appeared using only post-render pixel IDs."""
import hashlib
import json
import math
import statistics
from pathlib import Path

import numpy as np


HERE = Path(__file__).resolve().parent


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def measure(frame, target):
    path = HERE / frame['index_mask_path']
    assert sha(path) == frame['index_sha256']
    with np.load(path, allow_pickle=False) as arrays:
        ids = arrays['index']
    obj = next((obj for obj in frame['instances'] if obj['id'] == target), None)
    height, width = ids.shape
    assert (width, height) == (640, 480)
    pixels = (ids == obj['pass_index']) if obj else np.zeros_like(ids, dtype=bool)
    y, x = np.nonzero(pixels)
    if obj:
        assert x.size == obj['visible_pixels']
    if not x.size:
        return dict(visible_pixels=0, image_percent=0., center_distance_px=None)
    # IndexOB pixels span [i, i+1). The bounding box uses its exclusive upper edge.
    cx = (int(x.min()) + int(x.max()) + 1) / 2
    cy = (int(y.min()) + int(y.max()) + 1) / 2
    return dict(visible_pixels=int(x.size), image_percent=round(100*x.size/ids.size, 3),
                center_px=[cx, cy], center_distance_px=round(math.hypot(cx-width/2, cy-height/2), 3))


def main():
    manifest = HERE / 'manifest.json'
    data = json.loads(manifest.read_bytes())
    rows = {}
    for query in data['targets'][0]['queries']:
        if not query['frames']:
            continue
        target = query['target_id']
        frames = [measure(f, target) for f in query['frames']]
        distances = [f['center_distance_px'] for f in frames if f['center_distance_px'] is not None]
        rows[query['id']] = dict(
            target_id=target, frames=frames, visible_frames=len(distances),
            first_center_error_px=frames[0]['center_distance_px'],
            median_center_error_px=round(statistics.median(distances), 2) if distances else None,
            median_image_percent=statistics.median(f['image_percent'] for f in frames))
    result = dict(manifest_sha256=sha(manifest), protocol_sha256=sha(HERE/'PROTOCOL.md'),
                  width=640, height=480, queries=rows)
    (HERE/'framing.json').write_text(json.dumps(result, ensure_ascii=False, indent=1)+'\n', encoding='utf8')
    for name, row in rows.items():
        print(name, 'median center distance (px):', row['median_center_error_px'],
              'image coverage (%):', row['median_image_percent'])


if __name__ == '__main__':
    main()
