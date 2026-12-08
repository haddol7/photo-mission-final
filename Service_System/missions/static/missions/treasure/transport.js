"use strict";
const huntIO = (() => {
    const native = window.HuntNative;
    const config = native ? JSON.parse(native.config()) : document.getElementById("hunt").dataset;
    const target = Number(config.target), prefix = "missions/" + Number(config.mission) + "/";
    const pending = new Map();
    let sequence = 0, listen = null;
    function nativeRequest(action, data = {}) {
        return new Promise((resolve, reject) => {
            const id = ++sequence;
            const timer = setTimeout(() => {pending.delete(id); reject(new Error("응답 시간이 지났어요. 다시 시도하세요."));}, 30000);
            pending.set(id, (value, problem) => {clearTimeout(timer); problem ? reject(new Error(problem)) : resolve(value);});
            native.request(id, action, JSON.stringify(data));
        });
    }
    window.huntReply = (id, value, problem) => {pending.get(id)?.(value, problem); pending.delete(id);};
    window.huntHeading = value => listen?.(value);
    function orientation(e) {
        if (Number.isFinite(e.webkitCompassHeading) && e.webkitCompassHeading >= 0) {
            if (e.webkitCompassAccuracy < 0 || e.webkitCompassAccuracy > 45) return;
            listen?.(e.webkitCompassHeading);
        } else if (e.absolute && [e.alpha,e.beta,e.gamma].every(Number.isFinite)) {
            const rad = Math.PI / 180, a=e.alpha*rad, b=e.beta*rad, g=e.gamma*rad;
            const x=-Math.cos(a)*Math.sin(g)-Math.sin(a)*Math.sin(b)*Math.cos(g);
            const y=-Math.sin(a)*Math.sin(g)+Math.cos(a)*Math.sin(b)*Math.cos(g);
            if (Math.hypot(x,y) > .2) listen?.((Math.atan2(x,y)/rad+360)%360);
        }
    }
    return {
        config, target,
        saveSettings: data => nativeRequest("settings",data),
        watchFix: native ? null : (receive, fail) => {
            if(!navigator.geolocation)throw new Error("이 기기에서 위치를 확인할 수 없어요.");
            const gps=navigator.geolocation;
            let closed=false, polling=false, lastEvent=Date.now(), lastTimestamp=-1;
            const options={enableHighAccuracy:true,maximumAge:0,timeout:10000};
            function accept(position){
                if(closed || position.timestamp<=lastTimestamp)return;
                const {latitude,longitude,accuracy}=position.coords;
                if(!Number.isFinite(accuracy) || accuracy<=0 || Date.now()-position.timestamp>20000){
                    fail(new Error("새 GPS 위치를 기다리고 있어요."));
                    return;
                }
                lastTimestamp=position.timestamp;
                lastEvent=Date.now();
                receive({latitude,longitude,accuracy_m:accuracy,measured_at:position.timestamp});
            }
            function problem(error){
                if(!closed)fail(new Error(error.code===1?"위치 접근을 허용해 주세요.":"GPS 신호를 기다리고 있어요."));
            }
            const id=gps.watchPosition(accept,problem,options);
            const timer=setInterval(()=>{
                if(polling || Date.now()-lastEvent<5000)return;
                polling=true;
                const previous=lastTimestamp;
                gps.getCurrentPosition(p=>{polling=false;accept(p);},e=>{
                    polling=false;
                    if(lastTimestamp===previous)problem(e);
                },options);
            },5000);
            return ()=>{closed=true;clearInterval(timer);gps.clearWatch(id);};
        },
        read: () => native ? nativeRequest("read") : missionAPI(prefix+"treasure/"),
        save: data => native ? nativeRequest("save",data) : missionAPI(prefix+"treasure/",data),
        async hint(point) {
            const data={latitude:point.latitude,longitude:point.longitude,target_id:target};
            if(point.accuracy_m)data.accuracy_m=point.accuracy_m;
            if(native)return nativeRequest("hint",data);
            const controller=new AbortController();
            const timeout=setTimeout(()=>controller.abort(),8000);
            try{return await missionAPI(prefix+"radar/",data,{signal:controller.signal});}
            finally{clearTimeout(timeout);}
        },
        async fix() {
            const p=native ? await nativeRequest("fix") : await currentPosition();
            if (!(p.accuracy_m>0) || (config.mode!=="radar" && p.accuracy_m>30) || p.location_age_ms>30000) throw new Error("위치 오차가 커요. 실외에서 다시 확인하세요.");
            const point={latitude:p.latitude,longitude:p.longitude};
            if(config.mode==="radar")return {...point,accuracy_m:p.accuracy_m,measured_at:Date.now()-p.location_age_ms};
            return point;
        },
        async headings(callback) {
            listen=callback;
            if(native) { await nativeRequest("compass"); return; }
            const sensor=window.DeviceOrientationEvent;
            if(!sensor) throw new Error("이 기기에서는 방향 센서를 사용할 수 없어요.");
            if(typeof sensor.requestPermission==="function" && await sensor.requestPermission(true)!=="granted") throw new Error("방향 센서 접근을 허용해 주세요.");
            window.addEventListener("deviceorientationabsolute",orientation);
            window.addEventListener("deviceorientation",orientation);
        },
        stop() { listen=null; window.removeEventListener("deviceorientationabsolute",orientation); window.removeEventListener("deviceorientation",orientation); if(native) native.stopCompass(); },
        leave(capture=false) { if(native) native.leave(capture); else location.assign(capture ? config.capture : config.room); },
        async image(kind) { return native ? await nativeRequest(kind) : kind==="photo" ? config.photo : "/api/v1/"+prefix+"silhouette/?target="+target; }
    };
})();
