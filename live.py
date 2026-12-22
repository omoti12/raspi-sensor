# 公開ページ用に、粉塵・個数・騒音・ヒーターの「今の値」を返す（ポート 8003）
# 公開ページ（docs/index.html）が数秒ごとに読みに来る。
# 外からは Tailscale Funnel 経由で https://sanngou.taildf0ddf.ts.net/live として見える。
# 返すのは /live だけ（記録ファイルそのものやラズパイの情報は出さない）。
import datetime
import json
import math
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8003
DUST_LOG = os.path.expanduser("~/dust_log.csv")
NOISE_LOG = os.path.expanduser("~/noise_log.csv")
HEATER_STATE = "/dev/shm/heater.json"   # ヒーター制御（heater_control.py）の今の状態
FMT = "%Y-%m-%d %H:%M:%S"
WINDOW = 60  # 個数と騒音は直近何秒で平均するか（公開ページの「直近1分」に合わせる）


def tail_rows(path, max_bytes=65536):
    """記録ファイルの末尾だけ読んで [(時刻, [値...]), ...] を返す。"""
    if not os.path.exists(path):
        return []
    with open(path, "rb") as f:
        size = f.seek(0, os.SEEK_END)
        f.seek(max(0, size - max_bytes))
        if f.tell() > 0:
            f.readline()  # 途中から読んだ最初の行は捨てる
        text = f.read().decode("utf-8", "replace").replace("\x00", "")
    rows = []
    for line in text.splitlines():
        p = line.split(",")
        try:
            rows.append((datetime.datetime.strptime(p[0], FMT), p[1:]))
        except (ValueError, IndexError):
            continue
    return rows


def num(s):
    try:
        return float(s)
    except (ValueError, TypeError):
        return None


def latest():
    now = datetime.datetime.now()
    since = now - datetime.timedelta(seconds=WINDOW)
    out = {"now": int(now.timestamp() * 1000), "sps": None, "hm": None,
           "count": None, "noise": None, "dust_t": None, "noise_t": None, "heater": None}

    dust = tail_rows(DUST_LOG)
    for t, v in reversed(dust):  # 一番新しい値（5秒ごと）
        v = (v + [""] * 12)[:12]
        sps = [num(x) for x in v[0:4]]
        hm = [num(x) for x in v[4:7]]
        if out["sps"] is None and all(x is not None for x in sps):
            out["sps"] = sps
        if out["hm"] is None and all(x is not None for x in hm):
            out["hm"] = hm
        if out["dust_t"] is None:
            out["dust_t"] = int(t.timestamp() * 1000)
        if out["sps"] and out["hm"]:
            break
    # 個数：直近1分の平均を「空気1Lあたり」にする（個/cm³ × 1000）
    nc = [[num(x) for x in (v + [""] * 12)[7:12]] for t, v in dust if t >= since]
    nc = [c for c in nc if all(x is not None for x in c)]
    if nc:
        out["count"] = [round(sum(c) / len(c) * 1000) for c in zip(*nc)]

    # 騒音：直近1分の平均（音のエネルギーで平均＝Leq）と最大
    noise = tail_rows(NOISE_LOG)
    db = [num(v[0]) for t, v in noise if t >= since and v]
    db = [x for x in db if x is not None]
    if db:
        leq = 10 * math.log10(sum(10 ** (x / 10) for x in db) / len(db))
        out["noise"] = [round(leq, 1), round(max(db), 1)]
    if noise:
        out["noise_t"] = int(noise[-1][0].timestamp() * 1000)
    out["heater"] = heater()
    return out


def heater():
    """ヒーター制御の今の状態（温度・強さ・理由）。30秒以上更新がなければ None（止まっている）"""
    try:
        with open(HEATER_STATE, encoding="utf-8") as f:
            h = json.load(f)
        t = datetime.datetime.fromisoformat(h["iso"]).timestamp()
    except (OSError, ValueError, KeyError):
        return None
    if datetime.datetime.now().timestamp() - t > 30:
        return None
    return {"t": int(t * 1000), "temp": h.get("temp"), "duty": h.get("duty"), "on": h.get("on"),
            "reason": h.get("reason"), "target": h.get("target"), "max": h.get("max")}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?")[0] != "/live":
            self.send_error(404)
            return
        body = json.dumps(latest()).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    print(f"今の値を http://localhost:{PORT}/live で返します", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
