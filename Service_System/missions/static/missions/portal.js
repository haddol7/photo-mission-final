"use strict";
const huntLobby = document.getElementById("hunt-lobby");
if (huntLobby) {
    const route = "rooms/" + huntLobby.dataset.room + "/hunt/";
    const start = huntLobby.querySelector("button");
    function openHunt() {
        document.querySelectorAll("[data-hunt-entry]").forEach(link => link.style.removeProperty("display"));
        huntLobby.remove();
    }
    if (start) start.onclick = async () => {
        start.disabled = true;
        try { await missionAPI(route, {}); openHunt(); }
        catch (error) { huntLobby.querySelector("output").textContent = error.message; start.disabled = false; }
    };
    async function checkLobby() {
        if (!huntLobby.isConnected) return;
        try { if (!document.hidden && (await missionAPI(route)).open) { openHunt(); return; } }
        catch { /* Retry while this room is open. */ }
        setTimeout(checkLobby, 8000);
    }
    setTimeout(checkLobby, 8000);
}
async function missionAPI(route, data, {keepalive = false} = {}) {
    const options = {headers: {Accept: "application/json"}, keepalive};
    if (data !== undefined) {
        options.method = "POST";
        options.headers["Content-Type"] = "application/json";
        options.headers["X-CSRFToken"] = document.querySelector("[name=csrfmiddlewaretoken]").value;
        options.body = JSON.stringify(data);
    }
    let response;
    try {
        response = await fetch("/api/v1/" + route, options);
    } catch {
        throw new Error("서버에 연결할 수 없습니다. 인터넷 연결을 확인한 뒤 다시 시도하세요.");
    }
    const result = await response.json().catch(() => null);
    if (!response.ok) {
        const detail = result && Object.values(result).flat().join(" ");
        throw new Error(detail || "요청을 처리하지 못했습니다. 로그인과 연결 상태를 확인해 주세요.");
    }
    return result;
}

async function currentPosition() {
    if (!navigator.geolocation) throw new Error("브라우저가 위치 측정을 지원하지 않습니다.");
    try {
        const fix = await new Promise((resolve, reject) => navigator.geolocation.getCurrentPosition(
            resolve, reject, {enableHighAccuracy: true, maximumAge: 0, timeout: 15000}));
        return {latitude: fix.coords.latitude, longitude: fix.coords.longitude, accuracy_m: fix.coords.accuracy,
            location_age_ms: Math.max(0, Date.now() - fix.timestamp)};
    } catch (error) {
        if (error.code === 1) throw new Error("위치 접근이 차단됐어요. 브라우저의 이 사이트 설정에서 위치를 허용한 뒤 다시 시도해 주세요.");
        if (error.code === 3) throw new Error("위치 확인 시간이 지났어요. 신호가 잘 잡히는 곳에서 다시 시도해 주세요.");
        throw new Error("현재 위치를 찾을 수 없어요. 기기의 위치 설정을 켠 뒤 다시 시도해 주세요.");
    }
}

for (const form of document.querySelectorAll("form[data-action]")) {
    form.addEventListener("submit", async event => {
        event.preventDefault();
        const button = form.querySelector("button");
        const status = form.querySelector("output");
        if (button.disabled) return;
        if (form.dataset.action === "remove-mission" && !window.confirm("이 미션을 삭제할까요? 기존 촬영 기록은 보관됩니다.")) return;
        button.disabled = true;
        status.textContent = "처리 중…";
        try {
            if (form.dataset.action === "signup") {
                await missionAPI("auth/browser-register/", {username: form.elements.username.value, password: form.elements.password.value});
                form.reset();
                location.assign("/");
            } else if (form.dataset.action === "remove-mission") {
                await missionAPI("missions/" + form.dataset.mission + "/remove/", {});
                location.reload();
            } else if (form.dataset.action === "register-object") {
                const data = {name: form.elements.name.value, condition: form.elements.condition.value};
                const mission = await missionAPI("rooms/" + form.dataset.room + "/missions/", data);
                location.assign("/rooms/" + form.dataset.room + "/" + mission.id + "/register/");
            } else if (form.dataset.action === "join") {
                const invite = {invite_code: form.elements.invite_code.value.trim()};
                showInvitation(await missionAPI("rooms/invitation/", invite), invite);
                status.textContent = "";
                button.disabled = false;
            } else if (form.dataset.action === "create-room") {
                const room = await missionAPI("rooms/", {name: form.elements.name.value});
                location.assign("/rooms/" + room.id + "/");
            }
        } catch (error) {
            status.textContent = error.message;
            button.disabled = false;
        }
    });
}

function showInvitation(preview, invite) {
    const dialog = document.getElementById("invite-preview");
    const photos = dialog.querySelector("#invite-photos");
    photos.replaceChildren();
    for (const target of preview.targets) {
        if (!target.jpeg) continue;
        const img = document.createElement("img");
        img.src = "data:image/jpeg;base64," + target.jpeg;
        img.alt = target.title;
        photos.append(img);
    }
    dialog.querySelector("#invited-name").textContent = preview.name;
    dialog.querySelector("#invited-by").textContent = preview.host + "님의 초대 · 미션 " + preview.count + "개";
    const confirm = dialog.querySelector("#join-confirm"), back = dialog.querySelector("#join-back");
    const message = dialog.querySelector("output");
    confirm.disabled = back.disabled = false;
    message.textContent = "";
    back.onclick = () => dialog.close();
    dialog.oncancel = event => { if (confirm.disabled) event.preventDefault(); };
    confirm.onclick = async () => {
        confirm.disabled = back.disabled = true;
        try {
            const room = await missionAPI("rooms/join/", invite);
            location.assign("/rooms/" + room.id + "/");
        } catch (error) {
            message.textContent = error.message;
            confirm.disabled = back.disabled = false;
        }
    };
    dialog.showModal();
}

const referenceButton = document.getElementById("show-reference");
if (referenceButton) referenceButton.onclick = () => document.getElementById("reference-dialog").showModal();
const copyInvite = document.getElementById("copy-invite");
if (copyInvite) {
    const status = document.getElementById("copy-status");
    copyInvite.addEventListener("click", async () => {
        try {
            await navigator.clipboard.writeText(copyInvite.dataset.code);
            status.textContent = "초대 코드를 복사했어요.";
        } catch {
            status.textContent = "자동으로 복사할 수 없어요. 위 코드를 직접 복사해 주세요.";
        }
    });
}
