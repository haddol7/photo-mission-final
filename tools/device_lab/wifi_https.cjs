// Windows LAN entry point. The Django API and TURN services stay on loopback.
"use strict";
const http = require("node:http");
const https = require("node:https");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");
const { X509Certificate } = require("node:crypto");
const { spawnSync } = require("node:child_process");
const { parseArgs } = require("node:util");

function options(args) {
  const { values } = parseArgs({
    args,
    options: {
      ip: { type: "string" },
      "https-port": { type: "string", default: "18443" },
      "cert-port": { type: "string", default: "8081" },
      "upstream-port": { type: "string", default: "8184" },
      "turn-port": { type: "string", default: "3480" },
    },
  });
  const ip = values.ip || "";
  if (!net.isIPv4(ip) || !/^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)/.test(ip)) {
    throw new Error("이 PC의 사설 LAN IPv4 주소를 --ip로 지정하세요.");
  }
  const adapter = Object.values(os.networkInterfaces()).flat().find(entry => entry.address === ip && entry.family === "IPv4");
  if (!adapter) throw new Error("이 PC에서 지정한 LAN 주소를 찾을 수 없습니다.");
  function port(name) {
    const number = Number(values[name]);
    if (!Number.isInteger(number) || number < 1 || number > 65535) throw new Error("잘못된 포트: " + name);
    return number;
  }
  return { ip, mask: adapter.netmask, tls: port("https-port"), bootstrap: port("cert-port"),
    upstream: port("upstream-port"), turn: port("turn-port") };
}

function issueFor(ip) {
  const root = path.resolve(__dirname, "../..").replace(/\\/g, "/").replace(/^([A-Za-z]):/, (_, drive) => "/mnt/" + drive.toLowerCase());
  const result = spawnSync("wsl.exe", ["-d", "Ubuntu", "--cd", root, "--exec", "sh", "-c",
    'exec "$HOME/.venvs/final_project/bin/python" tools/device_lab/wifi_cert.py "$1"', "wifi", ip],
    { encoding: "utf8", windowsHide: true, timeout: 30000 });
  if (result.error || result.status !== 0) throw new Error("WSL에서 Wi-Fi 테스트 인증서를 발급하지 못했습니다. Ubuntu와 프로젝트 가상환경을 확인하세요.");
  try {
    return JSON.parse(result.stdout);
  } catch {
    throw new Error("WSL에서 인증서 데이터를 받을 수 없습니다.");
  }
}

function addressNumber(ip) {
  return ip.split(".").reduce((total, part) => (total << 8) | Number(part), 0);
}

function localPeer(socket, config) {
  const remote = socket.remoteAddress || "";
  return net.isIPv4(remote) &&
    ((addressNumber(remote) ^ addressNumber(config.ip)) & addressNumber(config.mask)) === 0;
}

function hopHeadersRemoved(headers) {
  const clean = { ...headers };
  const named = (headers.connection || "").toLowerCase().split(",").map(field => field.trim());
  for (const name of [...named, "connection", "keep-alive", "proxy-connection", "proxy-authenticate",
                        "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade"]) delete clean[name];
  return clean;
}

function proxy(config, incoming, outgoing) {
  const authority = config.tls === 443 ? config.ip : config.ip + ":" + config.tls;
  if (incoming.headers.host !== authority || !incoming.url.startsWith("/") || incoming.url.startsWith("//")) {
    outgoing.writeHead(400).end();
    return;
  }
  const headers = hopHeadersRemoved(incoming.headers);
  for (const field of Object.keys(headers)) {
    if (field === "forwarded" || field === "x-real-ip" || field.startsWith("x-forwarded-")) delete headers[field];
  }
  headers.host = authority;
  headers["x-forwarded-proto"] = "https";
  const upstream = http.request({ host: "127.0.0.1", port: config.upstream, method: incoming.method,
    path: incoming.url, headers }, (reply) => {
    outgoing.writeHead(reply.statusCode, hopHeadersRemoved(reply.headers));
    reply.on("error", () => outgoing.destroy());
    reply.pipe(outgoing);
  });
  upstream.setTimeout(150000, () => upstream.destroy());
  upstream.on("error", () => {
    if (outgoing.headersSent) outgoing.destroy();
    else outgoing.writeHead(502, { "Content-Type": "text/plain; charset=utf-8" }).end("로컬 미션 서버에 연결할 수 없습니다.");
  });
  incoming.on("error", () => upstream.destroy());
  outgoing.on("close", () => { if (!outgoing.writableFinished) upstream.destroy(); });
  incoming.pipe(upstream);
}

function relay(client, port) {
  const upstream = net.connect({ host: "127.0.0.1", port });
  client.on("error", () => upstream.destroy());
  upstream.on("error", () => client.destroy());
  client.on("close", () => upstream.destroy());
  upstream.on("close", () => client.destroy());
  client.pipe(upstream).pipe(client);
}

async function start(config, credentials) {
  const ca = Buffer.from(credentials.ca, "base64");
  const certificate = new X509Certificate(ca);
  const app = https.createServer({ key: credentials.key, cert: credentials.cert, minVersion: "TLSv1.2" },
    (req, res) => proxy(config, req, res));
  const bootstrap = http.createServer((req, res) => {
    if (req.url !== "/mission-ca.cer" || !["GET", "HEAD"].includes(req.method)) return res.writeHead(404).end();
    res.writeHead(200, { "Content-Type": "application/x-x509-ca-cert", "Content-Length": ca.length,
      "Content-Disposition": 'attachment; filename="mission-ca.cer"', "Cache-Control": "no-store" });
    res.end(req.method === "HEAD" ? undefined : ca);
  });
  const turn = net.createServer(client => { if (localPeer(client, config)) relay(client, config.turn); });
  const listeners = [[app, config.tls], [bootstrap, config.bootstrap], [turn, config.turn]];
  const sockets = new Set();
  function close() {
    for (const [server] of listeners) if (server.listening) server.close();
    for (const socket of sockets) socket.destroy();
  }
  try {
    for (const [server, port] of listeners) {
      server.prependListener("connection", socket => {
        if (!localPeer(socket, config)) { socket.destroy(); return; }
        sockets.add(socket);
        socket.once("close", () => sockets.delete(socket));
      });
      await new Promise((resolve, reject) => {
        server.once("error", reject);
        server.listen(port, config.ip, () => { server.off("error", reject); resolve(); });
      });
    }
    return { close, fingerprint: certificate.fingerprint256 };
  } catch (error) {
    close();
    throw error;
  }
}

async function main() {
  const config = options(process.argv.slice(2));
  const front = await start(config, issueFor(config.ip));
  console.log("아이폰 인증서 http://" + config.ip + ":" + config.bootstrap + "/mission-ca.cer");
  console.log("CA SHA256: " + front.fingerprint);
  console.log("사진 미션 https://" + config.ip + ":" + config.tls + "/");
  process.once("SIGINT", front.close);
  process.once("SIGTERM", front.close);
}

if (require.main === module) main().catch(error => { console.error(error.message); process.exitCode = 1; });
module.exports = { options, start };
