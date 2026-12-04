"use strict";

function cameraAim(video, send, clearGuide) {
    const byId = id => document.getElementById(id);
    const picture = byId("picture"), controls = byId("aim"), region = byId("region");
    const boxes = byId("boxes"), choices = byId("choices"), note = byId("aim-status");
    const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
    let mode = "center", frameId = -1, expires = 0, timer, commandTimer, drag;
    const buttons = new Map();
    function layout() {
        if (!video.videoWidth || !video.videoHeight) return;
        const scale = Math.min(video.clientWidth / video.videoWidth, video.clientHeight / video.videoHeight);
        picture.style.width = (video.videoWidth * scale) + "px";
        picture.style.height = (video.videoHeight * scale) + "px";
        picture.hidden = false;
    }
    new ResizeObserver(layout).observe(video);
    video.addEventListener("resize", layout);
    video.addEventListener("loadedmetadata", layout);
    function place(el, x, y, w, h) {
        Object.assign(el.style, {left:x*100+"%", top:y*100+"%", width:w*100+"%", height:h*100+"%"});
    }
    function removeBoxes() {
        clearTimeout(timer);
        buttons.clear();
        boxes.replaceChildren();
        choices.replaceChildren();
        expires = 0;
    }
    function display(state, text) {
        mode = state;
        for (const id of ["search", "center", "draw"])
            byId(id).setAttribute("aria-pressed", String(mode === id));
        picture.classList.toggle("drawing", mode === "draw");
        picture.querySelector(".reticle").hidden = mode !== "center";
        if (note.textContent !== text) note.textContent = text;
    }
    function change(state, text) {
        removeBoxes();
        clearTimeout(commandTimer);
        drag = null;
        region.hidden = true;
        clearGuide();
        display(state, text);
        if (["waiting","returning","selecting","choosing"].includes(state)) {
            commandTimer=setTimeout(()=>display(state==="choosing"?"search":"unsynced","응답이 지연됩니다. 후보를 다시 찾거나 중앙 조준으로 전환하세요."),6000);
        }
    }
    byId("search").onclick = () => {
        change("waiting", "화면에서 물체 후보를 찾고 있습니다.");
        if (!send({type:"search", enabled:true})) display("center", "촬영 연결을 확인해 주세요.");
    };
    byId("center").onclick = () => {
        change("returning", "중앙 촬영으로 전환하고 있습니다.");
        if (!send({type:"search", enabled:false})) display("center", "촬영 연결을 확인해 주세요.");
    };
    byId("draw").onclick = () => change("draw", "물체를 한 번 누르거나 물체 둘레를 드래그하세요.");
    function point(ev) {
        const bounds = picture.getBoundingClientRect();
        return [clamp((ev.clientX-bounds.left)/bounds.width,0,1), clamp((ev.clientY-bounds.top)/bounds.height,0,1)];
    }
    function rectangle(a, b) {
        return [Math.min(a[0],b[0]), Math.min(a[1],b[1]), Math.abs(a[0]-b[0]), Math.abs(a[1]-b[1])];
    }
    picture.addEventListener("pointerdown", ev => {
        if (mode !== "draw" || !ev.isPrimary || ev.button !== 0) return;
        drag = point(ev);
        picture.setPointerCapture(ev.pointerId);
    });
    picture.addEventListener("pointermove", ev => {
        if (!drag || !ev.isPrimary) return;
        region.hidden = false;
        place(region, ...rectangle(drag,point(ev)));
    });
    picture.addEventListener("pointercancel", () => { drag=null; region.hidden=true; });
    picture.addEventListener("pointerup", ev => {
        if (!drag || !ev.isPrimary) return;
        const at=point(ev);
        let [x,y,w,h]=rectangle(drag,at);
        drag=null;
        if (w<0.03 && h<0.03) { w=h=0.34; x=clamp(at[0]-w/2,0,1-w); y=clamp(at[1]-h/2,0,1-h); }
        if (w<0.15 || h<0.15) { region.hidden=true; note.textContent="조금 더 넓게 지정하거나 물체를 한 번 누르세요."; return; }
        if (send({type:"roi",x,y,w,h})) change("selecting","지정한 영역을 확인하고 있습니다.");
    });
    function candidateButton(css, parent, id) {
        const el=document.createElement("button");
        el.type="button"; el.className=css;
        let pressed;
        el.onpointerdown=()=>{pressed=frameId;};
        el.onclick=ev=>{
            if (mode!=="search" || performance.now()>expires) return;
            const snapshot=ev.detail && pressed!==undefined ? pressed : frameId;
            if (send({type:"select_candidate",source_frame_id:snapshot,id})) change("choosing","선택한 후보를 확인하고 있습니다.");
        };
        parent.append(el);
        return el;
    }
    function candidates(message) {
        if (!["center","selected","search","unavailable"].includes(message.mode)) return;
        if (message.mode==="selected" && !["selecting","choosing"].includes(mode)) return;
        if (message.mode==="center" && mode!=="returning") return;
        if (["search","unavailable"].includes(message.mode) && !["waiting","search","choosing"].includes(mode)) return;
        if (message.mode==="search" && mode==="choosing" && message.code!=="stale_selection") return;
        if (message.mode!=="search") {
            change(message.mode==="unavailable"?"center":message.mode, message.reason || (message.mode==="selected" ? "선택한 물체를 촬영하세요." : "물체를 중앙에 맞춰 주세요."));
            if (message.mode==="selected" && Array.isArray(message.region) && message.region.length===4) {
                region.hidden=false; place(region,...message.region);
            }
            return;
        }
        if (!Number.isSafeInteger(message.source_frame_id) || message.source_frame_id<frameId) return;
        clearTimeout(commandTimer);
        frameId=message.source_frame_id;
        const fresh = new Set();
        for (const box of message.boxes || []) {
            if (!Number.isSafeInteger(box.id) || fresh.has(box.id) || !Array.isArray(box.box) || box.box.length!==4 ||
                !box.box.every(n=>Number.isFinite(n)&&n>=0&&n<=1)) continue;
            const [x,y,r,b]=box.box;
            if (r<=x || b<=y) continue;
            fresh.add(box.id);
            let pair=buttons.get(box.id);
            if (!pair) {
                const overlay=candidateButton("candidate",boxes,box.id), item=candidateButton("secondary",choices,box.id);
                overlay.append(document.createElement("span"));
                pair={overlay,item}; buttons.set(box.id,pair);
            }
            const title=box.id+" "+box.label+(box.recommended?" · 추천":"");
            pair.overlay.firstChild.textContent=title;
            pair.overlay.setAttribute("aria-label",title+" 선택");
            pair.item.textContent=title;
            place(pair.overlay,x,y,r-x,b-y);
        }
        for(const [id,p] of buttons) if(!fresh.has(id)){p.overlay.remove();p.item.remove();buttons.delete(id);}
        region.hidden=true;
        display("search",message.reason || (buttons.size ? "촬영할 물체를 선택하세요." : "후보가 보이지 않으면 직접 영역을 지정하세요."));
        const ttl=clamp(Number(message.ttl_ms)||2000,1,2000);
        expires=performance.now()+ttl;
        clearTimeout(timer);
        timer=setTimeout(()=>{removeBoxes();note.textContent="새 후보를 기다립니다. 중앙 조준이나 직접 영역 지정을 사용할 수 있습니다.";},ttl);
    }
    return {
        candidates,
        canFinish:()=>mode==="center" || mode==="selected",
        open(){controls.hidden=false;layout();},
        reset(){frameId=-1;change("center","물체를 중앙에 맞추거나 후보를 선택하세요.");controls.hidden=picture.hidden=true;},
        lock(){clearTimeout(commandTimer);removeBoxes();controls.hidden=true;}
    };
}
