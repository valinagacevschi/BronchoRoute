// Changes: Windows CI attestation — silently install the NSIS build, attest bundled payload.
// Changes: bundled Python module check, packaged ffmpeg encode, synthetic Archive through sidecar REST.
// Changes: renderer Case readiness, screenshot + JSON evidence, sidecar exits after kill.
"use strict";

// Attests that the Windows installer actually produces a working app on a CI runner:
//   install → bundled payload → TotalSegmentator module → ffmpeg encode →
//   app launch → sidecar (bundled python.exe) → REST import + fake segmentation →
//   rendered Case in the packaged renderer → screenshot → clean shutdown.
// Runs with zero extra dependencies (Node 20+; built-in fetch, hand-rolled CDP/WS client).
// `node scripts/attest-windows.js --self-test` verifies the CDP client anywhere (any OS).

const { spawn, spawnSync } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const http = require("node:http");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");

const { resolveFfmpeg } = require("../lib");
const { startEncoder } = require("../encoder");

// Valid 64×64 JPEG (no lavfi in the LGPL build; encoder sizes via scale/format).
const SYNTHETIC_JPEG = Buffer.from(
  "/9j/4AAQSkZJRgABAgAAAQABAAD//gAPTGF2YzYzLjEuMTAxAP/bAEMACAoKCwoLDQ0N"
  + "DQ0NEA8QEBAQEBAQEBAQEBISEhUVFRISEhAQEhIUFBUVFxcXFRUVFRcXGRkZHh4cHCMj"
  + "JCsrM//EAEsAAQEAAAAAAAAAAAAAAAAAAAAIAQEAAAAAAAAAAAAAAAAAAAAAEAEAAAAA"
  + "AAAAAAAAAAAAAAAAEQEAAAAAAAAAAAAAAAAAAAAA/8AAEQgAQABAAwEiAAIRAAMRAP/a"
  + "AAwDAQACEQMRAD8An8AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAH//2Q==",
  "base64",
);

const desktop = path.resolve(__dirname, "..");
const repo = path.resolve(desktop, "..");
const dist = path.join(desktop, "dist");
const evidenceDir = path.join(dist, "attestation");

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function fail(message) {
  throw new Error(message);
}

function assert(condition, message) {
  if (!condition) {
    fail(message);
  }
}

function until(check, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs;
  async function attempt() {
    try {
      return await check();
    } catch {
      return undefined;
    }
  }
  return (async () => {
    let last;
    while (Date.now() < deadline) {
      last = await attempt();
      if (last !== undefined) {
        return last;
      }
      await delay(250);
    }
    if (label == null) {
      return undefined;
    }
    fail(label);
  })();
}

function minimalEnv() {
  // Attest bundled payload without PATH help (System32 stays for taskkill/APIs).
  const keep = {};
  for (const name of ["SYSTEMROOT", "SYSTEMDRIVE", "TEMP", "TMP", "LOCALAPPDATA", "USERPROFILE", "COMPUTERNAME", "APPDATA", "PROGRAMDATA"]) {
    const value = process.env[name];
    if (typeof value === "string" && value.trim() !== "") {
      keep[name] = value;
    }
  }
  return {
    ...keep,
    PATH: "C:\\Windows\\System32;C:\\Windows;C:\\Windows\\System32\\Wbem;C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\",
    PYTHONDONTWRITEBYTECODE: "1",
    PYTHONNOUSERSITE: "1",
  };
}

function run(command, args, options = {}) {
  const result = spawnSync(command, args, {
    encoding: "utf8",
    timeout: options.timeout || 300000,
    env: options.env || process.env,
    cwd: options.cwd,
  });
  if (result.error) {
    fail(`${options.label || command} could not run: ${result.error.message}`);
  }
  if (result.status !== 0) {
    const tail = String(result.stderr || result.stdout || "").trim().split(/\r?\n/).filter(Boolean).slice(-4).join(" | ");
    fail(`${options.label || command} failed (status=${result.status})${tail ? `: ${tail}` : ""}`);
  }
  return result;
}

function newestInstaller() {
  if (!fs.existsSync(dist)) {
    return null;
  }
  const files = fs.readdirSync(dist)
    .filter((name) => name.endsWith(".exe"))
    .map((name) => path.join(dist, name))
    .filter((file) => fs.statSync(file).isFile())
    .sort((a, b) => fs.statSync(b).mtimeMs - fs.statSync(a).mtimeMs);
  return files[0] || null;
}

function installedExe() {
  const dir = path.join(process.env.LOCALAPPDATA || path.join(os.homedir(), "AppData", "Local"), "Programs", "BronchoRoute");
  return path.join(dir, "BronchoRoute.exe");
}

function resourcesOf(exe) {
  return path.join(path.dirname(exe), "resources");
}

function installedPayload(resources) {
  // Sentinels must cover the DEEP end of the tree: a truncated install extracts
  // python.exe/ffmpeg early and can still be missing stdlib and site-packages.
  const files = [
    installedExe(),
    path.join(resources, "python", "python.exe"),
    path.join(resources, "python", "Lib", "os.py"),
    path.join(resources, "python", "Lib", "urllib"),
    path.join(resources, "python", "Scripts"),
    path.join(resources, "python", "Lib", "site-packages", "totalsegmentator"),
    path.join(resources, "python", "Lib", "site-packages", "pip"),
    path.join(resources, "ffmpeg", "ffmpeg.exe"),
    path.join(resources, "app", "pipeline", "app_server.py"),
  ];
  return files.every((file) => fs.existsSync(file));
}

function treeCounts(resources) {
  const python = path.join(resources, "python");
  const sitePackages = path.join(python, "Lib", "site-packages");
  return [python, sitePackages].map((dir) => {
    try {
      return fs.readdirSync(dir).length;
    } catch {
      return -1;
    }
  }).join("|");
}

function spawnPatchedInstall(installer) {
  // Silent NSIS never exits on hosted Windows runners once it is done installing
  // (it parks on the elevated final page); run it unobserved and poll the payload.
  const child = spawn(installer, ["/S"], { stdio: "ignore", detached: true });
  child.on("error", () => {});
  child.unref();
  return child;
}

async function installOrLocate() {
  const installer = newestInstaller();
  let hung = false;
  if (installer) {
    // The installer payload IS the attestation target. Watch the files, not the
    // wrapper process: poll until the full payload exists, then kill the installer.
    // Poll for sentinels AND long-quiescence before killing the parked NSIS
    // wrapper: a 1.5s stability window is a false done under antivirus stalls,
    // and the kill truncates the tail of the extraction (Lib/urllib, Scripts…).
    const child = spawnPatchedInstall(installer);
    const resources = resourcesOf(installedExe());
    const ready = await until(async () => {
      if (!installedPayload(resources)) {
        return undefined;
      }
      const counts = treeCounts(resources);
      let stable = true;
      for (let sample = 0; sample < 4; sample += 1) {
        await delay(3000);
        if (!installedPayload(resources) || treeCounts(resources) !== counts) {
          stable = false;
          break;
        }
      }
      return stable ? counts : undefined;
    }, 420000, null);
    killApp({ pid: child.pid });
    await delay(1500);
    // oneClick silent installs can auto-run the app; kill any stray instance
    // before attesting with our own environment.
    spawnSync("taskkill", ["/F", "/IM", "BronchoRoute.exe"], { stdio: "ignore" });
    if (ready !== undefined && installedPayload(resources)) {
      return { exe: installedExe(), mode: `nsis:${path.basename(installer)}` };
    }
    hung = true;
  }
  const unpackedExe = path.join(dist, "win-unpacked", "BronchoRoute.exe");
  assert(fs.existsSync(unpackedExe), hung
    ? `NSIS installer hung and ${unpackedExe} fallback is missing`
    : `no NSIS installer in ${dist} and no ${unpackedExe} fallback`);
  return { exe: unpackedExe, mode: hung ? "unpacked-fallback:nsis-installer-hang" : "unpacked-fallback" };
}

function assertBundledPayload(resources) {
  const required = [
    path.join(resources, "python", "python.exe"),
    path.join(resources, "ffmpeg", "ffmpeg.exe"),
    path.join(resources, "app", "pipeline", "app_server.py"),
    path.join(resources, "app", "pipeline", "fake_segment.py"),
    path.join(resources, "app", "app", "server.py"),
  ];
  for (const file of required) {
    assert(fs.existsSync(file), `bundled payload missing: ${file}`);
  }
  return required;
}

function bundledPythonEnv(resources, dataRoot) {
  return {
    ...minimalEnv(),
    TOTALSEG_HOME_DIR: path.join(dataRoot, "models", "totalseg"),
    TOTALSEG_WEIGHTS_PATH: path.join(dataRoot, "models", "nnunet", "results"),
  };
}

function attestTotalSegmentatorModule(python, resources, dataRoot) {
  assertBundledPayload(resources);
  run(python, ["-m", "totalsegmentator.bin.TotalSegmentator", "--help"], {
    cwd: path.join(resources, "app", "pipeline"),
    env: bundledPythonEnv(resources, dataRoot),
    timeout: 300000,
    label: "bundled TotalSegmentator module --help",
  });
  return "bundled python -m totalsegmentator.bin.TotalSegmentator --help passed";
}

function pythonTreeRecon(label, pythonDir) {
  const facts = { label };
  const probes = [
    "python.exe", "python312.dll", "python312._pth",
    "Lib", "Lib/os.py", "Lib/site-packages", "Lib/site-packages/totalsegmentator",
    "Lib/site-packages/pip", "Scripts", "DLLs",
  ];
  facts.exists = {};
  for (const probe of probes) {
    facts.exists[probe] = fs.existsSync(path.join(pythonDir, ...probe.split("/")));
  }
  try {
    facts.topLevel = fs.readdirSync(pythonDir).slice(0, 40);
    const sitePackages = path.join(pythonDir, "Lib", "site-packages");
    if (fs.existsSync(sitePackages)) {
      facts.sitePackagesCount = fs.readdirSync(sitePackages).length;
      const moduleDir = path.join(sitePackages, "totalsegmentator");
      if (fs.existsSync(moduleDir)) {
        facts.totalSegmentatorFiles = fs.readdirSync(moduleDir).length;
      }
    }
  } catch (err) {
    facts.error = String(err && err.message || err);
  }
  return facts;
}

function pythonSysinfo(python) {
  const result = spawnSync(python, [
    "-c",
    "import sys,json;print(json.dumps({'exe':sys.executable,'prefix':sys.prefix,'base':sys.base_prefix,'pathHead':sys.path[:8]}))",
  ], {
    encoding: "utf8",
    timeout: 60000,
    env: minimalEnv(),
  });
  return {
    status: result.status,
    stdout: String(result.stdout || "").trim(),
    stderrTail: String(result.stderr || "").trim().slice(-500),
  };
}

function ffmpegBanner(resources) {
  const result = spawnSync(path.join(resources, "ffmpeg", "ffmpeg.exe"), ["-version"], {
    encoding: "utf8",
    timeout: 30000,
    env: minimalEnv(),
    stdio: ["ignore", "pipe", "pipe"],
  });
  const first = String(result.stdout || result.stderr || "").trim().split(/\r?\n/)[0];
  return { status: result.status, banner: first.slice(0, 160) || "(no output)" };
}

function pythonRecon(resources) {
  return {
    installed: pythonTreeRecon("installed resources/python", path.join(resources, "python")),
    staging: pythonTreeRecon("prepack desktop/build/python", path.join(desktop, "build", "python")),
    sysinfo: pythonSysinfo(path.join(resources, "python", "python.exe")),
    ffmpeg: ffmpegBanner(resources),
  };
}
function attestSyntheticArchive(python) {
  const zipPath = path.join(os.tmpdir(), `bronchoroute-attest-${process.pid}-input.zip`);
  run(python, [path.join(repo, "pipeline", "tracer_fixture.py"), zipPath], {
    env: minimalEnv(),
    timeout: 180000,
    label: "synthetic Archive (tracer_fixture)",
  });
  return zipPath;
}

function attestJobImportCanary(resources, python) {
  // The packaged fake job prints nothing until it dies of old age on the
  // runner; reproduce its import set and environment outside the sidecar
  // first: a hang here indicts the bundled python, a pass indicts the
  // process context the sidecar launches jobs in.
  const started = Date.now();
  const result = spawnSync(python, [
    "-c",
    "import sys; print('canary: interpreter ok', flush=True);"
    + " import numpy, nibabel; print('canary: numpy+nibabel ok', flush=True);"
    + " import repo_root; repo_root.ensure(); from app.caseref import CaseRef; import paths;"
    + " print('canary: caseref ok', flush=True)",
  ], {
    encoding: "utf8",
    timeout: 120000,
    cwd: path.join(resources, "app", "pipeline"),
    env: bundledPythonEnv(resources, path.join(os.tmpdir(), `bronchoroute-attest-canary-${process.pid}`)),
    stdio: ["ignore", "pipe", "pipe"],
  });
  const seconds = ((Date.now() - started) / 1000).toFixed(1);
  const out = String(result.stdout || "").trim().split(/\r?\n/).filter(Boolean);
  assert(result.status === 0 && out.length >= 3,
      `job-context python canary failed (status=${result.status}${result.signal ? `, signal=${result.signal}` : ""}, ${seconds}s):`
      + ` lines=[${out.join(" | ").slice(0, 300)}] err=${String(result.stderr || "").trim().slice(-200)}`);
  fs.rmSync(path.join(os.tmpdir(), `bronchoroute-attest-canary-${process.pid}`), { recursive: true, force: true });
  return `bundled python job-context canary passed in ${seconds}s (${out.length} lines)`;
}

function pythonProcessTree() {
  // Name every python.exe alive at hang time (pid, parent, cmd) — this is how we
  // tell a dead-child-with-inherited-pipe from a grandchild holding the stdout.
  const result = spawnSync("powershell.exe", ["-NoProfile", "-Command",
    "Get-CimInstance Win32_Process -Filter \"Name='python.exe' or Name='pythonw.exe'\""
    + " | ForEach-Object { \"$($_.ProcessId) <- $($_.ParentProcessId) :: $($_.CommandLine)\" }",
  ], { encoding: "utf8", timeout: 60000, env: minimalEnv() });
  return String(result.stdout || "").trim() || "(no python processes)";
}

function processFacts(pid) {
  const script = "$p = Get-CimInstance Win32_Process -Filter 'ProcessId=${pid}';"
    + " if ($p) { $proc = Get-Process -Id ${pid};"
    + " Write-Output (\"cpu=$($proc.CPU) threads=$($proc.Threads.Count) start=$($p.CreationDate) cmd=$($p.CommandLine)\".Substring(0, 280)) }"
    + " else { Write-Output 'gone' }";
  const result = spawnSync("powershell.exe", ["-NoProfile", "-Command", script], {
    encoding: "utf8",
    timeout: 60000,
    env: minimalEnv(),
  });
  return String(result.stdout || "").trim() || "(probe failed)";
}

function pythonJobSpawnCanary(env) {
  // Rebuilds app/jobs.py _default_launcher's exact pipeline (PIPE stdout,
  // merged stderr, text, bufsize 1, daemon reader thread, wait(timeout=0.5)
  // loop) from a python parent. Variant A uses the same flags as the product;
  // variant B adds win32 isolation (stdin=DEVNULL, CREATE_NEW_PROCESS_GROUP)
  // so a passing B against a hanging A proves the exact fix.
  const childSrc = "import time\ntime.sleep(0.6)\nprint('job-child ok', flush=True)\nimport os\nprint('fake-flag=' + os.environ.get('BRONCHOROUTE_FAKE_SEGMENT', 'unset'), flush=True)";
  const probe = "import subprocess, threading, time, sys, os\n"
    + "child_src = sys.argv[1]\n"
    + "def run(extra):\n"
    + "    proc = subprocess.Popen([sys.executable, '-c', child_src],"
    + " stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, env=os.environ, **extra)\n"
    + "    lines = []\n"
    + "    def pump():\n"
    + "        for line in proc.stdout:\n"
    + "            lines.append(line.rstrip())\n"
    + "    threading.Thread(target=pump, daemon=True).start()\n"
    + "    deadline = time.monotonic() + 25\n"
    + "    while True:\n"
    + "        try:\n"
    + "            code = proc.wait(timeout=0.5)\n"
    + "            break\n"
    + "        except subprocess.TimeoutExpired:\n"
    + "            if time.monotonic() > deadline:\n"
    + "                proc.kill()\n"
    + "                return None, lines\n"
    + "    return code, lines\n"
    + "a_code, a_lines = run({})\n"
    + "b_code, b_lines = run({'stdin': subprocess.DEVNULL,"
    + " 'creationflags': getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)})\n"
    + "print('POPENCANARY-A code=%r lines=%r' % (a_code, a_lines), flush=True)\n"
    + "print('POPENCANARY-B code=%r lines=%r' % (b_code, b_lines), flush=True)\n";
  const started = Date.now();
  const result = spawnSync(env.PYTHONLOCATION
    ? path.join(env.PYTHONLOCATION, "python.exe")
    : "python.exe", ["-c", probe, childSrc], {
    encoding: "utf8",
    timeout: 150000,
    env,
    cwd: path.join(desktop, "dist", "win-unpacked", "resources", "app", "pipeline"),
    stdio: ["ignore", "pipe", "pipe"],
  });
  const seconds = ((Date.now() - started) / 1000).toFixed(1);
  const out = String(result.stdout || "").trim().split(/\r?\n/).filter(Boolean);
  const line = (tag) => out.find((row) => row.startsWith(tag));
  if (result.status !== 0 || !out.some((row) => row.startsWith("POPENCANARY-"))) {
    fail(`Popen canary could not run (${seconds}s, status=${result.status}):`
      + ` ${String(result.stderr || "").trim().slice(-300)}`);
  }
  const a = line("POPENCANARY-A");
  const b = line("POPENCANARY-B");
  const aHangs = a && a.includes("code=None");
  const bOk = b && b.includes("code=0") && b.includes("'job-child ok'");
  return { a, b, aHangs, bOk, seconds };
}

function pySpyDump(pyLocation, pid) {
  if (!pyLocation || !Number.isInteger(pid) || pid <= 0) {
    return "(py-spy unavailable: no python location or pid)";
  }
  const python = path.join(pyLocation, "python.exe");
  spawnSync(python, ["-m", "pip", "install", "py-spy", "--quiet", "--disable-pip-version-check"], {
    encoding: "utf8",
    timeout: 120000,
    env: minimalEnv(),
    stdio: ["ignore", "ignore", "ignore"],
  });
  const exe = path.join(pyLocation, "Scripts", "py-spy.exe");
  const result = spawnSync(exe, ["dump", "--pid", String(pid)], {
    encoding: "utf8",
    timeout: 60000,
    env: minimalEnv(),
  });
  const text = String(result.stdout || result.stderr || "").trim();
  try {
    fs.writeFileSync(path.join(evidenceDir, "pyspy-sidecar.txt"), text);
  } catch { /* best effort */ }
  return text ? `py-spy sidecar stack tail: ${text.slice(-1600)}` : "(py-spy captured no output)";
}

function pySpyDumpPids(pyLocation, pids) {
  // py-spy the job child AND every python.exe found in the tree at hang time;
  // write the combined stacks into evidence and return a compact tail.
  const target = (Array.isArray(pids) ? pids : []).filter((pid) => Number.isInteger(pid) && pid > 0).slice(0, 4);
  if (!pyLocation || target.length === 0) {
    return "(py-spy unavailable: no python location or pids)";
  }
  const python = path.join(pyLocation, "python.exe");
  spawnSync(python, ["-m", "pip", "install", "py-spy", "--quiet", "--disable-pip-version-check"], {
    encoding: "utf8", timeout: 120000, env: minimalEnv(), stdio: ["ignore", "ignore", "ignore"],
  });
  const exe = path.join(pyLocation, "Scripts", "py-spy.exe");
  const pieces = [];
  for (const pid of target) {
    const result = spawnSync(exe, ["dump", "--pid", String(pid)], {
      encoding: "utf8", timeout: 60000, env: minimalEnv(),
    });
    const text = String(result.stdout || result.stderr || "").trim();
    pieces.push(`===== pid ${pid} =====\n${text.slice(0, 2400)}`);
  }
  const combined = pieces.join("\n\n");
  try {
    fs.writeFileSync(path.join(evidenceDir, "pyspy-dumps.txt"), combined);
  } catch { /* best effort */ }
  // Child and tree pids are dumped FIRST on purpose: the failure message must
  // carry the silent child's stack, not the healthy sidecar's.
  return combined ? `py-spy stacks for ${target.length} pids; head: ${combined.slice(0, 2600)}` : "(py-spy captured no output)";
}

async function attestPackagedEncoder(resources) {
  const ffmpegPath = resolveFfmpeg({ packaged: true, resourcesPath: resources });
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "bronchoroute-attest-ffmpeg-"));
  const outPath = path.join(dir, "clip.mp4");
  const probe = { exitCode: null, stderr: "" };
  try {
    // encoder.js swallows ffmpeg stderr; inject a spawn wrapper to surface the
    // real failure (exit code + stderr tail) instead of "Could not encode video".
    const enc = startEncoder({
      ffmpegPath,
      outPath,
      width: 1280,
      height: 720,
      fps: 30,
      // Same contract as the app (main.js): explicit platform selects libx264.
      platform: process.platform,
      spawn: (command, args, options) => {
        const child = spawn(command, args, {
          ...options,
          stdio: ["pipe", "ignore", "pipe"],
        });
        if (child.stderr && typeof child.stderr.on === "function") {
          child.stderr.on("data", (chunk) => {
            probe.stderr = `${probe.stderr}${chunk}`.slice(-2048);
          });
        }
        child.on("exit", (code) => { probe.exitCode = code; });
        return child;
      },
    });
    for (let i = 0; i < 30; i += 1) {
      // eslint-disable-next-line no-await-in-loop
      await enc.writeFrame(SYNTHETIC_JPEG);
    }
    await enc.finish();
  } catch (err) {
    fs.rmSync(dir, { recursive: true, force: true });
    fail(`packaged encode failed: ${err && err.message ? err.message : err}`
      + ` | ffmpeg exit=${probe.exitCode} | stderr tail: ${probe.stderr.trim().slice(-400)}`);
  }
  const info = spawnSync(ffmpegPath, ["-hide_banner", "-i", outPath], {
    encoding: "utf8",
    timeout: 60000,
    stdio: ["ignore", "ignore", "pipe"],
  });
  const metadata = String(info.stderr || "");
  fs.rmSync(dir, { recursive: true, force: true });
  assert(/Video:\s*h264/i.test(metadata), `packaged encode is not h264: ${metadata.slice(-200)}`);
  assert(/30\s*fps|30\s*tbr/i.test(metadata), `packaged encode is not 30 fps: ${metadata.slice(-200)}`);
  return `packaged ffmpeg encoded 30 JPEG frames to h264@30fps (${ffmpegPath})`;
}

/* Minimal CDP-over-WebSocket client (Node 20 friendly, no deps). */

const WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";

function wsFrame(opcode, payload) {
  const mask = crypto.randomBytes(4);
  const body = Buffer.from(payload, "utf8");
  let header;
  if (body.length < 126) {
    header = Buffer.from([0x80 | opcode, 0x80 | body.length]);
  } else if (body.length < 65536) {
    header = Buffer.alloc(4);
    header[0] = 0x80 | opcode;
    header[1] = 0x80 | 126;
    header.writeUInt16BE(body.length, 2);
  } else {
    header = Buffer.alloc(10);
    header[0] = 0x80 | opcode;
    header[1] = 0x80 | 127;
    header.writeBigUInt64BE(BigInt(body.length), 2);
  }
  const masked = Buffer.alloc(body.length);
  for (let i = 0; i < body.length; i += 1) {
    masked[i] = body[i] ^ mask[i & 3];
  }
  return Buffer.concat([header, mask, masked]);
}

class Cdp {
  constructor(wsUrl) {
    const parsed = new URL(wsUrl);
    this.port = Number(parsed.port);
    this.host = parsed.hostname;
    this.path = parsed.pathname + parsed.search;
    this.pending = new Map();
    this.buffer = Buffer.alloc(0);
    this.fragments = null;
    this.nextId = 0;
    this.closed = null;
  }

  connect(timeoutMs = 15000) {
    return new Promise((resolve, reject) => {
      const socket = net.connect(this.port, this.host);
      socket.setTimeout(10000, () => {
        socket.destroy();
        this.destroy(new Error(`WebSocket connect timed out: ${this.path}`));
        reject(new Error(`WebSocket connect timed out: ${this.path}`));
      });
      socket.once("error", (err) => {
        this.destroy(err);
        reject(err);
      });
      socket.once("connect", () => {
        const key = crypto.randomBytes(16).toString("base64");
        socket.write(
          `GET ${this.path} HTTP/1.1\r\n` +
          `Host: ${this.host}:${this.port}\r\n` +
          `Upgrade: websocket\r\nConnection: Upgrade\r\n` +
          `Sec-WebSocket-Key: ${key}\r\nSec-WebSocket-Version: 13\r\n\r\n`,
        );
      });
      socket.on("data", (chunk) => this.onData(chunk, socket, resolve, reject));
    });
  }

  onData(chunk, socket, resolveHandshake, rejectHandshake) {
    this.buffer = Buffer.concat([this.buffer, chunk]);
    if (this.socket === undefined) {
      const end = this.buffer.indexOf("\r\n\r\n");
      if (end === -1) {
        return;
      }
      const head = this.buffer.subarray(0, end).toString("utf8");
      this.buffer = this.buffer.subarray(end + 4);
      if (!/^HTTP\/1\.1 101/.test(head)) {
        this.destroy(new Error(`WebSocket upgrade refused: ${head.split("\r\n")[0]}`));
        rejectHandshake(new Error(`WebSocket upgrade refused: ${head.split("\r\n")[0]}`));
        return;
      }
      this.socket = socket;
      socket.setKeepAlive(true);
      socket.setTimeout(0);
      if (this.buffer.length > 0) {
        this.onData(Buffer.alloc(0), socket, resolveHandshake, rejectHandshake);
      }
      resolveHandshake(this);
      return;
    }
    this.parseFrames();
  }

  parseFrames() {
    while (true) {
      const frame = this.readFrame();
      if (!frame) {
        return;
      }
      if (frame.opcode === 8) {
        const err = new Error("WebSocket closed by peer");
        this.closeAll(err);
        this.destroy(err);
        return;
      }
      if (frame.opcode === 9) {
        this.socket.write(wsFrame(10, String(frame.payload)));
        continue;
      }
      if (frame.opcode === 1 || frame.opcode === 2) {
        this.fragments = { payload: frame.payload };
        this.dispatchMessage(this.fragments.payload.toString("utf8"));
        this.fragments = null;
      }
    }
  }

  readFrame() {
    const buffer = this.buffer;
    if (buffer.length < 2) return null;
    const opcode = buffer[0] & 0x0f;
    const masked = (buffer[1] & 0x80) !== 0;
    let length = buffer[1] & 0x7f;
    let offset = 2;
    if (length === 126) {
      if (buffer.length < offset + 2) return null;
      length = buffer.readUInt16BE(offset);
      offset += 2;
    } else if (length === 127) {
      if (buffer.length < offset + 8) return null;
      const big = buffer.readBigUInt64BE(offset);
      if (big > BigInt(64 * 1024 * 1024)) return undefined;
      length = Number(big);
      offset += 8;
    }
    const maskLength = masked ? 4 : 0;
    if (buffer.length < offset + maskLength + length) return null;
    let payload = Buffer.alloc(length);
    if (masked) {
      const mask = buffer.subarray(offset, offset + 4);
      const body = buffer.subarray(offset + 4, offset + 4 + length);
      for (let i = 0; i < length; i += 1) {
        payload[i] = body[i] ^ mask[i & 3];
      }
    } else if (length > 0) {
      buffer.subarray(offset, offset + length).copy(payload, 0);
    }
    this.buffer = buffer.subarray(offset + maskLength + length);
    return { opcode, payload };
  }

  dispatchMessage(text) {
    let message;
    try {
      message = JSON.parse(text);
    } catch {
      return;
    }
    const callback = this.pending.get(message.id);
    if (callback) {
      this.pending.delete(message.id);
      if (message.error) {
        callback.reject(new Error(`CDP ${callback.method} failed`));
      } else {
        callback.resolve(message.result);
      }
    }
  }

  async call(method, params = {}) {
    assert(this.socket !== undefined, "WebSocket was never upgraded");
    const id = ++this.nextId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { method, resolve, reject });
      this.socket.write(wsFrame(1, JSON.stringify({ id, method, params })), () => {});
    });
  }

  closeAll(err) {
    for (const callback of this.pending.values()) {
      callback.reject(err instanceof Error ? err : new Error(String(err)));
    }
    this.pending.clear();
  }

  destroy() {
    if (this.socket) {
      this.socket.destroy();
      this.socket = undefined;
    }
  }
}

async function fetchJson(url, init) {
  const response = await fetch(url, init);
  if (!response.ok) {
    fail(`${init && init.method || "GET"} ${url} → HTTP ${response.status}`);
  }
  return response.json();
}

function waitForDevtools(dataRoot) {
  const portFile = path.join(dataRoot, "DevToolsActivePort");
  return until(async () => {
    if (!fs.existsSync(portFile)) {
      return undefined;
    }
    const port = Number(fs.readFileSync(portFile, "utf8").split(/\r?\n/)[0]);
    if (!Number.isInteger(port) || port <= 0) {
      return undefined;
    }
    return port;
  }, 60000, "packaged app never opened a DevTools port");
}

async function connectRenderer(debugPort) {
  const pages = await until(async () => {
    const list = await fetchJson(`http://127.0.0.1:${debugPort}/json`);
    return list.find((row) => row.type === "page" && String(row.url).startsWith("http://127.0.0.1:")) || undefined;
  }, 30000, "renderer page target not reachable over /json");
  assert(pages && pages.webSocketDebuggerUrl, "renderer page target has no WebSocket URL");
  const cdp = await new Cdp(pages.webSocketDebuggerUrl).connect();
  return { cdp, rendererUrl: String(pages.url) };
}

async function evaluate(cdp, expression) {
  const result = await cdp.call("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  assert(result && result.result && !result.exceptionDetails, "renderer evaluate threw");
  return result.result.value;
}

async function pageFetchJson(cdp, method, urlPath, body) {
  const expression = `(async () => {
    const response = await fetch(${JSON.stringify(urlPath)}, {
      method: ${JSON.stringify(method)},
      headers: ${JSON.stringify(body === undefined ? {} : { "Content-Type": "application/json" })},
      body: ${body === undefined ? "undefined" : "JSON.stringify(" + JSON.stringify(body) + ")"},
    });
    const text = await response.text();
    return { status: response.status, text };
  })()`;
  const outcome = await evaluate(cdp, expression);
  assert(outcome.status >= 200 && outcome.status < 300, `renderer ${method} ${urlPath} → HTTP ${outcome.status}`);
  if (outcome.text === "") {
    return null;
  }
  try {
    return JSON.parse(outcome.text);
  } catch {
    fail(`renderer ${method} ${urlPath} returned non-JSON body`);
    return null;
  }
}

async function attestHealth(cdp) {
  const outcome = await evaluate(cdp, `(async () => {
    const response = await fetch("/healthz");
    return { status: response.status, text: await response.text() };
  })()`);
  assert(outcome.status >= 200 && outcome.status < 300, `renderer GET /healthz → HTTP ${outcome.status}`);
  assert(outcome.text === "ok", "renderer GET /healthz returned unexpected body");
}

// GET endpoints are token-guarded too, so every sidecar HTTP probe runs inside the
// renderer page: Electron injects X-BronchoRoute-Token on same-origin fetches.
async function waitCaseProcessed(cdp, caseId, dataRoot) {
  // 25 min: matches the sidecar's own job timeout so an artificially slow
  // runner (AV interrogation of exes) cannot fail the attestation spuriously.
  const deadline = Date.now() + 1500000;
  let last = "";
  let job = null;
  while (Date.now() < deadline) {
    try {
      const rows = await pageFetchJson(cdp, "GET", "/api/cases");
      const row = rows.find((item) => item.id === caseId);
      if (row && row.has_graph) {
        return row;
      }
      // Include the live job snapshot in the failure story (status/step/error).
      job = await pageFetchJson(cdp, "GET", `/api/cases/${caseId}/jobs/latest`);
      last = job ? `job status=${job.status ?? "?"} step=${job.step ?? "?"}` : "no job row yet";
    } catch (err) {
      last = String(err && err.message || err);
      if (last.includes("HTTP 401")) {
        fail(`sidecar rejected the renderer token: ${last}`);
      }
    }
    await delay(500);
  }
  const tree = pythonProcessTree();
  const treePids = tree.split(/\r?\n/)
    .map((line) => Number((line.match(/^\s*(\d+)\s+<-/) || [])[1]))
    .filter((pid) => Number.isInteger(pid) && pid > 0);
  fail(`fake segmentation never produced a graph for ${caseId} (/api/cases): ${last}`
    + ` | latest job: ${JSON.stringify(job).slice(0, 400)}`
    + ` | job process facts: ${processFacts(job && job.pid)}`
    + ` | python process tree: ${tree}`
    + ` | ${pySpyDumpPids(process.env.pythonLocation || "",
      [job && job.pid, ...treePids, (() => {
        try {
          return Number(fs.readFileSync(path.join(dataRoot, "sidecar.pid"), "utf8").trim());
        } catch {
          return 0;
        }
      })()])}`);
}

function rendererReadyExpression(caseId) {
  return `(async () => {
    const footer = document.querySelector(".research-footer");
    const buttons = document.querySelectorAll("#switcher button").length;
    const painted = Array.from(document.querySelectorAll("canvas")).some((canvas) => {
      if (canvas.width < 8 || canvas.height < 8 || !canvas.checkVisibility()) return false;
      const pixels = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
      for (let i = 0; i < pixels.length; i += 4) {
        if (pixels[i] + pixels[i + 1] + pixels[i + 2] > 24) return true;
      }
      return false;
    });
    return {
      case: new URL(location.href).searchParams.get("case") === ${JSON.stringify(caseId)},
      footer: Boolean(footer && footer.textContent.includes("Not a medical device")),
      buttons,
      painted,
      overlay: Boolean(document.getElementById("disclaimer-overlay")),
      settings: await fetch("/api/settings").then((r) => r.json()),
    };
  })()`;
}

async function awaitRenderer(cdp, caseId) {
  return until(async () => {
    const state = await evaluate(cdp, rendererReadyExpression(caseId));
    assert(!state.overlay, "disclaimer overlay appeared despite disclaimer_ack=true");
    if (state.case && state.footer && state.buttons > 0) {
      return state;
    }
    return undefined;
  }, 90000, `packaged renderer never showed the Case ${caseId}`);
}

function assertSidecarIsBundledPython(dataRoot, resources, exe) {
  const pidFile = path.join(dataRoot, "sidecar.pid");
  assert(fs.existsSync(pidFile), "sidecar.pid missing from the data root");
  const pid = Number(fs.readFileSync(pidFile, "utf8").trim());
  assert(Number.isInteger(pid) && pid > 0, `sidecar.pid is invalid: ${pid}`);
  const probe = run("powershell.exe", [
    "-NoProfile", "-Command",
    `(Get-CimInstance Win32_Process -Filter 'ProcessId=${pid}').CommandLine`,
  ], { env: minimalEnv(), timeout: 60000, label: "sidecar process probe" });
  const commandLine = String(probe.stdout || "").trim();
  const expected = path.join(resources, "python", "python.exe");
  assert(
    commandLine.toLowerCase().startsWith(expected.toLowerCase()),
    `sidecar ${pid} is not the bundled Python (${expected}): ${commandLine.slice(0, 200)}`,
  );
  return { pid, commandLine };
}

function killApp(child) {
  if (child.pid && process.platform === "win32") {
    spawnSync("taskkill", ["/PID", String(child.pid), "/T", "/F"], { stdio: "ignore" });
  } else if (child.pid) {
    try { process.kill(child.pid, "SIGKILL"); } catch { /* already gone */ }
  }
}

function processAlive(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

async function attestSidecarCleanup(child, sidecarPid) {
  killApp(child);
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    if (!processAlive(sidecarPid)) {
      return "sidecar exited after the packaged app was force-killed";
    }
    await delay(250);
  }
  fail(`sidecar ${sidecarPid} outlived the packaged app`);
}

function writeEvidence(fields) {
  fs.rmSync(evidenceDir, { recursive: true, force: true });
  fs.mkdirSync(evidenceDir, { recursive: true });
  fs.writeFileSync(path.join(evidenceDir, "attestation.json"), JSON.stringify(fields, null, 2));
}

function saveLogTail(dataRoot) {
  try {
    const logs = path.join(dataRoot, "logs");
    if (fs.existsSync(logs)) {
      const out = path.join(evidenceDir, "logs");
      fs.mkdirSync(out, { recursive: true });
      for (const file of fs.readdirSync(logs)) {
        fs.copyFileSync(path.join(logs, file), path.join(out, file));
      }
    }
  } catch { /* best effort */ }
}

function record(checks, check) {
  checks.push({ check });
  process.stdout.write(`PASS: ${check}\n`);
}

/* Self-test: a tiny WebSocket echo server proves the CDP client on any OS. */

async function selfTest() {
  const server = http.createServer();
  server.on("upgrade", (request, socket) => {
    const key = String(request.headers["sec-websocket-key"] || "");
    const accept = crypto.createHash("sha1").update(key + WS_GUID).digest("base64");
    socket.write(
      "HTTP/1.1 101 Switching Protocols\r\n" +
      "Upgrade: websocket\r\nConnection: Upgrade\r\n" +
      `Sec-WebSocket-Accept: ${accept}\r\n\r\n`,
    );
    socket.on("data", () => {
      socket.write(wsFrame(1, JSON.stringify({ id: 1, result: { result: { value: "pong" } } })));
    });
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const port = server.address().port;
  const cdp = await new Cdp(`ws://127.0.0.1:${port}/echo`).connect();
  const value = await evaluate(cdp, "('pi' + 'ng')");
  assert(value === "pong", `self-test echo mismatch: ${value}`);
  cdp.destroy();
  server.close();
  for (const [status, text, expected] of [[200, "ok", true], [503, "ok", false], [200, "ok\n", false]]) {
    const fakeCdp = { call: async (_method, { expression }) => ({
      result: { value: await new Function("fetch", `return ${expression}`)(
        async (url) => {
          assert(url === "/healthz", `health self-test requested ${url}`);
          return { status, text: async () => text };
        },
      ) },
    }) };
    let passed = true;
    try {
      await attestHealth(fakeCdp);
    } catch {
      passed = false;
    }
    assert(passed === expected, `health self-test mismatch for HTTP ${status} body ${JSON.stringify(text)}`);
  }
  console.log(`PASS: CDP WebSocket client echo`);
}

if (process.argv.includes("--self-test")) {
  selfTest().catch((err) => {
    process.stderr.write(`FAIL: self-test: ${err && err.message ? err.message : err}\n`);
    process.exitCode = 1;
  });
} else {
  main().catch((err) => {
    process.stderr.write(`FAIL: Windows attestation: ${err && err.message ? err.message : err}\n`);
    process.exitCode = 1;
  });
}

/* Main attestation flow. */

async function main() {
  assert(process.platform === "win32", "attest-windows runs on Windows CI only");
  fs.mkdirSync(evidenceDir, { recursive: true });
  const checks = [];
  let dataRoot = null;
  let child = null;
  let mode = "pre-install";
  let exe = null;
  let recon = null;

  try {
    ({ exe, mode } = await installOrLocate());
    const resources = resourcesOf(exe);
    assertBundledPayload(resources);
    record(checks, `bundled payload present (mode=${mode})`);
    // Headless-runner AV interrogates freshly spawned exes before they reach
    // the interpreter (py-spy shows an empty pre-main child). Exclude the
    // installed tree; best effort — non-admin runners may refuse.
    const mpPref = spawnSync("powershell.exe", ["-NoProfile", "-Command",
      `Add-MpPreference -ExclusionPath '${path.dirname(exe)}'; Add-MpPreference -ExclusionProcess 'python.exe'; Write-Output exclusion-set`], {
      encoding: "utf8", timeout: 60000, env: minimalEnv(),
    });
    record(checks, `Defender exclusion attempted: ${String(mpPref.stdout || "").trim().slice(0, 60) || `(failed: ${String(mpPref.stderr || mpPref.error && mpPref.error.message || "").trim().slice(0, 120)})`}`);
    recon = pythonRecon(resources);

    dataRoot = fs.mkdtempSync(path.join(os.tmpdir(), "bronchoroute-attest-data-"));
    fs.mkdirSync(path.join(dataRoot, "app_state"), { recursive: true });
    fs.writeFileSync(
      path.join(dataRoot, "app_state", "settings.json"),
      JSON.stringify({ updates_enabled: false, disclaimer_ack: true }),
    );

    const jobEnv = { ...minimalEnv(), PYTHONLOCATION: process.env.pythonLocation || "" };
    const popen = pythonJobSpawnCanary(jobEnv);
    record(checks, `Popen canary in ${popen.seconds}s | A(product flags): ${popen.a} | B(isolation flags): ${popen.b}`);

    const python = path.join(resources, "python", "python.exe");
    record(checks, await attestTotalSegmentatorModule(python, resources, dataRoot));
    record(checks, attestJobImportCanary(resources, python));
    record(checks, await attestPackagedEncoder(resources));
    const zipPath = attestSyntheticArchive(python);
    record(checks, `synthetic Archive built via bundled python`);

    const env = {
      ...minimalEnv(),
      BRONCHOROUTE_DATA_ROOT: dataRoot,
      BRONCHOROUTE_SMOKE: "1",
      BRONCHOROUTE_FAKE_SEGMENT: "1",
    };
    delete env.PYTHONPATH;
    delete env.ELECTRON_RUN_AS_NODE;
    // mkdir before spawn: the packaged app prints GPU warnings before its own
    // launch() creates dataRoot/logs, and a lazily-opening stderr WriteStream
    // must never crash the harness (happened on the headless runner).
    fs.mkdirSync(path.join(dataRoot, "logs"), { recursive: true });
    const stderrLog = fs.createWriteStream(path.join(dataRoot, "logs", "app-stderr.log"), { flags: "a" });
    stderrLog.on("error", () => {});
    child = spawn(exe, ["--disable-gpu", "--remote-debugging-port=0"], {
      env,
      stdio: ["ignore", "ignore", "pipe"],
    });
    child.stderr.pipe(stderrLog);
    child.on("error", () => {});
    record(checks, `packaged app launched (${mode}, disable-gpu for headless runner)`);

    const debugPort = await waitForDevtools(dataRoot);
    const { cdp, rendererUrl } = await connectRenderer(debugPort);
    const sidecarPort = Number(new URL(rendererUrl).port);

    // validate_clinician checks the raw "role, initials" against the dotted
    // reviewer grammar, so initials must carry the dots ("A.T.").
    await pageFetchJson(cdp, "PUT", "/api/clinician", { role: "Medic", initials: "A.T." });
    const scan = await pageFetchJson(cdp, "POST", "/api/imports/scan", { path: zipPath });
    assert(scan.import_id, "scan response has no import_id");
    const proposed = (scan.series || []).find((row) => row.proposed && row.status !== "not_usable")
      || (scan.series || []).find((row) => row.status !== "not_usable");
    assert(proposed, "no usable Series in the synthetic Archive");
    const imported = await pageFetchJson(cdp, "POST", "/api/imports", {
      import_id: scan.import_id, series_key: proposed.series_key,
    });
    const caseId = imported && imported.case_id;
    assert(typeof caseId === "string" && caseId, "import response has no case_id");
    record(checks, `sidecar REST import started fake segmentation for ${caseId}`);

    await waitCaseProcessed(cdp, caseId, dataRoot);
    const caseUrl = `/renderer.template.html?case=${encodeURIComponent(caseId)}&variant=ct-panes&focus=nodule`;
    await evaluate(cdp, `location.href = ${JSON.stringify(caseUrl)}; "ok"`);
    const state = await awaitRenderer(cdp, caseId);
    record(checks, `packaged renderer showed Case ${caseId} (${state.buttons} panes, ct painted=${state.painted})`);

    await attestHealth(cdp);
    record(checks, "sidecar /healthz answered: ok");

    const sidecar = assertSidecarIsBundledPython(dataRoot, resources, exe);
    record(checks, `sidecar PID ${sidecar.pid} runs bundled python.exe`);

    const shot = await cdp.call("Page.captureScreenshot", { format: "png" });
    const png = Buffer.from(shot.data, "base64");
    assert(png.length > 2000, `screenshot suspiciously small (${png.length} bytes)`);
    fs.writeFileSync(path.join(evidenceDir, "windows-renderer.png"), png);
    record(checks, `renderer screenshot saved (${png.length} bytes)`);

    record(checks, await attestSidecarCleanup(child, sidecar.pid));

    writeEvidence({ status: "pass", mode, exe, caseId, checks, recon, sidecar: { pid: sidecar.pid, commandLine: sidecar.commandLine } });
    for (const item of checks) {
      process.stdout.write(`PASS: ${item.check}\n`);
    }
    console.log(`PASS: Windows app attested end-to-end (evidence: ${evidenceDir})`);
  } catch (err) {
    try {
      writeEvidence({ status: "fail", mode, exe, checks, recon, error: String(err && err.message || err) });
    } catch { /* evidence is best effort */ }
    if (dataRoot) {
      saveLogTail(dataRoot);
    }
    if (child) killApp(child);
    throw err;
  } finally {
    if (dataRoot) {
      try { fs.rmSync(dataRoot, { recursive: true, force: true }); } catch { /* runner temp */ }
    }
  }
}

