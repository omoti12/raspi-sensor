# 公開ページ用に、粉塵・個数・騒音・ヒーターの「今の値」を返す（ポート 8003）
# 公開ページ（docs/index.html）が数秒ごとに読みに来る。
# 外からは Tailscale Funnel 経由で https://sanngou.taildf0ddf.ts.net/live として見える。
# 返すのは /live だけ（記録ファイルそのものやラズパイの情報は出さない）。
# POST /heater で、ヒーターの「動かす／止める」を受け付ける（パスワードが要る。まちがいが続くと15分止める）。
import datetime
import hashlib
import hmac
import json
import math
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8003
DUST_LOG = os.path.expanduser("~/dust_log.csv")
NOISE_LOG = os.path.expanduser("~/noise_log.csv")
HEATER_STATE = "/dev/shm/heater.json"   # ヒーター制御（heater_control.py）の今の状態
HEATER_CONTROL = os.path.expanduser("~/.heater_control.json")       # 「動かす／止める」（heater_control.py が読む）
PASSWORD_FILE = os.path.expanduser("~/.config/heater/password.json")  # heater_password.py で作る（ハッシュだけ）
TARGET_RANGE = (15, 57)                 # サイトから決められる設定温度[℃]（さらに「必ず切る温度」より3℃以上低く）
SURFACE_RANGE = (40, 150)               # サイトから決められる「表面で切る温度」[℃]
MAX_TEMP_RANGE = (25, 60)               # サイトから決められる「必ず切る温度」[℃]（アクリルの箱なので60℃まで）
DUTY_RANGE = (10, 100)                  # サイトから決められる強さの上限[%]（本人の希望で100%まで。サーモスタットと温度ヒューズが付くまでは近くにいるときだけ）
ON_RANGE = (10, 180)                    # サイトから決められる「入りっぱなしの上限」[分]
REST_RANGE = (1, 60)                    # サイトから決められる「休ませる時間」[分]
MAX_FAILS, LOCK_SEC = 5, 15 * 60        # パスワードを5回まちがえたら15分は受け付けない
fails = []                              # まちがえた時刻
locked_until = 0.0
lock = threading.Lock()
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
            "reason": h.get("reason"), "target": h.get("target"), "max": h.get("max"),
            "run": h.get("run"), "recent": h.get("recent") or [],
            "surface": h.get("surface"), "surface_max": h.get("surface_max"), "max_duty": h.get("max_duty"), "max_on_min": h.get("max_on_min"), "rest_min": h.get("rest_min"), "kp": h.get("kp"), "ti": h.get("ti"), "td": h.get("td")}


def password_ok(password):
    """保存してあるハッシュと比べる。パスワードが決めてなければ、いつも False"""
    try:
        with open(PASSWORD_FILE, encoding="utf-8") as f:
            m = json.load(f)
        h = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(m["salt"]), int(m["rounds"]))
        return hmac.compare_digest(h.hex(), m["hash"])
    except (OSError, ValueError, KeyError, TypeError):
        return False


def control(body):
    """「動かす／止める」。返す値: (HTTP の番号, 返す中身)"""
    global locked_until
    try:
        req = json.loads(body)
        action, password = req.get("action"), str(req.get("password", ""))
    except (ValueError, AttributeError):
        return 400, {"ok": False, "error": "送られた中身が読めません"}
    if action not in ("start", "stop", "set"):
        return 400, {"ok": False, "error": "start・stop・set のどれかを指定してください"}
    new = {}
    if action == "set":
        try:
            new["target"] = round(float(req["target"]), 1)
            new["max_duty"] = round(float(req["max_duty"]))
        except (KeyError, TypeError, ValueError):
            return 400, {"ok": False, "error": "設定温度と強さの上限を数字で入れてください"}
        if not TARGET_RANGE[0] <= new["target"] <= TARGET_RANGE[1]:
            return 400, {"ok": False, "error": f"設定温度は {TARGET_RANGE[0]}〜{TARGET_RANGE[1]}℃ にしてください"}
        if req.get("max_temp") is not None:
            try:
                new["max_temp"] = round(float(req["max_temp"]), 1)
            except (TypeError, ValueError):
                return 400, {"ok": False, "error": "必ず切る温度を数字で入れてください"}
            if not MAX_TEMP_RANGE[0] <= new["max_temp"] <= MAX_TEMP_RANGE[1]:
                return 400, {"ok": False, "error": f"必ず切る温度は {MAX_TEMP_RANGE[0]}〜{MAX_TEMP_RANGE[1]}℃ にしてください"}
            if new["target"] > new["max_temp"] - 3:
                return 400, {"ok": False, "error": "設定温度は、必ず切る温度より3℃以上低くしてください"}
        if req.get("surface_max") is not None:
            try:
                new["surface_max"] = round(float(req["surface_max"]))
            except (TypeError, ValueError):
                return 400, {"ok": False, "error": "表面で切る温度を数字で入れてください"}
            if new["surface_max"] != 0 and not SURFACE_RANGE[0] <= new["surface_max"] <= SURFACE_RANGE[1]:
                return 400, {"ok": False, "error": f"表面で切る温度は {SURFACE_RANGE[0]}〜{SURFACE_RANGE[1]}℃ か、0（切らない）にしてください"}
        if not DUTY_RANGE[0] <= new["max_duty"] <= DUTY_RANGE[1]:
            return 400, {"ok": False, "error": f"強さの上限は {DUTY_RANGE[0]}〜{DUTY_RANGE[1]}% にしてください"}
        for key, rng, name in (("max_on_min", ON_RANGE, "入りっぱなしの上限"), ("rest_min", REST_RANGE, "休ませる時間")):
            if req.get(key) is None:
                continue
            try:
                new[key] = round(float(req[key]))
            except (TypeError, ValueError):
                return 400, {"ok": False, "error": f"{name}を数字で入れてください"}
            if not rng[0] <= new[key] <= rng[1]:
                return 400, {"ok": False, "error": f"{name}は {rng[0]}〜{rng[1]}分 にしてください"}
    with lock:
        now = time.time()
        if now < locked_until:
            return 429, {"ok": False, "error": f"パスワードを続けてまちがえたため、あと{int((locked_until - now) / 60) + 1}分は使えません"}
        if not os.path.exists(PASSWORD_FILE):
            return 503, {"ok": False, "error": "パスワードがまだ決められていません（ラズパイで heater_password.py）"}
        if not password_ok(password):
            fails[:] = [t for t in fails if now - t < LOCK_SEC] + [now]
            if len(fails) >= MAX_FAILS:
                locked_until = now + LOCK_SEC
                fails.clear()
                print(f"{datetime.datetime.now():%m/%d %H:%M:%S} パスワードを{MAX_FAILS}回まちがえたので15分止めます", flush=True)
            return 401, {"ok": False, "error": "パスワードがちがいます"}
        fails.clear()
        try:
            with open(HEATER_CONTROL, encoding="utf-8") as f:
                cur = json.load(f)
            if not isinstance(cur, dict):
                cur = {}
        except (OSError, ValueError):
            cur = {}
        if action == "set":
            cur.update(new)
            what = f"設定 {new['target']:g}℃・上限 {new['max_duty']}%" + (f"・必ず切る {new['max_temp']:g}℃" if "max_temp" in new else "") + (("・表面では切らない" if new["surface_max"] == 0 else f"・表面 {new['surface_max']}℃") if "surface_max" in new else "") + (
                f"・入りっぱなし {new['max_on_min']}分・休み {new['rest_min']}分" if "rest_min" in new and "max_on_min" in new else "")
        else:
            cur["run"] = action == "start"
            what = "動かす" if cur["run"] else "止める"
        cur["at"] = datetime.datetime.now().isoformat(timespec="seconds")
        with open(HEATER_CONTROL + ".tmp", "w", encoding="utf-8") as f:
            json.dump(cur, f)
        os.replace(HEATER_CONTROL + ".tmp", HEATER_CONTROL)
        print(f"{datetime.datetime.now():%m/%d %H:%M:%S} サイトから「{what}」", flush=True)
        return 200, {"ok": True, "run": cur.get("run"), "action": action}


class Handler(BaseHTTPRequestHandler):
    def send_json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path.split("?")[0] != "/heater":
            self.send_error(404)
            return
        n = int(self.headers.get("Content-Length") or 0)
        if n > 2000:
            self.send_json(413, {"ok": False, "error": "大きすぎます"})
            return
        code, obj = control(self.rfile.read(n).decode("utf-8", "replace"))
        if code == 401:
            time.sleep(1)       # まちがえたときは少し待たせる（何度も試されにくくする）
        self.send_json(code, obj)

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
