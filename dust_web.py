# 粉塵センサー（SPS30・HM3301）の値をブラウザで見られるようにする
# 起動：python3 ~/raspi-sensor/dust_web.py
# 表示：http://sanngou.local:8002
# 記録：dust_log.csv（画面の「CSVをダウンロード」からも取れる）
# どちらかのセンサーがつながっていなくても、つながっている方だけで動く。
# センサーを抜いても止まらず、挿し直せば自動でつなぎ直す。
import csv
import datetime
import fcntl
import json
import os
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from safelog import Appender

PORT = 8002
INTERVAL = 5  # 何秒ごとに測るか
LOG = os.path.expanduser("~/dust_log.csv")
KEEP = int(24 * 3600 / INTERVAL)  # 画面用に24時間分を覚えておく
RETRY = 30     # センサーが外れているとき、何秒ごとにつなぎ直しを試すか
MAX_FAIL = 3   # 何回続けて読めなかったら「外れた」とみなすか

history = deque(maxlen=KEEP)
lock = threading.Lock()


class HM3301:
    """Grove HM3301（I2C 0x40）。追加ライブラリなしで読む。"""

    def __init__(self, bus="/dev/i2c-1", addr=0x40):
        self.fd = os.open(bus, os.O_RDWR)
        fcntl.ioctl(self.fd, 0x0703, addr)
        os.write(self.fd, bytes([0x88]))  # I2C モードを有効にする
        time.sleep(0.1)

    def close(self):
        try:
            os.close(self.fd)
        except OSError:
            pass

    def read(self):
        """(PM1.0, PM2.5, PM10) を μg/m³ で返す。読めなければ None。"""
        d = os.read(self.fd, 29)
        if len(d) != 29 or (sum(d[:28]) & 0xFF) != d[28]:
            return None
        return tuple(d[i] << 8 | d[i + 1] for i in (10, 12, 14))


def open_sps():
    try:
        from sps30 import SPS30
        sps = SPS30()
        sps.start()
        print("SPS30：接続しました", flush=True)
        return sps
    except Exception as e:
        print(f"SPS30：使えません（{e}）", flush=True)
        return None


def open_hm():
    try:
        hm = HM3301()
        print("HM3301：接続しました", flush=True)
        return hm
    except Exception as e:
        print(f"HM3301：使えません（{e}）", flush=True)
        return None


HEADER = ["日時",
          "SPS30_PM1.0", "SPS30_PM2.5", "SPS30_PM4.0", "SPS30_PM10",
          "HM3301_PM1.0", "HM3301_PM2.5", "HM3301_PM10",
          "SPS30_NC0.5(個/cm3)", "SPS30_NC1.0(個/cm3)", "SPS30_NC2.5(個/cm3)",
          "SPS30_NC4.0(個/cm3)", "SPS30_NC10(個/cm3)"]


def ensure_header():
    """記録ファイルの見出しを最新にする（個数の列を足す前のファイルにも対応）。
    書き換えは一時ファイルに書いてから入れ替えるので、途中で電源が切れても元のファイルは残る。"""
    if not os.path.exists(LOG):
        write_header_file([])
        return
    with open(LOG, encoding="utf-8", errors="replace") as f:
        first = f.readline().strip().lstrip("\ufeff")
    if first == ",".join(HEADER):
        return
    with open(LOG, encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    if lines and lines[0].lstrip("\ufeff").startswith("日時"):
        lines = lines[1:]
    write_header_file(lines)


def write_header_file(lines):
    tmp = LOG + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerow(HEADER)
        f.writelines(lines)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, LOG)


def measure_loop():
    ensure_header()
    log = Appender(LOG)
    sps = hm = None
    sps_fail = hm_fail = 0
    sps_try = hm_try = 0.0
    while True:
        now_s = time.time()
        # 外れているセンサーは、RETRY 秒ごとにつなぎ直しを試す
        if sps is None and now_s - sps_try >= RETRY:
            sps_try = now_s
            sps = open_sps()
            sps_fail = 0
            if sps:
                time.sleep(3)
        if hm is None and now_s - hm_try >= RETRY:
            hm_try = now_s
            hm = open_hm()
            hm_fail = 0

        s = h = nc = None
        if sps:
            try:
                v = sps.read_all()
                s = [round(x, 1) for x in v[:4]] if v else None
                nc = [round(x, 2) for x in v[4:9]] if v else None
                sps_fail = 0
            except Exception as e:
                sps_fail += 1
                print(f"SPS30 読み取りエラー（{sps_fail}回目）：{e}", flush=True)
                if sps_fail >= MAX_FAIL:
                    print("SPS30：外れたとみなします。つなぎ直しを待ちます", flush=True)
                    sps.close()
                    sps, sps_try = None, time.time()
        if hm:
            try:
                v = hm.read()
                h = list(v) if v else None
                hm_fail = 0
            except Exception as e:
                hm_fail += 1
                print(f"HM3301 読み取りエラー（{hm_fail}回目）：{e}", flush=True)
                if hm_fail >= MAX_FAIL:
                    print("HM3301：外れたとみなします。つなぎ直しを待ちます", flush=True)
                    hm.close()
                    hm, hm_try = None, time.time()

        now = datetime.datetime.now()
        with lock:
            history.append({"t": int(now.timestamp() * 1000), "sps": s, "hm": h})
        if s or h:  # どちらも読めなかった時刻は記録しない
            try:
                log.write([now.strftime("%Y-%m-%d %H:%M:%S")]
                          + (s if s else [""] * 4) + (h if h else [""] * 3)
                          + (nc if nc else [""] * 5))
            except OSError as e:
                print(f"記録エラー：{e}", flush=True)
                log.close()
                log = Appender(LOG)
        time.sleep(INTERVAL)


PAGE = """<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>粉塵モニター</title>
<style>
body{margin:0;font-family:sans-serif;background:#f5f6f8;color:#222}
header{background:#1f2937;color:#fff;padding:12px 20px;font-size:20px}
main{max-width:960px;margin:0 auto;padding:16px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px}
.card{background:#fff;border-radius:8px;padding:14px 16px;box-shadow:0 1px 3px #0002}
.card h2{margin:0 0 8px;font-size:16px}
.row{display:flex;justify-content:space-between;padding:3px 0;font-size:15px}
.row b{font-size:22px}
.unit{font-size:12px;color:#666}
.off{color:#999}
.box{background:#fff;border-radius:8px;padding:14px 16px;margin-top:12px;box-shadow:0 1px 3px #0002}
.ctl{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:8px}
button{border:1px solid #bbb;background:#fff;border-radius:6px;padding:5px 12px;cursor:pointer}
button.on{background:#1f2937;color:#fff;border-color:#1f2937}
.legend span{display:inline-block;margin-right:14px;font-size:14px}
.legend i{display:inline-block;width:14px;height:3px;vertical-align:middle;margin-right:4px}
svg{width:100%;height:auto}
#time{color:#666;font-size:13px;margin-top:6px}
a{color:#2563eb}
</style></head><body>
<header>粉塵モニター</header>
<main>
<div class="cards">
 <div class="card"><h2>SPS30</h2><div id="sps"></div></div>
 <div class="card"><h2>HM3301</h2><div id="hm"></div></div>
</div>
<div id="time"></div>
<div class="box">
 <div class="ctl" id="items"></div>
 <div class="ctl" id="ranges"></div>
 <div class="legend"><span><i style="background:#2563eb"></i>SPS30</span><span><i style="background:#ea580c"></i>HM3301</span></div>
 <svg id="chart" viewBox="0 0 800 320"></svg>
 <div><a href="/csv">CSVをダウンロード</a></div>
</div>
</main>
<script>
const ITEMS = {pm1: ["PM1.0", 0, 0], pm25: ["PM2.5", 1, 1], pm10: ["PM10", 3, 2]};
const RANGES = [[10, "10分"], [60, "1時間"], [360, "6時間"], [1440, "24時間"]];
let item = "pm25", minutes = 60;

function buttons(id, list, current, set) {
  const el = document.getElementById(id);
  el.innerHTML = "";
  list.forEach(([key, label]) => {
    const b = document.createElement("button");
    b.textContent = label;
    if (key === current) b.className = "on";
    b.onclick = () => { set(key); draw(); update(); };
    el.appendChild(b);
  });
}
function draw() {
  buttons("items", Object.entries(ITEMS).map(([k, v]) => [k, v[0]]), item, k => item = k);
  buttons("ranges", RANGES, minutes, k => minutes = k);
}

function card(id, values, labels) {
  const el = document.getElementById(id);
  if (!values) { el.innerHTML = '<div class="off">データなし</div>'; return; }
  el.innerHTML = labels.map((l, i) =>
    `<div class="row"><span>${l}</span><span><b>${values[i]}</b> <span class="unit">µg/m³</span></span></div>`
  ).join("");
}

function line(points, color) {
  if (points.length < 2) return "";
  return `<polyline fill="none" stroke="${color}" stroke-width="2" points="${points.join(" ")}"/>`;
}

function chart(rows) {
  const W = 800, H = 320, L = 50, R = 10, T = 10, B = 30;
  const now = Date.now(), t0 = now - minutes * 60000;
  const [, si, hi] = ITEMS[item];
  const sv = rows.filter(r => r.sps).map(r => [r.t, r.sps[si]]);
  const hv = rows.filter(r => r.hm).map(r => [r.t, r.hm[hi]]);
  let ymax = Math.max(10, ...sv.map(v => v[1]), ...hv.map(v => v[1]));
  const step = Math.pow(10, Math.floor(Math.log10(ymax)));
  ymax = Math.ceil(ymax / step) * step;
  const x = t => L + (t - t0) / (now - t0) * (W - L - R);
  const y = v => H - B - v / ymax * (H - T - B);
  let s = "";
  for (let i = 0; i <= 5; i++) {
    const v = ymax * i / 5, yy = y(v);
    s += `<line x1="${L}" x2="${W - R}" y1="${yy}" y2="${yy}" stroke="#e5e7eb"/>`;
    s += `<text x="${L - 6}" y="${yy + 4}" font-size="12" text-anchor="end" fill="#666">${+v.toFixed(1)}</text>`;
  }
  for (let i = 0; i <= 4; i++) {
    const t = t0 + (now - t0) * i / 4, d = new Date(t);
    const label = d.getHours() + ":" + String(d.getMinutes()).padStart(2, "0");
    s += `<text x="${x(t)}" y="${H - 8}" font-size="12" text-anchor="middle" fill="#666">${label}</text>`;
  }
  s += line(sv.map(([t, v]) => `${x(t).toFixed(1)},${y(v).toFixed(1)}`), "#2563eb");
  s += line(hv.map(([t, v]) => `${x(t).toFixed(1)},${y(v).toFixed(1)}`), "#ea580c");
  s += `<text x="${L}" y="${T + 12}" font-size="12" fill="#666">µg/m³</text>`;
  document.getElementById("chart").innerHTML = s;
}

async function update() {
  try {
    const rows = await (await fetch("/data?min=" + minutes)).json();
    const last = rows[rows.length - 1] || {};
    card("sps", last.sps, ["PM1.0", "PM2.5", "PM4.0", "PM10"]);
    card("hm", last.hm, ["PM1.0", "PM2.5", "PM10"]);
    document.getElementById("time").textContent =
      last.t ? "最終更新：" + new Date(last.t).toLocaleString("ja-JP") : "測定待ち…";
    chart(rows);
  } catch (e) {
    document.getElementById("time").textContent = "ラズパイに接続できません";
  }
}
draw();
update();
setInterval(update, 5000);
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def send(self, body, ctype, extra=None):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path in ("/", "/index.html"):
            self.send(PAGE.encode(), "text/html; charset=utf-8")
        elif url.path == "/data":
            minutes = int(parse_qs(url.query).get("min", ["60"])[0])
            since = (time.time() - minutes * 60) * 1000
            with lock:
                rows = [r for r in history if r["t"] >= since]
            self.send(json.dumps(rows).encode(), "application/json")
        elif url.path == "/csv":
            with open(LOG, "rb") as f:
                # Excelで文字化けしないよう、先頭にBOMを付ける
                body = b"\xef\xbb\xbf" + f.read()
            self.send(body, "text/csv; charset=utf-8",
                      {"Content-Disposition": 'attachment; filename="dust_log.csv"'})
        else:
            self.send_error(404)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    threading.Thread(target=measure_loop, daemon=True).start()
    print(f"http://sanngou.local:{PORT} をブラウザで開いてください（終了は Ctrl + C）", flush=True)
    try:
        ThreadingHTTPServer(("", PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        pass
