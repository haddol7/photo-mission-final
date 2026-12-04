"""Compare the shipping CPU detector with the frozen PyTorch trial and exercise its wire messages."""
import asyncio
import hashlib
import json
from pathlib import Path
import sys
from uuid import uuid4

import cv2
from aiortc import RTCConfiguration
from av import VideoFrame

base = Path(__file__).resolve().parent
sys.path.insert(0, str(base.parents[3] / "final_project/Edge_System"))
from candidate_search import MODEL_DIGEST, load_detector, same_extent
from candidate_recommendation import overlap
from transport import CaptureConnection


def reference_boxes(raw):
    eligible = []
    for row in sorted(raw, key=lambda item: -item["conf"]):
        x, y, right, bottom = row["box"]
        if min(right-x, bottom-y) < .15:
            continue
        if not any(same_extent(row["box"], prev["box"]) for prev in eligible):
            eligible.append(row)
    return eligible[:12]


class LocalChannel:
    readyState = "open"

    def __init__(self):
        self.events = []

    def send(self, text):
        self.events.append(json.loads(text))


async def protocol(image):
    output = {}
    for role in ("register", "verify"):
        # Exercise the real aiortc control callback on actual webcam-format pixels.
        # The second role here is deliberately without a target to isolate selection.
        cap = CaptureConnection(None, None, dict(id=uuid4(), purpose=role, offer={}),
                                RTCConfiguration(iceServers=[]))
        cap.channel = LocalChannel()
        try:
            cap.on_message('{"type":"search","enabled":true}')
            now = asyncio.get_running_loop().time()
            await cap.find_candidates((4, now, VideoFrame.from_ndarray(image, format="bgr24")),
                                      cap.mode_revision)
            detections = cap.channel.events[-1]
            assert detections["mode"] == "search" and len(detections["boxes"]) >= 2
            cap.on_message('{"type":"select_candidate","source_frame_id":999,"id":1}')
            cap.on_message('{"type":"select_candidate","source_frame_id":4,"id":1}')
            cap.on_message('{"type":"roi","x":0.1,"y":0.2,"w":0.4,"h":0.4}')
            cap.on_message('{"type":"search","enabled":false}')
            assert [d["code"] for d in cap.channel.events[-4:]] == ["stale_selection", "selected", "selected", None]
            assert cap.channel.events[-1]["mode"] == "center"
            output[role] = cap.channel.events
        finally:
            await cap.connection.close()
    return output


def main():
    cv2.setNumThreads(2)
    detector = load_detector()
    target = json.loads((base/"manifest.json").read_bytes())["targets"][0]
    reference = json.loads((base/"detections.json").read_bytes())["frames"]
    rows = []
    for query in target["queries"]:
        for frame in query["frames"]:
            path = base / frame["path"]
            assert hashlib.sha256(path.read_bytes()).hexdigest() == frame["sha256"]
            image = cv2.imread(str(path))
            boxes = detector.detect(image)
            original = reference_boxes(reference[frame["sha256"]]["dets"])
            matches = []
            remaining = boxes.copy()
            for row in original:
                candidates = [x for x in remaining if x["label"] == row["cls"]]
                choice = max(candidates, key=lambda p: overlap(p["box"], row["box"]), default=None)
                if choice is not None:
                    iou = overlap(choice["box"], row["box"])
                    if iou > .99:
                        matches.append(iou)
                        remaining.remove(choice)
            rows.append(dict(query=query["id"], sha=frame["sha256"], pytorch=len(original),
                             opencv=len(boxes), matched=len(matches), min_iou=min(matches, default=None)))
    out = dict(model=MODEL_DIGEST, summary={k: sum(r[k] for r in rows) for k in ("pytorch","opencv","matched")},
               worst_iou=min(r["min_iou"] for r in rows if r["min_iou"] is not None),
               frames=rows, protocol=asyncio.run(protocol(cv2.imread(str(base/target["queries"][0]["frames"][0]["path"])))))
    (base/"product-detector-parity.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print(out["summary"], "frames",len(rows), "min IoU",out["worst_iou"])


if __name__ == "__main__":
    main()
