"use strict";
async function missionAPI(route, data) {
    const options = {headers: {Accept: "application/json"}};
    if (data !== undefined) {
        options.method = "POST";
        options.headers["Content-Type"] = "application/json";
        options.headers["X-CSRFToken"] = document.querySelector("[name=csrfmiddlewaretoken]").value;
        options.body = JSON.stringify(data);
    }
    const response = await fetch("/api/v1/" + route, options);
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
    } catch {
        throw new Error("위치를 측정할 수 없습니다. 브라우저 위치 권한을 확인해 주세요.");
    }
}

for (const form of document.querySelectorAll("form[data-action]")) {
    const gps = form.elements.gps_enabled;
    if (gps) gps.onchange = () => {
        for (const name of ["radius_m", "allow_browser_location"]) form.elements[name].parentElement.hidden = !gps.checked;
    };
    form.addEventListener("submit", async event => {
        event.preventDefault();
        const button = form.querySelector("button");
        const status = form.querySelector("output");
        if (button.disabled) return;
        button.disabled = true;
        status.textContent = "처리 중…";
        try {
            if (form.dataset.action === "mission") {
                const data = {name: form.elements.name.value, condition: form.elements.condition.value, gps_enabled: gps.checked};
                if (gps.checked) {
                    status.textContent = "현재 기준 위치를 측정하고 있습니다.";
                    Object.assign(data, await currentPosition(), {radius_m: Number(form.elements.radius_m.value),
                        allow_browser_location: form.elements.allow_browser_location.checked});
                }
                await missionAPI("rooms/" + form.dataset.room + "/missions/", data);
                location.reload();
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
