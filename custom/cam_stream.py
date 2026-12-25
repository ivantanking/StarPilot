import sys, os, time, subprocess, io, threading, urllib.parse
import numpy as np
from PIL import Image
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn

for p in ("/data/openpilot/openpilot", "/data/openpilot"):
    if os.path.isdir(p) and p not in sys.path:
        sys.path.insert(0, p)

from msgq.visionipc import VisionIpcClient
try:
    from msgq.visionipc import VisionStreamType
except ImportError:
    from cereal.visionipc import VisionStreamType

STREAMS = {
    "road": getattr(VisionStreamType, "VISION_STREAM_NARROW_ROAD", getattr(VisionStreamType, "VISION_STREAM_ROAD", 0)),
    "wide": getattr(VisionStreamType, "VISION_STREAM_WIDE_ROAD", 2),
    "driver": getattr(VisionStreamType, "VISION_STREAM_CABIN", getattr(VisionStreamType, "VISION_STREAM_DRIVER", 1)),
}

def make_lut(g, k):
    return np.array([min(255, int(((i / 255.0) ** g) * 255 * k)) for i in range(256)], dtype=np.uint8)

LUTS = {
    "0": None,
    "1": make_lut(0.70, 1.35),
    "2": make_lut(0.58, 1.65),
    "3": make_lut(0.45, 2.00),
}

SNAP_DIR = "/data/media/0/snaps"
os.makedirs(SNAP_DIR, exist_ok=True)
os.makedirs("/data/tailscale", exist_ok=True)

CFG, VCFG, SCFG, RCFG, PCFG = "/data/tailscale/sleep_sec.txt", "/data/tailscale/low_v.txt", "/data/tailscale/sentry_sens.txt", "/data/tailscale/sentry_record.txt", "/data/tailscale/sentry_prerecord.txt"
sleep_sec = float(open(CFG).read().strip()) if os.path.exists(CFG) else 10.0
low_v = float(open(VCFG).read().strip()) if os.path.exists(VCFG) else 11.4
sentry_sens = float(open(SCFG).read().strip()) if os.path.exists(SCFG) else 0.20
record_sec = int(float(open(RCFG).read().strip())) if os.path.exists(RCFG) else 15
pre_sec = int(float(open(PCFG).read().strip())) if os.path.exists(PCFG) else 0
lock = threading.Lock()
spawned_proc, sleep_timer, latest_v, last_req = None, None, 0.0, 0.0

class ThreadedHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True

def get_camerad_paths():
    for base in ("/data/openpilot/openpilot", "/data/openpilot"):
        bin_path = os.path.join(base, "system/camerad/camerad")
        if os.path.exists(bin_path):
            return bin_path, base
    return "/data/openpilot/openpilot/system/camerad/camerad", "/data/openpilot/openpilot"

def v_loop():
    global latest_v
    low_cnt, pd_obj = 0, None
    try:
        import cereal.messaging as messaging
        sm = messaging.SubMaster(["peripheralState", "deviceState"])
    except Exception:
        sm = None
    while True:
        found = 0.0
        if sm:
            try:
                sm.update(300)
                if sm.updated["peripheralState"]:
                    raw = sm["peripheralState"].voltage
                    v = raw / 1000.0 if raw > 100 else float(raw)
                    if 10.0 <= v <= 15.5:
                        found = v
            except Exception:
                pass
        if found == 0.0:
            try:
                if pd_obj is None:
                    from panda import Panda
                    pd_obj = Panda()
                raw = pd_obj.health().get("voltage", 0)
                v = raw / 1000.0 if raw > 100 else float(raw)
                if 10.0 <= v <= 15.5:
                    found = v
            except Exception:
                pd_obj = None
        if found > 0.0:
            latest_v = found
            is_onroad = bool(sm and sm.alive["deviceState"] and sm["deviceState"].started)
            if not is_onroad and low_v > 0 and found < low_v:
                low_cnt += 1
                if low_cnt >= 6:
                    subprocess.Popen(["sudo", "poweroff"])
            else:
                low_cnt = 0
        else:
            latest_v, low_cnt = 0.0, 0
        time.sleep(5.0)

def sleep_cam():
    global spawned_proc
    with lock:
        if time.time() - last_req >= sleep_sec and spawned_proc is not None:
            try:
                spawned_proc.terminate()
                spawned_proc.wait(timeout=3)
            except Exception:
                pass
            subprocess.run(["pkill", "-f", "camerad"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            spawned_proc = None

def touch_cam():
    global last_req, spawned_proc, sleep_timer
    last_req = time.time()
    with lock:
        if sleep_timer:
            sleep_timer.cancel()
        if subprocess.run(["pgrep", "-f", "camerad"], stdout=subprocess.PIPE).returncode != 0:
            cam_bin, cam_cwd = get_camerad_paths()
            spawned_proc = subprocess.Popen(
                [cam_bin],
                cwd=cam_cwd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            time.sleep(2.2)
        if spawned_proc is not None:
            sleep_timer = threading.Timer(sleep_sec + 1.0, sleep_cam)
            sleep_timer.start()

def grab_jpg(cam="road", lv="0", full=False):
    touch_cam()
    c = VisionIpcClient("camerad", STREAMS.get(cam, STREAMS["road"]), True)
    for _ in range(15):
        if c.connect(False):
            break
        time.sleep(0.15)
    if not c.is_connected():
        return None
    buf = None
    for _ in range(5):
        b = c.recv()
        if b is not None:
            buf = b
        else:
            break
    if buf is None:
        return None
    w, h, s = buf.width, buf.height, buf.stride
    d = np.frombuffer(buf.data, dtype=np.uint8)
    if len(d) >= h * s * 3:
        rgb = d[:h * s * 3].reshape((h, s, 3))[:h, :w, :]
    else:
        y = d[:h * s].reshape((h, s))[:h, :w].astype(np.float32)
        uv_offset = getattr(buf, "uv_offset", None)
        if not uv_offset or uv_offset <= 0:
            uv_offset = len(d) - (h // 2) * s
        uv = d[uv_offset : uv_offset + (h // 2) * s].reshape((h // 2, s))[:(h // 2), :w]
        u = np.repeat(np.repeat(uv[:, 0::2], 2, axis=0), 2, axis=1)[:h, :w].astype(np.float32) - 128.0
        v = np.repeat(np.repeat(uv[:, 1::2], 2, axis=0), 2, axis=1)[:h, :w].astype(np.float32) - 128.0
        rgb = np.dstack((
            np.clip(y + 1.402 * v, 0, 255),
            np.clip(y - 0.344136 * u - 0.714136 * v, 0, 255),
            np.clip(y + 1.772 * u, 0, 255),
        )).astype(np.uint8)
    lut = LUTS.get(lv)
    if lut is not None:
        rgb = lut[rgb]
    img = Image.fromarray(rgb, "RGB")
    if not full and w > 960:
        nh = int(h * (960.0 / w))
        img = img.resize((960, nh), Image.Resampling.BILINEAR)
    o = io.BytesIO()
    img.save(o, format="JPEG", quality=94 if full else 80)
    return o.getvalue()

HTML = '''<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>C4</title>
<style>body{margin:0;background:#000;color:#fff;font-family:sans-serif;display:flex;flex-direction:column;height:100vh}.bar{display:flex;flex-wrap:wrap;justify-content:center;align-items:center;gap:5px;padding:7px;background:#111}button,select{background:#2c2c2e;color:#fff;border:0;padding:7px 9px;border-radius:8px;font-size:13px}button.a{background:#0a84ff;font-weight:bold}button.g{background:#30d158;color:#000;font-weight:bold}button.s{background:#ff9f0a;color:#000;font-weight:bold}#bat{padding:5px 7px;font-size:13px;font-weight:bold}#msg{position:fixed;top:60px;left:50%;transform:translateX(-50%);background:#30d158;color:#000;padding:8px 16px;border-radius:20px;font-weight:bold;display:none;z-index:99}#th{position:fixed;bottom:14px;left:14px;width:110px;border:2px solid #30d158;border-radius:8px;display:none;z-index:99}.v{flex:1;display:flex;justify-content:center;align-items:center;overflow:hidden}img#cam{max-width:100%;max-height:100%}</style></head>
<body><div id="msg"></div><img id="th"/><div class="bar"><button id="road" class="a" onclick="sw(this.id)">標準</button><button id="wide" onclick="sw(this.id)">廣角</button><button id="driver" onclick="sw(this.id)">車內</button><button class="s" onclick="snap()">📸 截圖</button><span id="bat">🔋 --V</span><button style="background:#636366" onclick="pw(this,'reboot','🔄 重啟')">🔄 重啟</button><button style="background:#ff453a" onclick="pw(this,'poweroff','⏻ 關機')">⏻ 關機</button></div>
<div class="bar"><button id="g0" class="g" onclick="sg(0)">正常</button><button id="g1" onclick="sg(1)">1.35x</button><button id="g2" onclick="sg(2)">1.65x</button><button id="g3" onclick="sg(3)">2.0x</button><select id="fps" onchange="sf(this.value)"><option value="2000">0.5幀</option><option value="1000" selected>1幀/秒</option><option value="500">2幀/秒</option><option value="333">3幀/秒</option><option value="250">4幀/秒</option></select><select id="slp" onchange="ss(this.value)"><option value="5">休眠5s</option><option value="10" selected>休眠10s</option><option value="30">休眠30s</option><option value="60">休眠60s</option></select><select id="lv" onchange="slv(this.value)"><option value="0">低壓:關</option><option value="11.2">11.2V</option><option value="11.4" selected>11.4V</option><option value="11.6">11.6V</option><option value="11.8">11.8V</option></select><select id="sn" onchange="ssn(this.value)"><option value="0">哨兵:關</option><option value="0.12">極靈敏0.12</option><option value="0.2" selected>標準0.20</option><option value="0.3">較低0.30</option><option value="0.45">最低0.45</option></select><select id="rc" onchange="src2(this.value)"><option value="10">錄影10秒</option><option value="15" selected>錄影15秒</option><option value="30">錄影30秒</option><option value="60">錄影60秒</option><option value="120">錄影120秒</option></select><select id="pr" onchange="spr(this.value)"><option value="0" selected>預錄:關</option><option value="5">預錄5秒</option><option value="10">預錄10秒</option></select></div>
<div class="v"><img id="cam"/></div><script>
var c="road",g=0,ms=1000,tm={},busy=0;
function tip(t){var m=document.getElementById("msg");m.innerText=t;m.style.display="block";setTimeout(function(){m.style.display="none"},2500)}
function tick(){if(busy)return;busy=1;var i=new Image();i.onload=function(){document.getElementById("cam").src=i.src;busy=0;setTimeout(tick,ms)};i.onerror=function(){busy=0;setTimeout(tick,1500)};i.src="/frame.jpg?cam="+c+"&gain="+g+"&t="+Date.now()}
function sw(t){c=t;["road","wide","driver"].forEach(function(k){document.getElementById(k).className=(k===t?"a":"")})}
function sg(l){g=l;[0,1,2,3].forEach(function(k){document.getElementById("g"+k).className=(k===l?"g":"")})}
function sf(v){ms=parseInt(v)}
function ss(v){fetch("/sleep?s="+v)}
function slv(v){fetch("/lowv?v="+v)}
function spr(v){fetch("/prerecord?v="+v);tip(v==="0"?"🔋 預錄已關閉，恢復省電":"🎬 預錄震動前 "+v+" 秒")}
function src2(v){fetch("/record?v="+v);tip("🎥 哨兵錄影設為 "+v+" 秒")}
function ssn(v){fetch("/sens?v="+v);tip(v==="0"?"🛑 停車哨兵已關閉":"🛡️ 哨兵靈敏度設為 "+v)}
function snap(){tip("⏳ 儲存截圖中...");fetch("/snap.json?cam="+c+"&gain="+g+"&t="+Date.now()).then(function(r){return r.json()}).then(function(d){if(d.ok){var t=document.getElementById("th");t.src="/snaps/"+d.f;t.style.display="block";tip("✅ 已存C4！長按左下預覽圖可存相簿")}else tip("❌ 截圖失敗")})}
function pw(b,m,o){if(b.dataset.ok!=="1"){b.dataset.ok="1";b.innerText="確定"+o+"?";tm[m]=setTimeout(function(){b.dataset.ok="0";b.innerText=o},3500);return}clearTimeout(tm[m]);b.dataset.ok="0";b.innerText="執行中...";fetch("/"+m)}
fetch("/sleep").then(function(r){return r.json()}).then(function(d){document.getElementById("slp").value=String(Math.round(d.s))});
fetch("/lowv").then(function(r){return r.json()}).then(function(d){document.getElementById("lv").value=d.v===0?"0":d.v.toFixed(1)});
fetch("/prerecord").then(function(r){return r.json()}).then(function(d){document.getElementById("pr").value=String(d.v)});
fetch("/record").then(function(r){return r.json()}).then(function(d){document.getElementById("rc").value=String(d.v)});
fetch("/sens").then(function(r){return r.json()}).then(function(d){document.getElementById("sn").value=d.v===0?"0":String(d.v)});
setInterval(function(){fetch("/v").then(function(r){return r.json()}).then(function(d){var b=document.getElementById("bat");if(d.v>1){b.innerText="🔋 "+d.v.toFixed(2)+"V";b.style.color=d.v>=11.8?"#30d158":(d.v>=11.5?"#ff9f0a":"#ff453a")}})},3000);
tick();
</script></body></html>'''

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        global sleep_sec, low_v, sentry_sens, record_sec, pre_sec
        p = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(p.query)
        if p.path == "/":
            self.send_response(200)
            self.send_header("Content-type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(HTML.encode())
        elif p.path == "/v":
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            self.wfile.write(f'{{"v":{latest_v}}}'.encode())
        elif p.path == "/sleep":
            if "s" in qs:
                sleep_sec = max(3.0, float(qs["s"][0]))
                open(CFG, "w").write(str(sleep_sec))
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            self.wfile.write(f'{{"s":{sleep_sec}}}'.encode())
        elif p.path == "/lowv":
            if "v" in qs:
                low_v = float(qs["v"][0])
                open(VCFG, "w").write(str(low_v))
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            self.wfile.write(f'{{"v":{low_v}}}'.encode())
        elif p.path == "/sens":
            if "v" in qs:
                sentry_sens = float(qs["v"][0])
                open(SCFG, "w").write(str(sentry_sens))
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            self.wfile.write(f'{{"v":{sentry_sens}}}'.encode())
        elif p.path == "/record":
            if "v" in qs:
                record_sec = max(5, min(120, int(float(qs["v"][0]))))
                open(RCFG, "w").write(str(record_sec))
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            self.wfile.write(f'{{"v":{record_sec}}}'.encode())
        elif p.path == "/prerecord":
            if "v" in qs:
                pre_sec = int(float(qs["v"][0]))
                if pre_sec not in (0, 5, 10):
                    pre_sec = 0
                open(PCFG, "w").write(str(pre_sec))
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            self.wfile.write(f'{{"v":{pre_sec}}}'.encode())
        elif p.path in ("/reboot", "/poweroff"):
            self.send_response(200)
            self.end_headers()
            subprocess.Popen(["sudo", p.path[1:]])
        elif p.path == "/frame.jpg":
            f = grab_jpg(qs.get("cam", ["road"])[0], qs.get("gain", ["0"])[0], False)
            if not f:
                self.send_error(503)
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(f)
        elif p.path == "/snap.json":
            cam = qs.get("cam", ["road"])[0]
            f = grab_jpg(cam, qs.get("gain", ["0"])[0], True)
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            if f:
                fn = f"C4_{cam}_{int(time.time())}.jpg"
                open(f"{SNAP_DIR}/{fn}", "wb").write(f)
                self.wfile.write(f'{{"ok":true,"f":"{fn}"}}'.encode())
            else:
                self.wfile.write(b'{"ok":false}')
        elif p.path.startswith("/snaps/"):
            fp = f"{SNAP_DIR}/{os.path.basename(p.path)}"
            if os.path.exists(fp):
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.end_headers()
                self.wfile.write(open(fp, "rb").read())
            else:
                self.send_error(404)
        else:
            self.send_error(404)

if __name__ == "__main__":
    threading.Thread(target=v_loop, daemon=True).start()
    ThreadedHTTPServer(("0.0.0.0", 8088), H).serve_forever()

