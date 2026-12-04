package com.haddol7.mission;

import android.content.Context;

import org.json.JSONObject;
import org.webrtc.Camera1Enumerator;
import org.webrtc.Camera2Enumerator;
import org.webrtc.CameraEnumerator;
import org.webrtc.CameraVideoCapturer;
import org.webrtc.CapturerObserver;
import org.webrtc.DataChannel;
import org.webrtc.DefaultVideoDecoderFactory;
import org.webrtc.DefaultVideoEncoderFactory;
import org.webrtc.EglBase;
import org.webrtc.IceCandidate;
import org.webrtc.JavaI420Buffer;
import org.webrtc.MediaConstraints;
import org.webrtc.MediaStream;
import org.webrtc.PeerConnection;
import org.webrtc.PeerConnectionFactory;
import org.webrtc.RendererCommon;
import org.webrtc.SdpObserver;
import org.webrtc.SessionDescription;
import org.webrtc.SurfaceTextureHelper;
import org.webrtc.SurfaceViewRenderer;
import org.webrtc.VideoFrame;
import org.webrtc.VideoSource;
import org.webrtc.VideoTrack;
import org.webrtc.YuvHelper;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Consumer;

final class LiveCamera implements AutoCloseable {
    interface Listener {
        void offer(String sdp);
        void connected();
        void frameSize(int width, int height);
        void message(JSONObject message);
        void failed(String message);
    }

    private final Listener listener;
    private final SurfaceViewRenderer preview;
    private final AtomicBoolean offerSent = new AtomicBoolean();
    private PeerConnectionFactory factory;
    private EglBase graphics;
    private CameraVideoCapturer camera;
    private SurfaceTextureHelper texture;
    private VideoSource source;
    private VideoTrack track;
    private volatile PeerConnection peer;
    private volatile DataChannel channel;
    private volatile boolean closed;
    private boolean previewInitialized;

    LiveCamera(SurfaceViewRenderer preview, Listener listener) {
        this.preview = preview;
        this.listener = listener;
    }

    void start(Context context, String iceUrl, String iceUsername, String iceCredential) {
        PeerConnectionFactory.initialize(PeerConnectionFactory.InitializationOptions
                .builder(context.getApplicationContext()).createInitializationOptions());
        graphics = EglBase.create();
        preview.init(graphics.getEglBaseContext(), new RendererCommon.RendererEvents() {
            @Override public void onFirstFrameRendered() {}

            @Override
            public void onFrameResolutionChanged(int width, int height, int rotation) {
                if (rotation % 180 == 0) listener.frameSize(width, height);
                else listener.frameSize(height, width);
            }
        });
        previewInitialized = true;
        preview.setMirror(false);
        preview.setScalingType(RendererCommon.ScalingType.SCALE_ASPECT_FIT);
        preview.setEnableHardwareScaler(false);
        factory = PeerConnectionFactory.builder()
                .setVideoEncoderFactory(new DefaultVideoEncoderFactory(graphics.getEglBaseContext(), true, false))
                .setVideoDecoderFactory(new DefaultVideoDecoderFactory(graphics.getEglBaseContext()))
                .createPeerConnectionFactory();

        List<PeerConnection.IceServer> servers = new ArrayList<>();
        if (!iceUrl.trim().isEmpty()) {
            servers.add(PeerConnection.IceServer.builder(iceUrl.trim())
                    .setUsername(iceUsername).setPassword(iceCredential).createIceServer());
        }
        PeerConnection.RTCConfiguration config = new PeerConnection.RTCConfiguration(servers);
        config.sdpSemantics = PeerConnection.SdpSemantics.UNIFIED_PLAN;
        peer = factory.createPeerConnection(config, observer);
        if (peer == null) throw new IllegalStateException("영상 연결을 만들 수 없습니다.");
        channel = peer.createDataChannel("mission", new DataChannel.Init());
        if (channel == null) throw new IllegalStateException("촬영 안내 연결을 만들 수 없습니다.");
        channel.registerObserver(dataObserver);

        camera = rearCamera(context);
        texture = SurfaceTextureHelper.create("MissionCamera", graphics.getEglBaseContext());
        if (texture == null) throw new IllegalStateException("카메라 화면을 만들 수 없습니다.");
        source = factory.createVideoSource(false);
        camera.initialize(texture, context, new UprightFrames(source.getCapturerObserver()));
        track = factory.createVideoTrack("mission-camera", source);
        track.addSink(preview);
        peer.addTrack(track, Collections.singletonList("mission-video"));
        camera.startCapture(1280, 720, 15);
        peer.createOffer(new SdpCallback(description ->
                peer.setLocalDescription(new SdpCallback(null, this::sendOfferWhenReady), description), null),
                new MediaConstraints());
    }

    private CameraVideoCapturer rearCamera(Context context) {
        CameraEnumerator enumerator = Camera2Enumerator.isSupported(context)
                ? new Camera2Enumerator(context) : new Camera1Enumerator(true);
        for (String name : enumerator.getDeviceNames()) {
            if (enumerator.isBackFacing(name)) {
                CameraVideoCapturer capturer = enumerator.createCapturer(name, cameraEvents);
                if (capturer != null) return capturer;
            }
        }
        for (String name : enumerator.getDeviceNames()) {
            CameraVideoCapturer capturer = enumerator.createCapturer(name, cameraEvents);
            if (capturer != null) return capturer;
        }
        throw new IllegalStateException("사용 가능한 카메라가 없습니다.");
    }

    private final CameraVideoCapturer.CameraEventsHandler cameraEvents =
            new CameraVideoCapturer.CameraEventsHandler() {
                @Override public void onCameraError(String message) { fail("카메라 오류가 발생했습니다."); }
                @Override public void onCameraDisconnected() { fail("카메라 연결이 끊겼습니다."); }
                @Override public void onCameraFreezed(String message) { fail("카메라가 응답하지 않습니다."); }
                @Override public void onCameraOpening(String name) {}
                @Override public void onFirstFrameAvailable() {}
                @Override public void onCameraClosed() {}
            };

    void acceptAnswer(String sdp) {
        PeerConnection current = peer;
        if (closed || current == null) return;
        current.setRemoteDescription(new SdpCallback(null, null),
                new SessionDescription(SessionDescription.Type.ANSWER, sdp));
    }

    boolean send(JSONObject data) {
        DataChannel current = channel;
        if (closed || current == null || current.state() != DataChannel.State.OPEN) return false;
        return current.send(new DataChannel.Buffer(ByteBuffer.wrap(
                data.toString().getBytes(StandardCharsets.UTF_8)), false));
    }

    private void sendOfferWhenReady() {
        PeerConnection current = peer;
        if (closed || current == null || current.iceGatheringState() != PeerConnection.IceGatheringState.COMPLETE) return;
        SessionDescription description = current.getLocalDescription();
        if (description != null && offerSent.compareAndSet(false, true)) listener.offer(description.description);
    }

    private void fail(String message) {
        if (!closed) listener.failed(message);
    }

    private final PeerConnection.Observer observer = new PeerConnection.Observer() {
        @Override public void onSignalingChange(PeerConnection.SignalingState state) {}
        @Override public void onIceConnectionChange(PeerConnection.IceConnectionState state) {
            if (state == PeerConnection.IceConnectionState.FAILED) fail("Edge에 연결할 수 없습니다.");
        }
        @Override public void onIceConnectionReceivingChange(boolean receiving) {}
        @Override public void onIceGatheringChange(PeerConnection.IceGatheringState state) {
            if (state == PeerConnection.IceGatheringState.COMPLETE) sendOfferWhenReady();
        }
        @Override public void onIceCandidate(IceCandidate candidate) {}
        @Override public void onIceCandidatesRemoved(IceCandidate[] candidates) {}
        @Override public void onAddStream(MediaStream stream) {}
        @Override public void onRemoveStream(MediaStream stream) {}
        @Override public void onDataChannel(DataChannel remoteChannel) {}
        @Override public void onRenegotiationNeeded() {}
    };

    private final DataChannel.Observer dataObserver = new DataChannel.Observer() {
        @Override public void onBufferedAmountChange(long previousAmount) {}
        @Override public void onStateChange() {
            DataChannel current = channel;
            if (!closed && current != null && current.state() == DataChannel.State.OPEN) listener.connected();
        }
        @Override public void onMessage(DataChannel.Buffer buffer) {
            if (closed || buffer.binary || buffer.data.remaining() > 32_768) return;
            try {
                byte[] bytes = new byte[buffer.data.remaining()];
                buffer.data.get(bytes);
                listener.message(new JSONObject(new String(bytes, StandardCharsets.UTF_8)));
            } catch (Exception ignored) {
                // A malformed guide must not replace the last valid capture state.
            }
        }
    };

    private final class SdpCallback implements SdpObserver {
        private final Consumer<SessionDescription> onCreated;
        private final Runnable onSet;

        SdpCallback(Consumer<SessionDescription> onCreated, Runnable onSet) {
            this.onCreated = onCreated;
            this.onSet = onSet;
        }

        @Override public void onCreateSuccess(SessionDescription sdp) {
            if (!closed && onCreated != null) onCreated.accept(sdp);
        }
        @Override public void onSetSuccess() {
            if (!closed && onSet != null) onSet.run();
        }
        @Override public void onCreateFailure(String error) { fail("영상 접속 정보를 생성할 수 없습니다."); }
        @Override public void onSetFailure(String error) { fail("영상 접속 정보를 적용할 수 없습니다."); }
    }

    private static final class UprightFrames implements CapturerObserver {
        private final CapturerObserver observer;

        UprightFrames(CapturerObserver observer) {
            this.observer = observer;
        }

        @Override public void onCapturerStarted(boolean started) { observer.onCapturerStarted(started); }
        @Override public void onCapturerStopped() { observer.onCapturerStopped(); }

        @Override public void onFrameCaptured(VideoFrame frame) {
            if (frame.getRotation() == 0) {
                observer.onFrameCaptured(frame);
                return;
            }
            VideoFrame.I420Buffer input = frame.getBuffer().toI420();
            if (input == null) return;
            JavaI420Buffer output = JavaI420Buffer.allocate(frame.getRotatedWidth(), frame.getRotatedHeight());
            try {
                // The Python receiver and preview use the same upright pixels, even when RTP rotation is ignored.
                YuvHelper.I420Rotate(input.getDataY(), input.getStrideY(), input.getDataU(), input.getStrideU(),
                        input.getDataV(), input.getStrideV(), output.getDataY(), output.getStrideY(),
                        output.getDataU(), output.getStrideU(), output.getDataV(), output.getStrideV(),
                        input.getWidth(), input.getHeight(), frame.getRotation());
                observer.onFrameCaptured(new VideoFrame(output, 0, frame.getTimestampNs()));
            } finally {
                output.release();
                input.release();
            }
        }
    }

    @Override
    public void close() {
        if (closed) return;
        closed = true;
        if (camera != null) {
            try {
                camera.stopCapture();
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
            }
            camera.dispose();
        }
        if (channel != null) {
            channel.unregisterObserver();
            channel.close();
            channel.dispose();
        }
        if (peer != null) peer.dispose();
        if (track != null) {
            track.removeSink(preview);
            track.dispose();
        }
        if (source != null) source.dispose();
        if (texture != null) texture.dispose();
        if (previewInitialized) preview.release();
        if (factory != null) factory.dispose();
        if (graphics != null) graphics.release();
    }
}
