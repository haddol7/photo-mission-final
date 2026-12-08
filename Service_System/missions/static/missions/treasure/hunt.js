"use strict";
(() => {
    const root=document.getElementById("hunt"), io=huntIO;
    const embedded=io.config.mode==="mission";
    const q=selector=>root.querySelector(selector);
    const point=p=>({latitude:p.lat,longitude:p.lng});
    const ll=p=>[p.latitude,p.longitude];
    const north=a=>["북","북동","동","남동","남","남서","서","북서"][Math.round(a/45)%8]+" "+Math.round(a)+"°";
    const escapeHeading=a=>Math.round((a+360)%360)%360;
    if(!embedded)root.innerHTML='<header class="hunt-top"><button class="quiet" id="back">‹ 뒤로</button><strong>눈도장</strong></header><h1></h1><div id="stage"></div><p id="hunt-message" role="status"></p>';
    const stage=q("#stage"), message=q("#hunt-message");
    let screen, busy=false, cleanup=()=>{};
    const tell=text=>{message.textContent=text;};
    function back(){
        if(busy)return;
        if(screen==="settings-map") schedulePage();
        else if(screen==="done") editor();
        else if(screen==="edit" && !io.config.fromSettings) registered();
        else {cleanup();io.leave();}
    }
    window.huntBack=back;
    if(!embedded)q("#back").onclick=back;
    window.addEventListener("pagehide",()=>cleanup());
    function panel(name,title,markup) {
        cleanup();cleanup=()=>{};screen=name;tell("");q("h1").textContent=title;stage.innerHTML=markup;
        root.classList.toggle("hunting",name==="radar");
    }
    let revision=0, pose={object:null,camera:null,heading:null}, saved=false, view=null;
    function registered(){
        panel("object","타겟 등록 완료",'<p class="name"></p><img class="reference" alt="등록한 타겟"><button id="next">다음 · 위치 등록</button><button class="quiet" id="room">미션으로 돌아가기</button>');
        q(".name").textContent=io.config.name;
        const img=q(".reference");io.image("photo").then(url=>{if(url)img.src=url;else img.hidden=true;}).catch(()=>img.hidden=true);
        q("#next").onclick=editor;q("#room").onclick=()=>io.leave();
    }
    function pinIcon(type) {
        return L.divIcon({className:"hunt-marker "+type,html:"<span></span>",iconSize:[32,40],iconAnchor:type==="object"?[16,35]:[16,20]});
    }
    function mountMap(editable, changed=()=>{}, previewRange=null) {
        const map=L.map(q(".hunt-map"),{maxZoom:19,minZoom:2,worldCopyJump:true});
        const tiles=L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png",{maxZoom:19,
            referrerPolicy:"strict-origin-when-cross-origin",
            attribution:'&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'}).addTo(map);
        const tileStatus=q(".tile-status");
        if(tileStatus){
            tiles.on("loading",()=>{tileStatus.hidden=true;});
            tiles.on("tileerror",()=>{tileStatus.hidden=false;});
        }
        const points=[pose.camera,pose.object].filter(Boolean).map(ll);
        if(!points.length && previewRange?.())points.push(ll(previewRange().center));
        if(editable && view)map.setView(view.center,view.zoom);
        else if(points.length===2 && !L.latLng(points[0]).equals(points[1]))map.fitBounds(points,{padding:[32,32],maxZoom:18});
        else map.setView(points[0]||[36.4,127.8],points.length?18:7);
        const markers={},fan=L.polygon([],{color:"#196ab0",fillColor:"#258cea",fillOpacity:.28,weight:1,interactive:false}).addTo(map);
        const circle=previewRange && L.circle([0,0],{color:"#247456",fillOpacity:.14,weight:2,interactive:false});
        let mode="object";
        function select(key){
            mode=key;root.querySelectorAll("[data-point]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.point===key)));
        }
        function redraw(){
            for(const key of ["camera","object"]){
                if(!pose[key]){
                    if(markers[key]){markers[key].remove();delete markers[key];}
                    continue;
                }
                if(!markers[key]){
                    const marker=L.marker(ll(pose[key]),{draggable:editable,icon:pinIcon(key),title:key==="camera"?"촬영 당시 내 위치":"타겟 위치"}).addTo(map);
                    markers[key]=marker;
                    if(editable){
                        marker.on("dragstart",()=>select(key));
                        marker.on("drag",()=>{pose[key]=point(marker.getLatLng().wrap());changed();redraw();});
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
            }else fan.setLatLngs([]);
            if(circle){
                const range=previewRange();
                if(range) circle.setLatLng(ll(range.center)).setRadius(range.radius).addTo(map);
                else circle.remove();
            }
            if(editable){
                q("#heading-value").textContent=pose.heading===null?"방향 선택":north(pose.heading);
                if(!embedded && screen!=="settings-map")q("#save").disabled=busy || !pose.object || !pose.camera || pose.heading===null;
            }
        }
        if(editable){
            root.querySelectorAll("[data-point]").forEach(b=>b.onclick=()=>select(b.dataset.point));
            map.on("click",e=>{pose[mode]=point(e.latlng.wrap());changed();redraw();});
            select(pose.object && !pose.camera?"camera":"object");
        }
        map.on("zoomend",redraw);
        redraw();
        cleanup=()=>{view={center:map.getCenter(),zoom:map.getZoom()};io.stop();map.remove();};
        function fitRange(){
            if(circle && map.hasLayer(circle))map.fitBounds(circle.getBounds(),{padding:[20,20],maxZoom:18});
        }
        return {map,redraw,fitRange};
    }
    const poseControls=`
            <div class="points"><button type="button" data-point="object">타겟 핀</button><button type="button" data-point="camera">촬영 위치</button></div>
            <p>수정할 위치를 고른 뒤 지도를 누르거나 핀을 끌어 옮기세요.</p>
            <div class="hunt-map" aria-label="타겟 핀과 촬영 위치 지도" role="region"></div>
            <p class="tile-status" role="status" hidden>배경 지도를 불러오지 못했어요. 저장된 핀과 방향은 지도 영역에서 볼 수 있어요.</p>
            <button type="button" id="locate" class="quiet">내 현재 위치 가져오기</button>
            <label class="place-name">장소 이름 <small>(선택)</small><input id="place-name" type="text" maxlength="100" placeholder="예: 서천동 주민센터 입구"></label>
            <div class="angle"><label for="angle">카메라 방향</label><output id="heading-value" for="angle"></output><input id="angle" type="range" min="0" max="359" step="1"></div>
            <div class="tools"><button type="button" class="quiet" id="north">북쪽 0°</button><button type="button" class="quiet" id="compass">휴대폰 방향 읽기</button></div>
        `;
    function bindPoseControls({map,redraw}, changed=()=>{}){
        const placeName=q("#place-name");
        placeName.value=pose.place_name??"";
        placeName.oninput=()=>{pose.place_name=placeName.value;changed();};
        const slider=q("#angle");
        slider.value=pose.heading??0;
        function setAngle(a){pose.heading=escapeHeading(a);slider.value=pose.heading;changed();redraw();}
        slider.oninput=()=>setAngle(Number(slider.value));q("#north").onclick=()=>setAngle(0);
        q("#locate").onclick=async event=>{
            const btn=event.currentTarget;btn.disabled=true;
            try{const fix=await io.fix();if(!btn.isConnected)return;pose.camera=fix;changed();map.setView(ll(fix),18);redraw();tell("");}
            catch(e){if(btn.isConnected)tell(e.message);}finally{btn.disabled=false;}
        };
        q("#compass").onclick=async event=>{
            const btn=event.currentTarget;btn.disabled=true;tell("휴대폰을 세워 타겟를 향해 주세요.");
            let timer;
            const end=()=>{clearTimeout(timer);btn.disabled=false;io.stop();};
            timer=setTimeout(()=>{if(btn.isConnected && btn.disabled){end();tell("방향을 읽지 못했어요. 슬라이더로 지정하세요.");}},8000);
            try{await io.headings(a=>{if(btn.isConnected && Number.isFinite(a)){end();setAngle(a);tell("");}});}
            catch(e){if(btn.isConnected){end();tell(e.message);}}
        };
    }
    function editor(){
        panel("edit","위치 등록",'<p class="step">2 / 2 · 선택</p>'+poseControls+
            '<button id="save">위치와 방향 저장</button><button class="quiet" id="skip">건너뛰고 완료</button>');
        bindPoseControls(mountMap(true));
        q("#save").onclick=()=>finish(true);
        q("#skip").onclick=()=>finish(false);
    }
    function missionEditor(){
        const initial=JSON.parse(document.getElementById("mission-map-data").textContent);
        const form=root.closest("form"), payload=form.elements.pose_payload;
        const radius=form.elements.radius_m;
        if(initial.pose)pose=initial.pose;
        else if(initial.capture_position)pose.camera=initial.capture_position;
        stage.innerHTML=poseControls;
        stage.append(document.getElementById("verification-controls"));
        let edited=false;
        const changed=()=>{edited=true;tell("");};
        const drawing=mountMap(true,changed,()=>{
            const center=pose.object || (!edited && !payload.value ? initial.verification_center : null);
            const meters=Number(radius.value);
            return center && meters>=10 && meters<=500 ? {center,radius:meters} : null;
        });
        bindPoseControls(drawing,changed);
        drawing.fitRange();
        radius.addEventListener("input",drawing.redraw);
        radius.addEventListener("change",drawing.fitRange);
        const skipDialog=form.querySelector("#skip-location-dialog");
        form.querySelector("#skip-location").onclick=()=>skipDialog.showModal();
        form.querySelector("#cancel-skip-location").onclick=()=>skipDialog.close();
        form.addEventListener("submit",event=>{
            if(event.submitter?.value==="skip" || !edited)return;
            if(!pose.object || !pose.camera || pose.heading===null){
                event.preventDefault();
                tell("타겟 핀, 촬영 위치, 촬영 방향을 모두 설정하거나 건너뛰어 주세요.");
                message.scrollIntoView({block:"nearest"});
                return;
            }
            payload.value=JSON.stringify({pose});
        });
    }
    async function finish(include){
        if(busy)return;
        busy=true;stage.inert=true;tell("저장 중…");
        try {
            const result=await io.save({target_id:io.target,revision,pose:include?pose:null});
            revision=result.revision;saved=include;
            if(result.pose)pose=result.pose;
            panel("done","등록 완료",'<p class="result"></p>'+(saved?'<div class="hunt-map"></div>':'')+
                (io.config.settings?'<a class="action-link" id="settings">'+(io.config.fromSettings?"위치 설정으로 돌아가기":"미션 설정")+'</a>':'')+
                (io.config.fromSettings?'':'<button class="quiet" id="room">미션으로 돌아가기</button>'));
            if(io.config.settings)q("#settings").href=io.config.settings;
            q(".result").textContent=saved?"타겟 핀과 촬영 위치, "+north(pose.heading)+" 방향을 저장했어요.":"타겟만 등록했어요.";
            if(saved)mountMap(false);
            if(q("#room"))q("#room").onclick=()=>io.leave();
        }catch(e){tell(e.message);}finally{busy=false;stage.inert=false;}
    }
    async function initEditor(){
        panel("load","위치 등록","");
        try {
            const data=await io.read();
            if(data.target_id!==io.target || (!window.HuntNative && new URLSearchParams(location.search).has("target") && Number(new URLSearchParams(location.search).get("target"))!==io.target))
                throw new Error("타겟가 다시 등록됐어요. 미션에서 위치 등록을 다시 여세요.");
            revision=data.revision;
            if(data.pose) pose=data.pose;
            else if(data.capture_position)pose.camera=data.capture_position;
            if(io.config.mode==="settings")schedulePage();else editor();
        }catch(e){tell(e.message);}
    }
    function radar(){
        panel("radar","보물찾기",`
            <aside><button class="shape" aria-label="찾을 타겟 확대"><img alt="찾을 타겟"><small>찾을 타겟</small></button>
            <button class="sound" aria-label="레이더 소리" aria-pressed="false">♩</button></aside>
            <div class="radar-field"><div class="dial"><span id="treasure-dot" role="img" aria-label="보물 위치" hidden></span></div></div>
            <div class="radar-actions"><div class="radar-readout"><span>방향 <strong id="score">—</strong></span><span>남은 거리 <strong id="distance">—</strong></span><span id="hunt-rank" aria-label="내 순위"></span></div><meter min="0" max="100" value="0" aria-label="방향 점수"></meter>
            <div class="hunt-lock"><small id="gps-quality"></small><span id="hunt-task" role="status">신호를 따라 보물을 찾아 촬영하세요.</span><progress id="lock-progress" max="2000" value="0" aria-label="보물 포착"></progress></div>
            <button id="activate">탐색 시작</button><button class="quiet" id="hunt-capture" disabled>보물 촬영하기</button></div>
            <dialog><img alt="등록한 타겟 확대"><button>닫기</button></dialog>`);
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
        let stopLocation=null;
        let lockStart=null, locked=false, headingAt=0;
        const score=q("#score"),meter=q("meter"),activate=q("#activate");
        const dot=q("#treasure-dot");
        function paint(){
            const hasFix=active && hint && Date.now()<expires;
            const valid=hasFix && Number.isFinite(angle) && Date.now()-headingAt<15000;
            const error=valid?Math.abs((angle-hint.bearing+540)%360-180):180;
            const fullScoreAngle=60;
            const directionScore=error<=fullScoreAngle?100:Math.floor(100*(180-error)/(180-fullScoreAngle));
            const withinAccuracy=hasFix && Number.isFinite(hint.accuracy_m) && hint.accuracy_m>0
                && Number.isFinite(hint.distance_m) && hint.distance_m<=hint.accuracy_m;
            const value=withinAccuracy?100:directionScore;
            const coarse=hasFix && hint.accuracy_m>30;
            const near=valid && !coarse && hint.proximity===1;
            if(!near)locked=false;
            if(!near || directionScore<75)lockStart=null;
            else if(lockStart===null)lockStart=performance.now();
            const held=lockStart===null?0:performance.now()-lockStart;
            if(held>=2000)locked=true;
            q("#lock-progress").value=locked?2000:held;
            q("#hunt-capture").disabled=!locked;
            const task=!active?"신호를 따라 보물을 찾아 촬영하세요.":locked?"보물 포착! 실루엣과 같은 타겟을 촬영하세요.":held>0?"그 방향을 유지하세요.":near?"도착했어요. 등록된 촬영 방향에 맞춰 주세요.":valid?"레이더가 가리키는 쪽으로 이동하세요.":"위치와 방향 확인 중";
            if(q("#hunt-task").textContent!==task)q("#hunt-task").textContent=task;
            score.textContent=valid || withinAccuracy?value+"점":"—";meter.value=value;
            q("#distance").textContent=active && Number.isFinite(hint?.distance_m)?Math.round(hint.distance_m)+" m":"—";
            q("#gps-quality").textContent=hasFix && hint.accuracy_m
                ? "GPS 오차 약 "+Math.ceil(hint.accuracy_m)+" m"+(withinAccuracy?" · 보물이 오차 범위 안에 있어요":"")+(coarse?" · 정확한 위치 대기 중":"")
                :active && hint && !hasFix?"마지막 측정 · 새 위치 대기 중":active && !hasFix?"GPS 위치 갱신 대기 중":"";
            q("#hunt-rank").textContent=active && hint?.rank ? hint.rank+"위 / "+hint.players+"명" : "";
            q(".dial").style.setProperty("--sweep",valid?((hint.bearing-angle+360)%360)+"deg":"0deg");
            dot.hidden=!valid;
            if(valid){
                const radians=(hint.bearing-angle)*Math.PI/180;
                const radius=47*(1-hint.proximity);
                dot.style.left=(50+radius*Math.sin(radians))+"%";
                dot.style.top=(50-radius*Math.cos(radians))+"%";
            }
            const signal=valid?value*hint.proximity:0;
            if(sound && audio && signal>0 && performance.now()-lastBeep>1200-signal*9){
                lastBeep=performance.now();
                const osc=audio.createOscillator(),gain=audio.createGain(),t=audio.currentTime;
                osc.frequency.value=420+3*signal;gain.gain.setValueAtTime(.05,t);gain.gain.exponentialRampToValueAtTime(.001,t+.07);
                osc.connect(gain).connect(audio.destination);osc.start(t);osc.stop(t+.08);
            }
        }
        async function update(run){
            try{
                const fix=await io.fix();
                if(run!==epoch)return;
                const next=await io.hint(fix);
                if(run!==epoch)return;
                hint={...next,accuracy_m:fix.accuracy_m};
                expires=(fix.measured_at??Date.now())+20000;
                tell(angle===null?"휴대폰을 세워 방향 센서를 확인해 주세요.":"");
            }catch(e){if(run!==epoch)return;hint=null;tell(e.message);}
            if(run===epoch){paint();refresh=setTimeout(()=>update(run),1000);}
        }
        function trackLocation(run){
            if(!io.watchFix){update(run);return;}
            let latest=null, sending=false, generation=0;
            function failed(error){
                if(run!==epoch)return;
                generation++;latest=null;expires=0;tell(error.message);paint();
            }
            stopLocation=io.watchFix(async fix=>{
                if(run!==epoch)return;
                latest=fix;
                if(sending)return;
                sending=true;
                while(latest && run===epoch){
                    const point=latest, version=generation;
                    latest=null;
                    try{
                        const next=await io.hint(point);
                        if(run!==epoch || version!==generation)continue;
                        hint={...next,accuracy_m:point.accuracy_m};
                        expires=(point.measured_at??Date.now())+20000;tell("");paint();
                    }catch(error){
                        if(run===epoch && version===generation){expires=0;tell(error.message);paint();}
                    }
                }
                sending=false;
            },failed);
        }
        function stop(){
            active=false;epoch++;clearInterval(timer);clearTimeout(refresh);stopLocation?.();stopLocation=null;io.stop();angle=null;hint=null;
            sound=false;q(".sound").setAttribute("aria-pressed","false");if(audio){audio.close().catch(()=>{});audio=null;}
            paint();activate.textContent="탐색 시작";
        }
        activate.onclick=async()=>{
            if(active){stop();return;}
            active=true;const run=++epoch;activate.textContent="탐색 중지";paint();
            timer=setInterval(paint,180);
            try{trackLocation(run);}catch(e){stop();tell(e.message);return;}
            try{await io.headings(a=>{if(active && run===epoch){angle=Number.isFinite(a)?a:null;headingAt=Date.now();if(angle!==null && hint)tell("");paint();}});}
            catch(e){if(run===epoch)tell(e.message);}
        };
        q(".sound").onclick=async()=>{
            if(!active){tell("레이더를 먼저 켜세요.");return;}
            try{if(!audio)audio=new (window.AudioContext||window.webkitAudioContext)();await audio.resume();
                sound=!sound;q(".sound").setAttribute("aria-pressed",String(sound));}
            catch{tell("이 기기에서는 소리를 켤 수 없어요.");}
        };
        q("#hunt-capture").onclick=()=>{paint();if(locked){stop();io.leave(true);}};
        const hidden=()=>{if(document.hidden && active)stop();};
        document.addEventListener("visibilitychange",hidden);
        cleanup=()=>{stop();document.removeEventListener("visibilitychange",hidden);};
        window.huntPause=()=>{if(active)stop();};
    }
    const schedule={kind:io.config.scheduleKind||"any",date:io.config.scheduleStart||"",description:io.config.condition||""};
    let radius=io.config.radius||50, poseEdited=false;
    function schedulePage(){
        panel("schedule","일자 설정",`<div class="schedule-native"><label>인증 일정<select id="recurrence">
            <option value="any">날짜 제한 없음</option><option value="once">특정 날짜</option>
            <option value="daily">매일</option><option value="weekly">매주</option><option value="monthly">매달</option>
            </select></label><label>기준일<input id="day" type="date"></label></div>
            <section class="schedule-calendar" aria-label="인증 일정 달력" hidden>
            <div class="calendar-modes" role="group" aria-label="반복 방식"></div>
            <div class="calendar-month"><button data-month="-1" aria-label="이전 달">‹</button><h3 id="calendar-month"></h3>
            <button data-month="1" aria-label="다음 달">›</button></div>
            <div class="calendar-week" aria-hidden="true">${[..."일월화수목금토"].map(d=>"<span>"+d+"</span>").join("")}</div>
            <div class="calendar-days"></div><p class="calendar-choice" role="status"></p></section>
            <label>설명<textarea id="description" maxlength="500"></textarea></label><button id="next">다음 · 위치 설정</button>`);
        const kind=q("#recurrence"),day=q("#day"),description=q("#description");
        kind.value=schedule.kind; day.value=schedule.date;description.value=schedule.description;
        q(".schedule-calendar").dataset.today=new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Seoul"}).format(new Date());
        initMissionCalendar(stage);
        q("#next").onclick=()=>{
            if(kind.value!=="any" && !day.value){tell("달력에서 기준일을 선택하세요.");return;}
            Object.assign(schedule,{kind:kind.value,date:day.value,description:description.value});
            settingsMap();
        };
    }
    function settingsMap(){
        panel("settings-map","위치 설정",poseControls+`<label>인증 반경 (m)<input id="radius" type="number" min="10" max="500"></label>
            <button id="save">미션 저장</button><button class="quiet" id="skip">위치 건너뛰기</button>
            <dialog><p>위치 설정을 건너뛸까요?</p><button id="confirm">건너뛰기</button><button id="cancel">취소</button></dialog>`);
        const field=q("#radius");field.value=radius;
        const drawing=mountMap(true,()=>{poseEdited=true;},()=>{
            const center=pose.object||io.config.center;
            return center && radius>=10 && radius<=500?{center,radius}:null;
        });
        bindPoseControls(drawing,()=>{poseEdited=true;});
        field.oninput=()=>{radius=Number(field.value);drawing.redraw();};drawing.fitRange();
        async function save(skip){
            if(busy)return;
            if(!skip && (!field.reportValidity() || !radius)){tell("반경은 10~500 m로 입력하세요.");return;}
            if(!skip && (poseEdited || !io.config.center) && (!pose.object || !pose.camera || pose.heading===null)){
                tell("타겟 핀, 촬영 위치, 촬영 방향을 지정하세요.");return;
            }
            busy=true;stage.inert=true;
            try{
                const data={condition:schedule.description,schedule_kind:schedule.kind,
                    schedule_start:schedule.kind==="any"?"":schedule.date,target_id:io.target,pose_revision:revision,
                    location_action:skip?"skip":"save"};
                if(!skip){data.radius_m=radius;if(poseEdited || pose.object)data.pose_payload={pose};}
                await io.saveSettings(data);io.leave();
            }catch(e){tell(e.message);}finally{busy=false;stage.inert=false;}
        }
        q("#save").onclick=()=>save(false);
        q("#skip").onclick=()=>q("dialog").showModal();
        q("#cancel").onclick=()=>q("dialog").close();
        q("#confirm").onclick=()=>{q("dialog").close();save(true);};
    }
    if(embedded)missionEditor();else if(["edit","settings"].includes(io.config.mode))initEditor();else radar();
})();
