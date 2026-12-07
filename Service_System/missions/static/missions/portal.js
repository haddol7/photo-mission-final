"use strict";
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
    const gps = form.elements.gps_enabled;
    if (gps) {
        const submit=form.querySelector("button");
        gps.onchange = () => {
            for (const name of ["radius_m", "allow_browser_location"]) form.elements[name].parentElement.hidden = !gps.checked;
            submit.textContent=gps.checked?"지도에서 위치 확인":"미션 만들고 물체 촬영";
        };
        gps.onchange();submit.disabled=false;
    }
    form.addEventListener("submit", async event => {
        event.preventDefault();
        const button = form.querySelector("button");
        const status = form.querySelector("output");
        if (button.disabled) return;
        if (form.dataset.action === "close" && !window.confirm("이 미션의 등록과 인증을 종료할까요?")) return;
        button.disabled = true;
        status.textContent = "처리 중…";
        try {
            if (form.dataset.action === "signup") {
                await missionAPI("auth/browser-register/", {username: form.elements.username.value, password: form.elements.password.value});
                form.reset();
                location.assign("/");
            } else if (form.dataset.action === "close") {
                await missionAPI("missions/" + form.dataset.mission + "/close/", {});
                location.reload();
            } else if (form.dataset.action === "mission") {
                const data = {name: form.elements.name.value, condition: form.elements.condition.value, gps_enabled: gps.checked};
                if (gps.checked) {
                    status.textContent = "현재 기준 위치를 측정하고 있습니다.";
                    const fix=await currentPosition(),measuredAt=Date.now(),radius=Number(form.elements.radius_m.value);
                    if (!gps.checked) throw new Error("GPS 설정이 변경되었습니다. 다시 시도해 주세요.");
                    const confirmed=await missionMap.show(fix,radius,true);
                    if (!confirmed) { status.textContent="";button.disabled=false;return; }
                    fix.location_age_ms+=Math.max(0,Date.now()-measuredAt);
                    if(fix.location_age_ms>30000)throw new Error("측정한 지 30초가 지났습니다. 기준 위치를 다시 확인하세요.");
                    Object.assign(data, fix, {radius_m: radius, allow_browser_location: form.elements.allow_browser_location.checked});
                }
                const mission = await missionAPI("rooms/" + form.dataset.room + "/missions/", data);
                const roomPath = "/rooms/" + form.dataset.room + "/";
                if (mission.gps_enabled && !mission.allow_browser_location) {
                    history.replaceState(null, "", roomPath + "#mission-" + mission.id);
                    location.reload();
                } else {
                    location.assign(roomPath + mission.id + "/register/");
                }
            } else {
                const join = form.dataset.action === "join";
                const room = await missionAPI(join ? "rooms/join/" : "rooms/", join
                    ? {invite_code: form.elements.invite_code.value.trim()}
                    : {name: form.elements.name.value, kind: form.elements.kind.value});
                location.assign("/rooms/" + room.id + "/");
            }
        } catch (error) {
            status.textContent = error.message;
            button.disabled = false;
        }
    });
}

const share = document.querySelector("#share-room");
if (share && !navigator.share && navigator.clipboard) share.textContent = "초대 코드 복사";
if(share)share.onclick=async()=>{
    const output=document.querySelector("#share-status"), code=share.dataset.code;
    try {
        if(navigator.share) {
            await navigator.share({title:share.dataset.room,text:share.dataset.room+" 사진 미션 초대 코드 "+code});
            output.textContent="공유했습니다.";
        } else {
            await navigator.clipboard.writeText(code);output.textContent="초대 코드를 복사했습니다.";
        }
    } catch(error){
        output.textContent=error.name==="AbortError"?"":"초대 코드를 직접 복사하세요. "+code;
    }
};
