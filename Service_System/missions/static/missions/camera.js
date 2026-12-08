"use strict";
const camera = document.querySelector("#camera");
const video = camera.querySelector("video");
const cameraCover = document.querySelector("#camera-cover");
const start = document.querySelector("#start");
const finish = document.querySelector("#finish");
const cancel = document.querySelector("#cancel");
const guide = document.querySelector("#guide");
const statusLine = document.querySelector("#status");
const results = document.querySelector("#results");
const missionRecordsUrl = results.href;
const scheduleNext = document.querySelector("#schedule-next");
const registering = camera.dataset.purpose === "register";
const objectOutline = document.querySelector("#observed-object");
const progress = document.querySelector("#capture-progress");
const savedTarget = document.querySelector("#saved-target");
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const labels = {registered:"타겟 등록 완료", approved:camera.dataset.hunt === "1" ? "보물 발견!" : "인증 완료", rejected:"인증 조건 불일치", retry:"다시 촬영", review:"방장 확인 대기", failed:"촬영 종료"};
const motion = {
    left:["←", "왼쪽으로 천천히 이동하세요."], right:["→", "오른쪽으로 천천히 이동하세요."],
    up:["↑", "카메라를 조금 높이세요."], down:["↓", "카메라를 조금 낮추세요."],
    closer:["⊕", "타겟에 조금 더 가까이 가세요."],
};
const MIN_GUIDE_DISPLAY_MS = 1800;
const GUIDE_SWITCH_MS = 350;
const GUIDE_SILENCE_MS = 4500;
const OUTLINE_SILENCE_MS = 4500;
let current = null;
let outlineTimer;
function clearObservation(resetProgress = false) {
    clearTimeout(outlineTimer);
    if (objectOutline) objectOutline.hidden = true;
    if (resetProgress && progress) progress.hidden = true;
}

function showObservation(run, msg) {
    if (!(msg.source_frame_id > 0)) {
        if (registering) clearObservation();
        return;
    }
    if (!registering) {
        if (msg.source_frame_id <= (run.lastOutlineFrame || 0)) return;
        run.lastOutlineFrame = msg.source_frame_id;
    }
    clearObservation();
    const box = msg.object_region;
    if (Array.isArray(box) && box.length === 4 && box.every(Number.isFinite)) {
        const [x, y, w, h] = box;
        if (x >= 0 && y >= 0 && w > 0 && h > 0 && x+w <= 1.0001 && y+h <= 1.0001) {
            Object.assign(objectOutline.style, {left:x*100+"%", top:y*100+"%", width:w*100+"%", height:h*100+"%"});
            objectOutline.hidden = false;
            if (!registering) {
                const ttl = msg.type === "observation" ? msg.ttl_ms : OUTLINE_SILENCE_MS;
                outlineTimer = setTimeout(clearObservation, Math.max(1, Math.min(OUTLINE_SILENCE_MS, ttl)));
            }
        }
    }
    const {captured_views: count, required_views: goal} = msg;
    if (progress && Number.isInteger(count) && count >= 0 && Number.isInteger(goal) && goal > 0) {
        const text = `확보한 각도 ${count}개 / 목표 ${goal}개`;
        if (progress.textContent !== text) progress.textContent = text;
        progress.hidden = false;
    }
}
const relayFields = document.querySelector("#relay-fields");
async function iceConfiguration() {
    if (camera.dataset.localRelay === "1") {
        const response = await fetch("?ice=1", {cache:"no-store", headers:{Accept:"application/json"}});
        if (!response.ok || !response.headers.get("content-type")?.includes("application/json"))
            throw new Error("로그인 상태와 로컬 영상 중계 연결을 확인해 주세요.");
        return response.json();
    }
    const urls=document.querySelector("#turn-url").value.trim();
    const username=document.querySelector("#turn-user").value.trim();
    const credential=document.querySelector("#turn-password").value;
    const iceServers=[{urls:"stun:stun.l.google.com:19302"}];
    if (urls || username || credential) {
        if (!/^turns?:[^\s/@?#]+(?:\?transport=(?:tcp|udp))?$/i.test(urls) || !username || !credential)
            throw new Error("중계 서버의 TURN 주소, 사용자 이름과 비밀번호를 모두 확인해 주세요.");
        iceServers.push({urls,username,credential});
    }
    return {iceServers};
}
const aim = cameraAim(video, message => {
    if (!current || current.submitted || current.channel?.readyState !== "open") return false;
    current.channel.send(JSON.stringify(message));
    return true;
}, () => {
    if (finish) finish.disabled = true;
    clearObservation(true);
    if (current) {
        clearGuidance(current);
        if (current.connected && !current.submitted) statusLine.textContent = "타겟을 화면에 맞춰 주세요.";
    }
});

function clearGuidance(run) {
    clearTimeout(run.guideTimer);
    clearTimeout(run.displayTimer);
    run.shownGuide = run.candidateGuide = null;
    guide.hidden = true;
}

function renderGuidance(run, msg) {
    const step = motion[msg.direction];
    const moveFurther = registering && step && msg.direction !== "closer" && msg.motion_scale >= 1;
    const instruction = step && registering
        ? step[1] + (moveFurther ? " 이번에는 조금 더 이동하세요." : "")
        : msg.reason || step?.[1];
    const key = `${msg.direction}:${instruction || ""}`;
    if (!instruction) return;
    const now = performance.now();
    if (run.shownGuide?.key === key) {
        run.candidateGuide = null;
    } else {
        if (run.candidateGuide?.key !== key) run.candidateGuide = {key, since:now};
        const stopMoving = !registering && msg.direction === "hold" && !guide.hidden;
        if (!run.shownGuide || msg.ready || stopMoving || (now - run.shownGuide.since >= MIN_GUIDE_DISPLAY_MS &&
                now - run.candidateGuide.since >= GUIDE_SWITCH_MS)) {
            run.shownGuide = {key, since:now};
            statusLine.textContent = instruction;
            guide.textContent = step?.[0] ?? "";
            guide.hidden = !step;
        }
    }
    clearTimeout(run.displayTimer);
    run.displayTimer = setTimeout(() => {
        if (current !== run || run.submitted) return;
        clearGuidance(run);
        statusLine.textContent = "영상을 기다리고 있어요. 타겟을 화면에 유지하세요.";
    }, GUIDE_SILENCE_MS);
}

function end(run, message, cancelServer = false) {
    if (current !== run) return;
    current = null;
    clearGuidance(run);
    run.stream?.getTracks().forEach(track => track.stop());
    run.pc?.close();
    video.srcObject = null;
    cameraCover?.removeAttribute("hidden");
    aim.reset();
    if (relayFields) relayFields.disabled=false;
    start.hidden = false;
    delete camera.dataset.running;
    cancel.hidden = true;
    if (finish) finish.hidden = finish.disabled = true;
    statusLine.textContent = message;
    if (cancelServer && run.id && !run.submitted) {
        missionAPI("sessions/" + run.id + "/cancel/", {}, {keepalive: true}).catch(() => {});
    }
}

function awaitResult(run) {
    run.submitted = true;
    aim.lock();
    clearGuidance(run);
    clearObservation(true);
    if (finish) finish.hidden = finish.disabled = true;
    cancel.hidden = true;
    results.href = missionRecordsUrl;
    results.hidden = true;
    statusLine.textContent = registering ? "등록한 타겟을 저장하고 있어요." : "촬영 근거를 확인했어요. 인증 결과를 저장하고 있어요.";
}

function submitCapture(run, frame) {
    if (current !== run || run.submitted || !aim.canFinish() || run.channel?.readyState !== "open") return;
    const decision = frame ? {type:"finish", guide_seq:frame.seq, source_frame_id:frame.source_frame_id} : {type:"finish"};
    run.channel.send(JSON.stringify(decision));
    awaitResult(run);
}

function guidance(run, event) {
    if (current !== run) return;
    let msg;
    try { msg = JSON.parse(event.data); } catch { return; }
    if (msg.session_id !== run.id) return;
    if (msg.type === "result") {
        awaitResult(run);
        results.hidden = false;
        if (Object.hasOwn(labels, msg.status)) {
            statusLine.textContent = [labels[msg.status], msg.reason].filter(Boolean).join(". ");
        } else if (msg.status === "pending") {
            statusLine.textContent = "촬영 결과를 저장하고 있습니다. 잠시 후 촬영 기록을 확인하세요.";
        }
    } else if (msg.type === "candidates" && !run.submitted) {
        aim.candidates(msg);
    } else if (msg.type === "observation" && !registering && !run.submitted && aim.canFinish()) {
        showObservation(run, msg);
    } else if (msg.type === "framing" && !run.submitted && !run.seq) {
        statusLine.textContent = msg.reason;
    } else if (msg.type === "guide" && !run.submitted && msg.seq > run.seq) {
        run.seq = msg.seq;
        if (!aim.canFinish()) return;
        const lifetime = Math.min(5000, Math.max(1, msg.ttl_ms ?? 2000));
        if (!registering && msg.ready && Number.isSafeInteger(msg.seq) && Number.isSafeInteger(msg.source_frame_id) && msg.source_frame_id > 0) {
            submitCapture(run, msg);
            return;
        }
        showObservation(run, msg);
        renderGuidance(run, msg);
        if (finish) finish.hidden = finish.disabled = !msg.ready;
        if (registering) {
            clearTimeout(run.guideTimer);
            run.guideTimer = setTimeout(() => {
                if (current !== run || run.submitted) return;
                clearObservation();
                if (finish) finish.disabled = true;
            }, lifetime);
        }
    }
}

async function capture(run) {
    if (!navigator.mediaDevices?.getUserMedia || !window.RTCPeerConnection)
        throw new Error("카메라를 지원하는 브라우저에서 HTTPS 주소를 열어 주세요.");
    let position = {};
    let measuredAt;
    if (camera.dataset.gps === "1") {
        statusLine.textContent = "촬영 전에 현재 위치를 확인하고 있습니다.";
        position = await currentPosition();
        if (current !== run) return;
        measuredAt = performance.now();
    }
    statusLine.textContent = "브라우저의 카메라 사용을 허용해 주세요.";
    const portrait = matchMedia("(orientation: portrait)").matches;
    const stream = await navigator.mediaDevices.getUserMedia({audio:false, video:{facingMode:{ideal:"environment"},
        width:{ideal:portrait ? 480 : 640}, height:{ideal:portrait ? 640 : 480}, frameRate:{ideal:15,max:24}}});
    if (current !== run) { stream.getTracks().forEach(track => track.stop()); return; }
    run.stream = stream;
    video.srcObject = stream;
    camera.dataset.running = "1";
    cameraCover?.setAttribute("hidden", "");
    const ice = await iceConfiguration();
    if (current !== run) return;
    const pc = new RTCPeerConnection(ice);
    run.pc = pc;
    stream.getVideoTracks().forEach(track => pc.addTrack(track, stream));
    const channel = pc.createDataChannel("mission");
    run.channel = channel;
    channel.onmessage = event => guidance(run, event);
    channel.onopen = () => {
        if (current !== run) return;
        run.connected = true;
        aim.open();
        statusLine.textContent = registering ? "타겟 전체를 중앙에 맞춰 주세요." : "타겟을 비추고 천천히 움직이세요. 자동으로 판정해요.";
    };
    const relayOnly = ice.iceTransportPolicy === "relay";
    for (let attempt = 0; attempt < 2; attempt++) {
        await pc.setLocalDescription(await pc.createOffer({iceRestart:attempt > 0}));
        const deadline = Date.now() + 10000;
        while (current === run && pc.iceGatheringState !== "complete" && Date.now() < deadline) await delay(150);
        if (current !== run) return;
        if (!relayOnly || /^a=candidate:.* typ relay\b/m.test(pc.localDescription.sdp)) break;
        if (attempt === 1) throw new Error("휴대폰에서 영상 중계 서버에 연결하지 못했습니다. PC와 같은 Wi-Fi에 연결되어 있는지 확인한 뒤 다시 촬영하세요.");
        statusLine.textContent = "Wi-Fi 영상 연결을 다시 시도하고 있습니다.";
    }
    if (current !== run) return;
    if (measuredAt !== undefined) {
        position.location_age_ms += Math.round(performance.now() - measuredAt);
        if (position.location_age_ms > 30000) {
            statusLine.textContent = "현재 위치를 다시 확인하고 있습니다.";
            position = await currentPosition();
            if (current !== run) return;
        }
    }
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
            end(run, [labels[state.status], state.reason].filter(Boolean).join(". "));
            if (state.record_url) results.href = state.record_url;
            results.hidden = !state.record_url && !state.image_url;
            start.textContent = "다시 촬영";
            if (state.status === "approved" && !results.hidden) {
                results.classList.add("action-link");
                start.classList.add("secondary");
            }
            if (savedTarget && state.image_url && (!registering || state.status === "registered")) {
                const photo = savedTarget.querySelector("img");
                photo.onload = () => {
                    if (current) return;
                    savedTarget.hidden = false;
                    cameraCover.hidden = true;
                };
                photo.src = new URL(state.image_url, location.href).pathname;
            }
            if (scheduleNext && state.status === "registered" && state.target_id) {
                const url = new URL(scheduleNext.href);
                url.searchParams.set("target", state.target_id);
                scheduleNext.href = url.href;
                scheduleNext.hidden = false;
                start.hidden = true;
            }
            return;
        }
        if (state.answer && !pc.remoteDescription) await pc.setRemoteDescription(state.answer);
        if (!run.connected && Date.now() - began > 60000)
            throw new Error("분석 PC에 연결할 수 없습니다. 분석 프로그램 실행 상태를 확인하고, 다른 네트워크에서는 영상 중계 서버 설정을 확인하세요.");
        if (Date.now() - began > 190000) throw new Error("촬영 시간이 지났습니다. 다시 시작해 주세요.");
    }
}

start.onclick = async () => {
    if (current) return;
    if (scheduleNext) scheduleNext.hidden = true;
    const run = {seq:0, submitted:false};
    current = run;
    start.textContent = "카메라 켜고 시작";
    start.classList.remove("secondary");
    results.classList.remove("action-link");
    if (savedTarget) {
        savedTarget.hidden = true;
        const photo = savedTarget.querySelector("img");
        photo.onload = null;
        photo.removeAttribute("src");
    }
    cameraCover.hidden = false;
    if (relayFields) relayFields.disabled=true;
    start.hidden = results.hidden = true;
    cancel.hidden = false;
    if (finish) finish.hidden = finish.disabled = true;
    statusLine.textContent = "브라우저의 카메라 사용을 허용해 주세요.";
    try { await capture(run); }
    catch (e) {
        const text = {NotAllowedError:"카메라 사용 권한을 허용한 뒤 다시 시작하세요.",
            NotFoundError:"사용할 수 있는 웹캠이 없습니다. 카메라를 연결해 주세요.",
            NotReadableError:"다른 프로그램이 카메라를 사용 중인지 확인해 주세요."};
        end(run, run.submitted ? "결과를 불러오지 못했습니다. 잠시 후 촬영 기록을 확인하세요." : text[e.name] || e.message, true);
        if (run.submitted) results.hidden = false;
    }
};
if (finish) finish.onclick = () => { if (!finish.disabled && current) submitCapture(current); };
cancel.onclick = () => { if (current) end(current, "촬영을 취소했습니다.", true); };
window.addEventListener("beforeunload", event => {
    if (current?.submitted && results.hidden) {
        event.preventDefault();
        event.returnValue = "";
    }
});
window.addEventListener("pagehide", () => { if (current) end(current, "", true); });
start.disabled=false;
