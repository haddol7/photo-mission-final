"use strict";

const missionMap = (() => {
    const byId=id=>document.getElementById(id);
    const dialog=byId("mission-map"), view=byId("map-view");
    const degree=Math.PI/180, earth=6378137;
    const mercatorLat=lat=>Math.max(-85.05112878,Math.min(85.05112878,lat));
    let center, radius, me, resolveClose, revision=0;
    function mapPoint(fix) {
        const phi=mercatorLat(fix.latitude)*degree;
        return {x:(fix.longitude+180)/360,y:(1-Math.asinh(Math.tan(phi))/Math.PI)/2};
    }
    function distance(a,b) {
        const d=Math.sin((b.latitude-a.latitude)*degree/2)**2+
            Math.cos(a.latitude*degree)*Math.cos(b.latitude*degree)*Math.sin((b.longitude-a.longitude)*degree/2)**2;
        return 6371008.8*2*Math.asin(Math.sqrt(Math.min(1,d)));
    }
    function paint() {
        if (!dialog.open || !center) return;
        const w=view.clientWidth,h=view.clientHeight;
        const p=mapPoint(center),q=mapPoint(me||center);
        // Use the short arc across the date line when framing both points.
        const dx=q.x-p.x-Math.round(q.x-p.x),dy=q.y-p.y;
        const r=radius/(2*Math.PI*earth*Math.cos(mercatorLat(center.latitude)*degree));
        const left=Math.min(-r,dx),right=Math.max(r,dx),top=Math.min(-r,dy),bottom=Math.max(r,dy);
        const scale=Math.min(Math.max(1,w-36)/(right-left),Math.max(1,h-36)/(bottom-top));
        const zoom=Math.max(0,Math.min(19,Math.floor(Math.log2(scale/256)))), tiles=2**zoom, world=tiles*256;
        const ox=(p.x+(left+right)/2)*world-w/2,oy=(p.y+(top+bottom)/2)*world-h/2;
        const used=new Set();
        for(let y=Math.max(0,Math.floor(oy/256));y<=Math.min(tiles-1,Math.floor((oy+h)/256));y++) {
            for(let x=Math.floor(ox/256);x<=Math.floor((ox+w)/256);x++) {
                const key=zoom+"-"+x+"-"+y;used.add(key);
                let img=view.querySelector('[data-tile="'+key+'"]');
                if(!img){
                    img=document.createElement("img");img.dataset.tile=key;img.alt="";
                    img.referrerPolicy="origin";
                    img.src="https://tile.openstreetmap.org/"+zoom+"/"+((x%tiles+tiles)%tiles)+"/"+y+".png";
                    img.onerror=()=>{img.hidden=true;};
                    view.prepend(img);
                }
                img.style.left=(x*256-ox)+"px";img.style.top=(y*256-oy)+"px";
            }
        }
        for(const old of view.querySelectorAll("img"))if(!used.has(old.dataset.tile))old.remove();
        view.querySelectorAll("span").forEach(el=>el.remove());
        function mark(css,x,y,size) {
            const el=document.createElement("span");el.className=css;
            el.style.left=(x*world-ox)+"px";el.style.top=(y*world-oy)+"px";
            if(size)el.style.width=el.style.height=size+"px";
            view.append(el);
        }
        mark("map-radius",p.x,p.y,Math.max(3,r*world*2));
        mark("map-marker",p.x,p.y);
        if(me)mark("map-marker map-user",p.x+dx,q.y);
    }
    new ResizeObserver(paint).observe(view);
    function show(fix,meters,creating=false) {
        if(dialog.open)throw Error("열린 지도를 먼저 닫아 주세요.");
        center=fix;radius=meters;me=null;revision++;
        byId("map-center").textContent="초록점은 기준 위치입니다. "+fix.latitude.toFixed(5)+", "+fix.longitude.toFixed(5)+" / 허용 반경 "+meters+" m";
        byId("map-distance").textContent="";
        byId("map-locate").hidden=creating;byId("map-locate").disabled=false;
        byId("map-confirm").hidden=!creating;
        dialog.returnValue="";dialog.showModal();paint();
        return new Promise(resolve=>{resolveClose=resolve;});
    }
    dialog.onclose=()=>{
        revision++;center=me=null;view.replaceChildren();
        resolveClose?.(dialog.returnValue==="confirm");resolveClose=null;
    };
    byId("map-close").onclick=()=>dialog.close();
    byId("map-confirm").onclick=()=>dialog.close("confirm");
    byId("map-locate").onclick=async event=>{
        const token=revision,btn=event.currentTarget;btn.disabled=true;
        byId("map-distance").textContent="현재 위치를 측정하고 있습니다.";
        try {
            const fix=await currentPosition();
            if(token!==revision || !dialog.open)return;
            me=fix;paint();
            byId("map-distance").textContent="파란점은 내 위치입니다. 기준점까지 약 "+Math.round(distance(center,fix))+" m / 측정 오차 약 "+Math.ceil(fix.accuracy_m)+" m";
        } catch(error){if(token===revision)byId("map-distance").textContent=error.message;}
        finally{if(token===revision)btn.disabled=false;}
    };
    for(const btn of document.querySelectorAll(".view-map"))
        btn.onclick=()=>show({latitude:Number(btn.dataset.lat),longitude:Number(btn.dataset.lon)},Number(btn.dataset.radius));
    return {show};
})();
