"use strict";
(() => {
    const root=document.getElementById("hunt"), io=huntIO;
    const q=selector=>root.querySelector(selector);
    const point=p=>({latitude:p.lat,longitude:p.lng});
    const ll=p=>[p.latitude,p.longitude];
    const north=a=>["북","북동","동","남동","남","남서","서","북서"][Math.round(a/45)%8]+" "+Math.round(a)+"°";
    const escapeHeading=a=>Math.round((a+360)%360)%360;
    root.innerHTML='<header class="hunt-top"><button class="quiet" id="back">‹ 뒤로</button><strong>눈도장</strong></header><h1></h1><div id="stage"></div><p id="hunt-message" role="status"></p>';
    const stage=q("#stage"), message=q("#hunt-message");
    let screen, busy=false, cleanup=()=>{};
    const tell=text=>{message.textContent=text;};
    function back(){
        if(busy)return;
        if(screen==="done") editor();
        else if(screen==="edit") registered();
        else {cleanup();io.leave();}
    }
    window.huntBack=back;
    q("#back").onclick=back;
    window.addEventListener("pagehide",()=>cleanup());
    function panel(name,title,markup) {
        cleanup();cleanup=()=>{};screen=name;tell("");q("h1").textContent=title;stage.innerHTML=markup;
        root.classList.toggle("hunting",name==="radar");
    }
    let revision=0, pose={object:null,camera:null,heading:null}, saved=false, view=null;
    function registered(){
        panel("object","물체 등록 완료",'<p class="name"></p><img class="reference" alt="등록한 물체"><button id="next">다음 · 위치 등록</button><button class="quiet" id="room">미션으로 돌아가기</button>');
        q(".name").textContent=io.config.name;
        const img=q(".reference");io.image("photo").then(url=>{if(url)img.src=url;else img.hidden=true;}).catch(()=>img.hidden=true);
        q("#next").onclick=editor;q("#room").onclick=()=>io.leave();
    }
    function pinIcon(type) {
        return L.divIcon({className:"hunt-marker "+type,html:"<span></span>",iconSize:[32,40],iconAnchor:type==="object"?[16,35]:[16,20]});
    }
    function mountMap(editable) {
        const map=L.map(q(".hunt-map"),{maxZoom:19,minZoom:2,worldCopyJump:true});
        L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png",{maxZoom:19,
            attribution:'&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'}).addTo(map);
        const points=[pose.camera,pose.object].filter(Boolean).map(ll);
        if(editable && view)map.setView(view.center,view.zoom);
        else if(points.length===2 && !L.latLng(points[0]).equals(points[1]))map.fitBounds(points,{padding:[32,32],maxZoom:18});
        else map.setView(points[0]||[36.4,127.8],points.length?18:7);
        const markers={},fan=L.polygon([],{color:"#196ab0",fillColor:"#258cea",fillOpacity:.28,weight:1,interactive:false}).addTo(map);
        let mode="object";
        function select(key){
            mode=key;root.querySelectorAll("[data-point]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.point===key)));
        }
        function redraw(){
            for(const key of ["camera","object"]){
                if(!pose[key])continue;
                if(!markers[key]){
                    const marker=L.marker(ll(pose[key]),{draggable:editable,icon:pinIcon(key),title:key==="camera"?"촬영 당시 내 위치":"물체 위치"}).addTo(map);
                    markers[key]=marker;
                    if(editable){
                        marker.on("dragstart",()=>select(key));
                        marker.on("drag",()=>{pose[key]=point(marker.getLatLng().wrap());redraw();});
                    }
                }
                markers[key].setLatLng(ll(pose[key]));
            }
            if(pose.camera && pose.heading!==null){
                const origin=map.latLngToLayerPoint(ll(pose.camera)),wedge=[ll(pose.camera)];
                for(let offset=-24;offset<=24;offset+=4){
                    const a=(pose.heading+offset)*Math.PI/180;
                    wedge.push(map.layerPointToLatLng(origin.add([70*Math.sin(a),-70*Math.cos(a)])));
                }
                fan.setLatLngs(wedge);
            }
            if(editable){
                q("#heading-value").textContent=pose.heading===null?"방향 선택":north(pose.heading);
                q("#save").disabled=busy || !pose.object || !pose.camera || pose.heading===null;
            }
        }
        if(editable){
            root.querySelectorAll("[data-point]").forEach(b=>b.onclick=()=>select(b.dataset.point));
            map.on("click",e=>{pose[mode]=point(e.latlng.wrap());redraw();});
            select(pose.object && !pose.camera?"camera":"object");
        }
        map.on("zoomend",redraw);
        redraw();
        cleanup=()=>{view={center:map.getCenter(),zoom:map.getZoom()};io.stop();map.remove();};
        return {map,redraw};
    }
    function editor(){
        panel("edit","위치 등록",'<p class="step">2 / 2 · 선택</p><div class="points"><button data-point="object">물체 핀</button><button data-point="camera">촬영 당시 내 위치</button></div><p>위치를 선택한 뒤 지도를 누르세요. 핀을 끌어 미세 조정할 수 있어요.</p><div class="hunt-map"></div><button id="locate" class="quiet">내 현재 위치 가져오기</button><label class="angle">카메라 방향 <output id="heading-value"></output><input id="angle" type="range" min="0" max="359" step="1"></label><div class="tools"><button class="quiet" id="north">북쪽 0°</button><button class="quiet" id="compass">휴대폰 방향 읽기</button></div><button id="save">위치와 방향 저장</button><button class="quiet" id="skip">건너뛰고 완료</button>');
        const {map,redraw}=mountMap(true);
        const slider=q("#angle");
        slider.value=pose.heading??0;
        function setAngle(a){pose.heading=escapeHeading(a);slider.value=pose.heading;redraw();}
        slider.oninput=()=>setAngle(Number(slider.value));q("#north").onclick=()=>setAngle(0);
        q("#locate").onclick=async event=>{
            const btn=event.currentTarget;btn.disabled=true;
            try{const fix=await io.fix();if(!btn.isConnected)return;pose.camera=fix;map.setView(ll(fix),18);redraw();tell("");}
            catch(e){if(btn.isConnected)tell(e.message);}finally{btn.disabled=false;}
        };
        q("#compass").onclick=async event=>{
            const btn=event.currentTarget;btn.disabled=true;tell("휴대폰을 세워 물체를 향해 주세요.");
            let timer;
            const end=()=>{clearTimeout(timer);btn.disabled=false;io.stop();};
            timer=setTimeout(()=>{if(btn.isConnected && btn.disabled){end();tell("방향을 읽지 못했어요. 슬라이더로 지정하세요.");}},8000);
            try{await io.headings(a=>{if(btn.isConnected && Number.isFinite(a)){end();setAngle(a);tell("");}});}
            catch(e){if(btn.isConnected){end();tell(e.message);}}
        };
        q("#save").onclick=()=>finish(true);
        q("#skip").onclick=()=>finish(false);
    }
    async function finish(include){
        if(busy)return;
        busy=true;stage.inert=true;tell("저장 중…");
        try {
            const result=await io.save({target_id:io.target,revision,pose:include?pose:null});
            revision=result.revision;saved=include;
            panel("done","등록 완료",'<p class="result"></p>'+(saved?'<div class="hunt-map"></div>':'')+'<button id="room">미션으로 돌아가기</button>');
            q(".result").textContent=saved?"물체 핀과 촬영 위치, "+north(pose.heading)+" 방향을 저장했어요.":"물체만 등록했어요.";
            if(saved)mountMap(false);
            q("#room").onclick=()=>io.leave();
        }catch(e){tell(e.message);}finally{busy=false;stage.inert=false;}
    }
    async function initEditor(){
        panel("load","위치 등록","");
        try {
            const data=await io.read();
            if(data.target_id!==io.target || (!window.HuntNative && new URLSearchParams(location.search).has("target") && Number(new URLSearchParams(location.search).get("target"))!==io.target))
                throw new Error("물체가 다시 등록됐어요. 미션에서 위치 등록을 다시 여세요.");
            revision=data.revision;
            if(data.pose) pose=data.pose;
            else if(data.capture_position)pose.camera=data.capture_position;
            editor();
        }catch(e){tell(e.message);}
    }
    function radar(){
        panel("radar","보물찾기",`
            <aside><button class="shape" aria-label="찾을 물체 확대"><img alt="찾을 물체"><small>찾을 물체</small></button>
            <button class="sound" aria-label="레이더 소리" aria-pressed="false">♩</button></aside>
            <div class="radar-field"><div class="dial"><strong id="score">—</strong></div></div>
            <div class="radar-actions"><meter min="0" max="100" value="0" aria-label="레이더 강도"></meter>
            <button id="activate">레이더 켜기</button><button class="quiet" id="camera">보물 촬영하기</button></div>
            <dialog><img alt="등록한 물체 확대"><button>닫기</button></dialog>`);
        document.documentElement.classList.add("radar-screen");
        const mast=document.createElement("div");
        mast.className="radar-heading";
        root.prepend(mast);
        mast.append(q(".hunt-top"),q("h1"),q("aside"));
        const img=q(".shape img"),dialog=q("dialog");
        async function shape(){
            try{const url=await io.image("silhouette");if(!url)throw Error();img.src=url;await img.decode();}
            catch{try{img.src=await io.image("photo");await img.decode();}catch{q(".shape").hidden=true;}}
        }
        shape();
        q(".shape").onclick=()=>{dialog.querySelector("img").src=img.src;dialog.showModal();};
        dialog.querySelector("button").onclick=()=>dialog.close();
        let active=false,epoch=0,angle=null,hint=null,expires=0,timer,refresh,sound=false,audio,lastBeep=0;
        let lastPoint=null, lastQuery=0;
        const score=q("#score"),meter=q("meter"),activate=q("#activate");
        function paint(){
            const valid=Number.isFinite(angle) && hint && Date.now()<expires;
            const alignment=valid?Math.max(0,Math.cos((angle-hint.bearing)*Math.PI/180)):0;
            const value=valid?Math.round(100*hint.proximity*alignment**2):0;
            score.textContent=valid?String(value):"—";meter.value=value;
            q(".dial").style.setProperty("--sweep",valid?((hint.bearing-angle+360)%360)+"deg":"0deg");
            if(sound && audio && value>0 && performance.now()-lastBeep>1200-value*9){
                lastBeep=performance.now();
                const osc=audio.createOscillator(),gain=audio.createGain(),t=audio.currentTime;
                osc.frequency.value=420+3*value;gain.gain.setValueAtTime(.05,t);gain.gain.exponentialRampToValueAtTime(.001,t+.07);
                osc.connect(gain).connect(audio.destination);osc.start(t);osc.stop(t+.08);
            }
        }
        async function update(run){
            try{
                const fix=await io.fix();
                if(run!==epoch)return;
                const moved=lastPoint ? L.latLng(ll(lastPoint)).distanceTo(ll(fix)) : Infinity;
                if(!hint || moved>=3 || Date.now()-lastQuery>=60000){
                    const next=await io.hint(fix);
                    if(run!==epoch)return;
                    hint=next;lastPoint=fix;lastQuery=Date.now();
                }
                expires=Date.now()+20000;
                tell(angle===null?"휴대폰을 세워 방향 센서를 확인해 주세요.":"");
            }catch(e){if(run!==epoch)return;hint=null;tell(e.message);}
            if(run===epoch){paint();refresh=setTimeout(()=>update(run),10000);}
        }
        function stop(){
            active=false;epoch++;clearInterval(timer);clearTimeout(refresh);io.stop();angle=null;hint=null;
            sound=false;q(".sound").setAttribute("aria-pressed","false");if(audio){audio.close().catch(()=>{});audio=null;}
            paint();activate.textContent="레이더 켜기";
        }
        activate.onclick=async()=>{
            if(active){stop();return;}
            active=true;const run=++epoch;activate.textContent="레이더 끄기";
            try{await io.headings(a=>{if(active){angle=Number.isFinite(a)?a:null;if(angle!==null && hint)tell("");paint();}});}
            catch(e){if(run===epoch){stop();tell(e.message);}return;}
            if(run!==epoch)return;
            timer=setInterval(paint,180);update(run);
        };
        q(".sound").onclick=async()=>{
            if(!active){tell("레이더를 먼저 켜세요.");return;}
            try{if(!audio)audio=new (window.AudioContext||window.webkitAudioContext)();await audio.resume();
                sound=!sound;q(".sound").setAttribute("aria-pressed",String(sound));}
            catch{tell("이 기기에서는 소리를 켤 수 없어요.");}
        };
        q("#camera").onclick=()=>{stop();io.leave(true);};
        const hidden=()=>{if(document.hidden && active)stop();};
        document.addEventListener("visibilitychange",hidden);
        cleanup=()=>{stop();document.removeEventListener("visibilitychange",hidden);};
        window.huntPause=()=>{if(active)stop();};
    }
    if(io.config.mode==="edit")initEditor();else radar();
})();
