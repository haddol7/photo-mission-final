"""Use actual aiortc RTP and SCTP, the shipping CPU model and the unchanged Blender source."""
import asyncio
import json
from pathlib import Path
import sys
from uuid import uuid4

import cv2
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
from av import VideoFrame

base = Path(__file__).resolve().parent
sys.path.insert(0, str(base.parents[3] / "final_project/Edge_System"))
from transport import CaptureConnection


class Stream(VideoStreamTrack):
    def __init__(self, path):
        super().__init__()
        self.bgr = cv2.imread(str(path))

    async def recv(self):
        pts, time_base = await self.next_timestamp()
        frame = VideoFrame.from_ndarray(self.bgr, format="bgr24")
        frame.pts, frame.time_base = pts, time_base
        return frame


class TargetSource:
    async def call(self, method, url, **kwargs):
        assert method == "GET" and url == "local-target"
        return (base.parent / "bank-CokeCan.npz").read_bytes()


async def check(purpose):
    peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    queue = asyncio.Queue()
    opened = asyncio.Event()
    channel = peer.createDataChannel("mission")
    channel.on("open", opened.set)
    channel.on("message", lambda msg: queue.put_nowait(json.loads(msg)))
    src = Stream(base / "verified-rgb/two_center_day/000.png")
    peer.addTrack(src)
    await peer.setLocalDescription(await peer.createOffer())
    edge = CaptureConnection(TargetSource(), None, dict(id=uuid4(), purpose=purpose,
            target_url="local-target" if purpose=="verify" else None,
            offer=dict(type="offer", sdp=peer.localDescription.sdp)), RTCConfiguration(iceServers=[]))
    output = []
    async def response(test):
        async with asyncio.timeout(12):
            while True:
                message = await queue.get()
                if message.get("type") == "candidates":
                    output.append(message)
                    if test(message):
                        return message
    def control(**data):
        channel.send(json.dumps(data))
    analyse = None
    try:
        answer = await edge.create_answer()
        await peer.setRemoteDescription(RTCSessionDescription(sdp=answer.sdp, type=answer.type))
        await asyncio.wait_for(opened.wait(), 10)
        await edge.initialize_capture()
        control(type="search", enabled=True)
        await response(lambda m:m["mode"]=="search")
        analyse = asyncio.create_task(edge.capture_result())
        proposal = await response(lambda m:len(m["boxes"])>=2)
        control(type="select_candidate", source_frame_id=999999, id=1)
        await response(lambda m:m["code"]=="stale_selection")
        control(type="select_candidate", source_frame_id=proposal["source_frame_id"], id=proposal["boxes"][0]["id"])
        await response(lambda m:m["code"]=="selected")
        control(type="roi",x=.1,y=.2,w=.4,h=.4)
        await response(lambda m:m["region"]==[.1,.2,.4,.4])
        control(type="search",enabled=False)
        await response(lambda m:m["mode"]=="center")
        assert edge.frame_count > 0
        return dict(received_video_frames=edge.frame_count, events=output)
    finally:
        edge.remote_ended.set()
        if analyse:
            await asyncio.wait_for(analyse, 30)
        src.stop()
        await peer.close()
        await edge.connection.close()
        if edge.receive_task:
            await asyncio.gather(edge.receive_task, return_exceptions=True)


async def main():
    cv2.setNumThreads(2)
    result = {}
    for purpose in ("register", "verify"):
        result[purpose] = await check(purpose)
        print(purpose, result[purpose]["received_video_frames"],
              [(m["mode"], m["code"],len(m["boxes"])) for m in result[purpose]["events"]], flush=True)
    (base/"product-candidates-webrtc.json").write_text(json.dumps(result,indent=1,ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
