const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const {test} = require("node:test");
const vm = require("node:vm");

const script = readFileSync(path.join(__dirname, "../Service_System/missions/static/missions/camera.js"), "utf8");

function cameraFixture(purpose) {
    let time = 0;
    let nextTimer = 0;
    const timers = new Map();
    const elements = new Map();
    const element = name => {
        if (!elements.has(name)) elements.set(name, {style:{}, hidden:true, textContent:""});
        return elements.get(name);
    };
    Object.assign(element("#camera"), {dataset:{purpose}, querySelector:element});
    const sent = [];
    const run = {id:"session", seq:0, channel:{readyState:"open", send:packet=>sent.push(JSON.parse(packet))}};
    const context = vm.createContext({
        document:{querySelector:name => name === "#finish" && purpose === "verify" ? null : element(name)},
        window:{addEventListener() {}},
        cameraAim:()=>({canFinish:()=>true, lock() {}}),
        performance:{now:()=>time},
        setTimeout(fn, ms) { timers.set(++nextTimer,{fn,due:time+ms}); return nextTimer; },
        clearTimeout(id) { timers.delete(id); },
        run,
    });
    vm.runInContext(script+"\ncurrent = run;",context);
    return {
        sent, element,
        at(ms) {
            while (true) {
                const next = [...timers].filter(([, task]) => task.due <= ms).sort((a,b)=>a[1].due-b[1].due)[0];
                if (!next) break;
                const [id, task] = next;
                timers.delete(id);
                time=task.due;
                task.fn();
            }
            time=ms;
        },
        guide(seq, fields = {}) {
            context.event = {data:JSON.stringify({type:"guide", session_id:run.id, seq, direction:"hold",
                source_frame_id:seq+40, reason:"타겟을 선명하게 촬영하세요.", ...fields})};
            vm.runInContext("guidance(run, event);",context);
        },
    };
}

test("short direction changes do not flicker, while a sustained direction replaces the old arrow", () => {
    const camera = cameraFixture("register");
    camera.guide(1,{direction:"left"});
    assert.equal(camera.element("#guide").textContent,"←");
    camera.at(400);
    camera.guide(2,{direction:"right"});
    camera.at(800);
    camera.guide(3,{direction:"left"});
    camera.at(1900);
    camera.guide(4,{direction:"right"});
    assert.equal(camera.element("#guide").textContent,"←");
    camera.at(2300);
    camera.guide(5,{direction:"right"});
    assert.equal(camera.element("#guide").textContent,"→");
    camera.at(6801);
    assert.equal(camera.element("#guide").hidden,true);
    assert.equal(camera.sent.length,0);
});

test("verification marks the current observed object and submits a valid decision only once", () => {
    const camera = cameraFixture("verify");
    const outline = camera.element("#observed-object");
    camera.guide(1,{object_region:[.2,.1,.5,.7]});
    assert.equal(outline.hidden,false);
    assert.equal(outline.style.left,"20%");
    camera.at(4501);
    assert.equal(outline.hidden,true);
    camera.guide(2,{ready:true,source_frame_id:0});
    camera.guide(3,{ready:true,session_id:"other-session"});
    assert.deepEqual(camera.sent,[]);
    camera.guide(4,{ready:true,source_frame_id:77});
    camera.guide(5,{ready:true,source_frame_id:78});
    assert.deepEqual(camera.sent,[{type:"finish",guide_seq:4,source_frame_id:77}]);
});

test("verification removes the old movement arrow on the first hold message", () => {
    const camera = cameraFixture("verify");
    camera.guide(1,{direction:"right",reason:"오른쪽으로 움직여 주세요."});
    assert.equal(camera.element("#guide").hidden,false);
    camera.at(800);
    camera.guide(2,{direction:"hold",reason:"등록 사진과 같은 면을 비춰 주세요."});
    assert.equal(camera.element("#guide").hidden,true);
    assert.equal(camera.element("#status").textContent,"등록 사진과 같은 면을 비춰 주세요.");
    assert.deepEqual(camera.sent,[]);
});

test("verification outline follows observations independently of late and expired decisions", () => {
    const camera = cameraFixture("verify");
    const outline = camera.element("#observed-object");
    const box = [.2,.1,.5,.7];
    camera.guide(1,{type:"observation",source_frame_id:1,object_region:box,ttl_ms:4200});
    camera.at(2100);
    camera.guide(2,{source_frame_id:1,ttl_ms:500,object_region:box});
    camera.at(2800);
    assert.equal(outline.hidden,false);
    camera.guide(3,{source_frame_id:0});
    assert.equal(outline.hidden,false);
    camera.guide(4,{type:"observation",source_frame_id:2,object_region:[.3,.1,.5,.7],ttl_ms:4000});
    camera.guide(5,{source_frame_id:1,object_region:null});
    camera.at(4300);
    assert.equal(outline.style.left,"30%");
    assert.equal(outline.hidden,false);
    camera.guide(6,{type:"observation",source_frame_id:3,object_region:null});
    assert.equal(outline.hidden,true);
    assert.deepEqual(camera.sent,[]);
});
