const test = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const vm = require("node:vm");

test("탐색 신호 유지, 방향 이탈, 재시작, 촬영 진입", async () => {
    const nodes = new Map();
    function element(key) {
        if (!nodes.has(key)) nodes.set(key, {
            querySelector: element, prepend() {}, append() {}, setAttribute() {},
            classList: {toggle() {}, add() {}}, style: {setProperty() {}}, decode: async () => {},
        });
        return nodes.get(key);
    }
    let time = 1000, tick, direction, capture = false, proximity = 0.5;
    let gps, gpsFailure, distance = 79.2;
    const context = {
        document: {getElementById: element, createElement: element, documentElement: element("html"), addEventListener() {}},
        window: {addEventListener() {}}, Date: {now: () => time}, performance: {now: () => time},
        setInterval(callback) { tick = callback; return 1; }, clearInterval() {}, setTimeout() {}, clearTimeout() {},
        L: {latLng: () => ({distanceTo: () => 0})},
        huntIO: {config: {mode: "radar"}, image: async () => "shape", fix: async () => ({latitude: 37, longitude: 127}),
            watchFix(receive,fail) { gps=receive;gpsFailure=fail;receive({longitude:127,latitude:37});return ()=>{gps=null;}; },
            hint: async () => ({proximity, distance_m: proximity===1?4:distance, bearing: 0, rank: 2, players: 3}), headings: async callback => { direction = callback; },
            stop() {}, leave(toCamera) { capture = toCamera; }},
    };
    vm.runInNewContext(readFileSync(require.resolve("../Service_System/missions/static/missions/treasure/hunt.js"), "utf8"), context);
    const start = element("#activate"), camera = element("#hunt-capture");
    async function play() { await start.onclick(); await new Promise(setImmediate); }
    await play();
    const dot = element("#treasure-dot");
    assert.equal(dot.hidden, true);
    assert.equal(element("#distance").textContent, "79 m");
    distance=10;
    await gps({latitude:37,longitude:127,accuracy_m:10});
    assert.equal(element("#score").textContent,"100점");
    direction(180);
    assert.equal(element("#score").textContent,"100점");
    assert.equal(element("#distance").textContent,"10 m");
    distance=10.01;
    await gps({latitude:37,longitude:127,accuracy_m:10});
    assert.equal(element("#score").textContent,"0점");
    distance=77.3;
    await gps({latitude:37.000017,longitude:127});
    assert.equal(element("#distance").textContent, "77 m");
    gpsFailure(new Error("GPS 신호 대기"));
    assert.equal(element("#distance").textContent, "77 m");
    assert.match(element("#gps-quality").textContent,/마지막 측정/);
    assert.equal(camera.disabled,true);
    await gps({latitude:37.000017,longitude:127,accuracy_m:5});
    assert.match(element("#gps-quality").textContent,/5 m/);
    for (const [angle, expected] of [[300,100],[60,100],[61,99],[90,75],[270,75],[120,50],[180,0]]) {
        direction(angle);
        assert.equal(element("#score").textContent, expected+"점");
    }
    direction(0);
    assert.equal(dot.style.left, "50%");
    assert.equal(dot.style.top, "26.5%");
    direction(90);
    assert.equal(dot.style.left, "26.5%");
    assert.equal(dot.style.top, "50%");
    await start.onclick();
    assert.equal(dot.hidden, true);
    proximity = 1;
    await play();
    assert.equal(element("#distance").textContent, "4 m");
    assert.equal(element("#hunt-rank").textContent, "2위 / 3명");
    camera.onclick();
    assert.equal(capture, false);
    direction(0);
    assert.equal(dot.style.left, "50%");
    assert.equal(dot.style.top, "50%");
    time += 1500; tick();
    assert.equal(camera.disabled, true);
    direction(91);
    assert.equal(element("#lock-progress").value, 0);
    direction(90);
    time += 2000; tick();
    assert.equal(camera.disabled, false);
    time += 16000; tick();
    assert.equal(camera.disabled, true);
    await start.onclick();
    await play();
    direction(0);
    time += 2000; tick();
    assert.equal(element("#hunt-rank").textContent, "2위 / 3명");
    camera.onclick();
    assert.equal(capture, true);
});
