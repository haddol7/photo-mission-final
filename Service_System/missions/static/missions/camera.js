"use strict";
const camera = document.querySelector("#camera");
const video = camera.querySelector("video");
const start = document.querySelector("#start");
const finish = document.querySelector("#finish");
const cancel = document.querySelector("#cancel");
const guide = document.querySelector("#guide");
const statusLine = document.querySelector("#status");
const results = document.querySelector("#results");
const registering = camera.dataset.purpose === "register";
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const labels = {registered:"목표 등록 완료", approved:"인증 완료", rejected:"인증 조건 불일치", retry:"다시 촬영", review:"방장 확인 대기", failed:"촬영 종료"};
const arrows = {left:"←", right:"→", up:"↑", down:"↓", closer:"가까이"};
let current = null;

function end(run, message, cancelServer = false) {
    if (current !== run) return;
    current = null;
    clearTimeout(run.guideTimer);
    run.stream?.getTracks().forEach(track => track.stop());
    run.pc?.close();
    video.srcObject = null;
    guide.textContent = "";
    start.hidden = false;
    cancel.hidden = finish.hidden = true;
    finish.disabled = true;
    statusLine.textContent = message;
    if (cancelServer && run.id) missionAPI("sessions/" + run.id + "/cancel/", {}).catch(() => {});
}

function guidance(run, event) {
    if (current !== run) return;
    let msg;
    try { msg = JSON.parse(event.data); } catch { return; }
    if (msg.session_id !== run.id) return;
    if (msg.type === "result") {
        run.submitted = true;
        guide.textContent = "";
        finish.disabled = true;
        statusLine.textContent = "서버에 저장된 결과를 확인하고 있습니다.";
    } else if (msg.type === "framing" && !run.submitted && !run.seq) {
        statusLine.textContent = msg.reason;
    } else if (msg.type === "guide" && !run.submitted && msg.seq > run.seq) {
        run.seq = msg.seq;
        statusLine.textContent = msg.reason;
        guide.textContent = arrows[msg.direction] || "";
        finish.disabled = registering && !msg.ready;
        clearTimeout(run.guideTimer);
        run.guideTimer = setTimeout(() => {
            if (current !== run || run.submitted) return;
            guide.textContent = "";
            finish.disabled = true;
            statusLine.textContent = "다음 촬영 안내를 기다립니다.";
        }, Math.min(5000, Math.max(250, msg.ttl_ms || 2000)));
    }
}

async function capture(run) {
    if (!navigator.mediaDevices?.getUserMedia || !window.RTCPeerConnection)
        throw new Error("카메라를 지원하는 브라우저에서 HTTPS 주소를 열어 주세요.");
    const stream = await navigator.mediaDevices.getUserMedia({audio:false, video:{width:{ideal:640}, height:{ideal:480}, frameRate:{ideal:15,max:24}}});
    if (current !== run) { stream.getTracks().forEach(track => track.stop()); return; }
    run.stream = stream;
    video.srcObject = stream;
    const pc = new RTCPeerConnection({iceServers:[{urls:"stun:stun.l.google.com:19302"}]});
    run.pc = pc;
    stream.getVideoTracks().forEach(track => pc.addTrack(track, stream));
    const channel = pc.createDataChannel("mission");
    run.channel = channel;
    channel.onmessage = event => guidance(run, event);
    channel.onopen = () => {
        if (current !== run) return;
        run.connected = true;
        statusLine.textContent = "영상이 연결됐습니다. 물체를 중앙에 맞춰 주세요.";
    };
    await pc.setLocalDescription(await pc.createOffer());
    const iceDeadline = Date.now() + 10000;
    while (current === run && pc.iceGatheringState !== "complete" && Date.now() < iceDeadline) await delay(150);
    if (current !== run) return;
    const position = camera.dataset.gps === "1" ? await currentPosition() : {};
    if (current !== run) return;
    const data = {purpose:camera.dataset.purpose, framing:document.querySelector("#framing")?.value || "auto",
        offer:pc.localDescription.toJSON(), ...position};
    statusLine.textContent = "분석 PC에 연결하고 있습니다.";
    const {id} = await missionAPI("missions/" + camera.dataset.mission + "/sessions/", data);
    if (current !== run) { await missionAPI("sessions/" + id + "/cancel/", {}); return; }
    run.id = id;
    const began = Date.now();
    while (current === run) {
        await delay(5500);
        if (current !== run) return;
        const state = await missionAPI("sessions/" + id + "/");
        if (current !== run) return;
        if (Object.hasOwn(labels, state.status)) {
            end(run, [labels[state.status], state.reason].filter(Boolean).join(" · "));
            results.hidden = !state.image_url;
            return;
        }
        if (state.answer && !pc.remoteDescription) await pc.setRemoteDescription(state.answer);
        if (!run.connected && Date.now() - began > 60000)
            throw new Error("분석 PC와 연결되지 않았습니다. 클라우드용 분석 프로그램과 네트워크를 확인한 뒤 다시 시작하세요.");
        if (Date.now() - began > 190000) throw new Error("촬영 시간이 지났습니다. 다시 시작해 주세요.");
    }
}

start.onclick = async () => {
    if (current) return;
    const run = {seq:0, submitted:false};
    current = run;
    start.hidden = results.hidden = true;
    cancel.hidden = finish.hidden = false;
    finish.disabled = true;
    statusLine.textContent = "브라우저의 카메라 사용을 허용해 주세요.";
    try { await capture(run); }
    catch (e) {
        const text = {NotAllowedError:"카메라 사용 권한을 허용한 뒤 다시 시작하세요.",
            NotFoundError:"사용할 수 있는 웹캠이 없습니다. 카메라를 연결해 주세요.",
            NotReadableError:"다른 프로그램이 카메라를 사용 중인지 확인해 주세요."};
        end(run, text[e.name] || e.message, true);
    }
};
finish.onclick = () => {
    if (!current || finish.disabled || current.channel.readyState !== "open") return;
    current.channel.send(JSON.stringify({type:"finish"}));
    current.submitted = true;
    finish.disabled = true;
    guide.textContent = "";
    statusLine.textContent = "촬영 결과를 확인하고 있습니다.";
};
cancel.onclick = () => { if (current) end(current, "촬영을 취소했습니다.", true); };
window.addEventListener("pagehide", () => { if (current) end(current, "", true); });
