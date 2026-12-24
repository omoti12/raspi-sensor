#!/usr/bin/env python3
"""ヒーター制御: SHT31 の温度を見て、ヒーター（SSR）を入れたり切ったりする。"""
# ============================================================
# このプログラムの役割
#   SHT31（Grove、I2C 0x44）の温度を読み、ヒーター（SSR）を入れたり切ったりする。やり方は2つ（HEATER_MODE）
#   pid（ふだん）: 1秒ごとに、ヒーターに入れる強さ（0〜100%）を PID で決める。
#     SSR を1秒に5回（HEATER_PWM_HZ）細かく入り切りして、その割合で強さを変える（PWM）
#     P: 設定温度との差に比例して入れる / I: 差が続くぶんを足していく（ずっと少し足りない、をなくす）
#     D: 温度の上がり方が速いと控える（行き過ぎを防ぐ）
#   onoff: 設定温度 − 幅 より低いと入れ、設定温度以上で切る（そのあいだは今のまま）
#
# 安全のため、次のときは必ず切る（ふだんの入り切りより優先）
#   ・温度が読めない（SHT31 が外れた・故障）
#   ・温度が上限（HEATER_MAX）以上
#   ・入りっぱなし（強さ上限のまま）が上限の時間（HEATER_MAX_ON_MIN）を超えた → 温まらない＝どこかおかしい。休ませる
#   ・公開ページで「止める」が押された（~/.heater_control.json。パスワードが要る。live.py が書く）
#   ・このプログラムやラズパイが止まった → ピンが出なくなり、回路の 10kΩ で必ず OFF
#   ラズパイと関係ない安全装置（温度ヒューズ・サーモスタット）は、回路の側で別に入れる
#
# つなぎ方（ラズパイ側）
#   16番ピン（GPIO23）→ 1kΩ → トランジスタ（KSP2222A）のベース。ベースと GND のあいだに 10kΩ
#   14番ピン（GND）→ ブレッドボードのマイナスの列（24V のマイナスもここにつなぐ）
#   トランジスタ → SSR（DRA1-CMXE100D6）→ ヒーター（24V 60W）
#   SHT31：専用の I2C（バス3）。赤=1番（3.3V）、黒=30番（GND）、白=29番（SDA、GPIO5）、黄=31番（SCL、GPIO6）
#     /boot/firmware/config.txt に dtoverlay=i2c-gpio,bus=3,i2c_gpio_sda=5,i2c_gpio_scl=6 を書いて再起動しておく
#     （3番・5番の I2C は HM3301 が使っているので、線を共有しないで済むように分けた）
#
# 動かし方
#   ふだんは systemd（heater-control.service）が自動で動かす
#   配線の確認（ヒーターを N 秒だけ入れて切る）: python3 ~/raspi-sensor/heater_control.py --test 3
#   ログを見る: journalctl -u heater-control -n 20
#   設定は heater-control.service の Environment= で変える（設定温度・幅・上限）
# ============================================================
import fcntl
import json
import os
import sys
import threading
import time
from collections import deque
from datetime import datetime

from gpiozero import DigitalOutputDevice, PWMOutputDevice

from safelog import Appender

# ---- 設定値（systemd の Environment= で変えられる）----
HEATER_PIN = os.environ.get("HEATER_PIN", "BOARD16")        # ヒーターの合図を出すピン（16番ピン = GPIO23）
SENSOR = os.environ.get("HEATER_SENSOR", "usb")            # 温度計: usb（Y2Kb の USB 温度モジュール）か sht31
USB_PORT = os.environ.get("HEATER_USB_PORT", "/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0")  # USB 温度計のポート
USB_BAUD = int(os.environ.get("HEATER_USB_BAUD", "921600"))  # USB 温度計の通信速度（Y2Kb の出荷時の設定）
SURFACE_PORT = os.environ.get("HEATER_SURFACE_PORT", "")    # ヒーター表面の温度計（K型熱電対の USB モジュール）。空なら使わない
SURFACE_MAX = float(os.environ.get("HEATER_SURFACE_MAX", "0"))  # 表面がこの温度[℃]以上なら切る（5℃下がるまで入れない）。0 = 表面では切らない（見るだけ）
USB_STALE = 30                                              # USB 温度計からこの秒数届かなければ「読めない」
SHT31_ADDR = int(os.environ.get("HEATER_SHT31_ADDR", "0x44"), 0)    # SHT31 の I2C アドレス（Grove は 0x44）
I2C_BUS = os.environ.get("HEATER_I2C_BUS", "3")             # SHT31 をつなぐ I2C（3 = 29番・31番ピンに作った専用の I2C）
TARGET = float(os.environ.get("HEATER_TARGET", "40"))       # 設定温度[℃]。これ以上になったら切る
BAND = float(os.environ.get("HEATER_BAND", "1"))            # 幅[℃]。設定温度 − 幅 より低くなったら入れる
MAX_TEMP = float(os.environ.get("HEATER_MAX", "45"))        # 上限[℃]。これ以上なら必ず切る
MAX_ON_MIN = float(os.environ.get("HEATER_MAX_ON_MIN", "30"))   # 入りっぱなしの上限[分]
REST_MIN = float(os.environ.get("HEATER_REST_MIN", "10"))   # 入りっぱなしの上限を超えたら、休ませる時間[分]
MODE = os.environ.get("HEATER_MODE", "pid")                # pid（割合を PID で決める）か onoff（入り切りだけ）
KP = float(os.environ.get("HEATER_KP", "8"))                # P: 1℃足りないと 何% 入れるか
TI = float(os.environ.get("HEATER_TI", "90"))              # I: 足りない分を何秒かけて足していくか（大きいほどゆっくり）。0 で使わない
TD = float(os.environ.get("HEATER_TD", "15"))               # D: 温度の上がり方を何秒先まで見越して控えるか。0 で使わない
I_BAND = float(os.environ.get("HEATER_I_BAND", "100"))     # I をためるのは、設定温度との差がこの℃以内のときだけ（100 = いつでもためる。小さくしすぎると設定温度の手前で止まる）
PWM_HZ = float(os.environ.get("HEATER_PWM_HZ", "5"))        # 1秒に何回入り切りするか（PWM）
MAX_DUTY = float(os.environ.get("HEATER_MAX_DUTY", "40"))  # 強さの上限[%]。ヒーターが熱くなりすぎるときに下げる
INTERVAL = 1 if MODE == "pid" else 5                        # 確かめる間隔[秒]
LOG_PATH = os.path.expanduser(os.environ.get("HEATER_LOG", "~/heater_log.csv"))   # 1分ごとの記録
STATE_PATH = "/dev/shm/heater.json"                         # 今の状態（ほかのプログラムが見る用）
CONTROL_PATH = os.path.expanduser("~/.heater_control.json")  # サイトの「動かす／止める」（live.py が書く）
WAIT_FOR_START = os.environ.get("HEATER_WAIT_FOR_START", "0") == "1"  # 1 = サイトで「動かす」を押すまで待つ（自動起動用）


def load_settings():
    """サイトで変えた設定温度・強さの上限があれば使う（なければ起動時の値のまま）。毎秒よぶ"""
    global TARGET, MAX_DUTY, MAX_ON_MIN, REST_MIN, MAX_TEMP, SURFACE_MAX
    try:
        with open(CONTROL_PATH, encoding="utf-8") as f:
            c = json.load(f)
        x = c.get("max_temp")
        if isinstance(x, (int, float)) and 25 <= x <= 60:               # 必ず切る温度（アクリルの箱なので60℃まで）
            if x != MAX_TEMP:
                print(f"{datetime.now():%H:%M:%S}  必ず切る温度を {x:g}℃ にしました（サイトから）", flush=True)
            MAX_TEMP = float(x)
        s = c.get("surface_max")
        if isinstance(s, (int, float)) and (s == 0 or 40 <= s <= 150):
            if s != SURFACE_MAX:
                print(f"{datetime.now():%H:%M:%S}  表面で切る温度を {s:g}℃ にしました（サイトから）", flush=True)
            SURFACE_MAX = float(s)
        t, m = c.get("target"), c.get("max_duty")
        if isinstance(t, (int, float)) and 10 <= t <= MAX_TEMP - 3:     # 安全の上限より3℃以上低いときだけ
            if t != TARGET:
                print(f"{datetime.now():%H:%M:%S}  設定温度を {t:g}℃ にしました（サイトから）", flush=True)
            TARGET = float(t)
        if isinstance(m, (int, float)) and 5 <= m <= 100:
            if m != MAX_DUTY:
                print(f"{datetime.now():%H:%M:%S}  強さの上限を {m:g}% にしました（サイトから）", flush=True)
            MAX_DUTY = float(m)
        for key, lo, hi, name in (("max_on_min", 10, 180, "入りっぱなしの上限"), ("rest_min", 1, 60, "休ませる時間")):
            v = c.get(key)
            if isinstance(v, (int, float)) and lo <= v <= hi:
                old = MAX_ON_MIN if key == "max_on_min" else REST_MIN
                if v != old:
                    print(f"{datetime.now():%H:%M:%S}  {name}を {v:g}分 にしました（サイトから）", flush=True)
                if key == "max_on_min":
                    MAX_ON_MIN = float(v)
                else:
                    REST_MIN = float(v)
    except (OSError, ValueError, AttributeError):
        pass


def run_allowed():
    """サイトで「止める」が押されていたら False。押されたことがなければ、手で動かしたときは True、自動起動のときは False"""
    try:
        with open(CONTROL_PATH, encoding="utf-8") as f:
            return bool(json.load(f).get("run"))
    except (OSError, ValueError, AttributeError):
        return not WAIT_FOR_START


def crc8(data):
    # SHT31 のデータが壊れていないか確かめる計算（初期値0xFF、多項式0x31）
    crc = 0xFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x31) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


class UsbThermo:
    """Y2Kb の USB 温度モジュール（Pt100 / K型熱電対）。「現在,平均,最大,最小」の行を約10秒ごとに送ってくる。
    裏で受け取り続けて、最後に届いた温度と時刻を覚えておく"""

    def __init__(self, port=None):
        import serial                       # USB のときだけ使う
        self.serial = serial
        self.port = port or USB_PORT
        self.temp = None
        self.ts = 0.0
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            try:
                with self.serial.Serial(self.port, USB_BAUD, timeout=2) as port:
                    while True:
                        line = port.readline()
                        parts = line.decode(errors="replace").strip().split(",")
                        if not line.endswith(b"\n") or len(parts) != 4:
                            continue        # 途中から読んだ行・壊れた行は飛ばす（ちぎれた行を温度と取りちがえない）
                        try:
                            t = float(parts[0])
                            [float(x) for x in parts[1:]]
                        except ValueError:
                            continue
                        if -200 <= t <= 1300:
                            self.temp, self.ts = t, time.time()
            except (OSError, self.serial.SerialException):
                time.sleep(2)               # 抜けた・開けないときは少し待ってつなぎ直す

    def read(self):
        """(温度, 届いた時刻)。しばらく届いていなければ温度は None"""
        if time.time() - self.ts > USB_STALE:
            return None, self.ts
        return self.temp, self.ts


class SurfaceGuard:
    """ヒーター表面の温度で切る（サーモスタットの代わり）。上限を超えたら、5℃下がるまで入れない"""

    def __init__(self):
        self.reader = UsbThermo(SURFACE_PORT).read if SURFACE_PORT else None
        self.hot = False

    def check(self):
        """(表面の温度 か None, 切る理由 か None)"""
        if not self.reader:
            return None, None
        t, _ = self.reader()
        if SURFACE_MAX <= 0:                # 表面では切らない（見るだけ）
            self.hot = False
            return t, None
        if t is None:
            return None, "表面の温度が読めない"
        if t >= SURFACE_MAX:
            self.hot = True
        elif t < SURFACE_MAX - 5:
            self.hot = False
        return t, ("表面が上限の温度を超えた" if self.hot else None)


def make_reader():
    """温度を読む関数を返す。返す値: (温度[℃] か None, いつの値か)"""
    if SENSOR == "usb":
        return UsbThermo().read
    return lambda: (read_temp(), time.time())


def read_temp():
    """SHT31 を読んで、温度[℃]を返す。読めないときは None（追加ライブラリなしで I2C を読む）"""
    for _ in range(3):              # 失敗したら3回までやり直す
        fd = None
        try:
            fd = os.open(f"/dev/i2c-{I2C_BUS}", os.O_RDWR)
            fcntl.ioctl(fd, 0x0703, SHT31_ADDR)     # 話す相手（I2C アドレス）を決める
            os.write(fd, bytes([0x24, 0x00]))       # 高精度で1回測る
            time.sleep(0.02)
            d = os.read(fd, 6)                      # [温度2バイト, CRC, 湿度2バイト, CRC]
            if len(d) == 6 and crc8(d[0:2]) == d[2]:
                return -45 + 175 * (d[0] << 8 | d[1]) / 65535
        except OSError:
            pass
        finally:
            if fd is not None:
                os.close(fd)
        time.sleep(0.2)
    return None


def decide(temp, is_on, on_since, rest_until, now_sec):
    """ヒーターを入れるか切るかを決める。返す値: (入れるなら True, 理由)"""
    if temp is None:
        return False, "温度が読めない"
    if temp >= MAX_TEMP:
        return False, "上限の温度を超えた"
    if now_sec < rest_until:
        return False, "休ませ中"
    if is_on and now_sec - on_since >= MAX_ON_MIN * 60:
        return False, "入りっぱなしの上限を超えた"
    if temp >= TARGET:
        return False, "設定温度に届いた"
    if temp < TARGET - BAND:
        return True, "設定温度より低い"
    return is_on, "そのまま"     # 幅の中は、今の状態のまま


def safety(temp, is_on, on_since, rest_until, now_sec):
    """必ず切るときは、その理由を返す（PID より優先）。問題なければ None"""
    if temp is None:
        return "温度が読めない"
    if temp >= MAX_TEMP:
        return "上限の温度を超えた"
    if now_sec < rest_until:
        return "休ませ中"
    if is_on and now_sec - on_since >= MAX_ON_MIN * 60:
        return "入りっぱなしの上限を超えた"
    return None


class PID:
    """設定温度との差から、ヒーターを入れる割合[%]（0〜100）を決める"""

    def __init__(self, kp, ti, td):
        self.kp, self.ti, self.td = kp, ti, td
        self.integral = 0.0         # I の分[%]
        self.last_temp = None
        self.d_filtered = 0.0       # 温度の上がり方[℃/秒]（ばらつきをならしたもの）

    def update(self, temp, dt):
        err = TARGET - temp                         # プラスなら足りない
        p = self.kp * err
        if self.last_temp is not None and dt > 0:
            slope = (temp - self.last_temp) / dt    # 設定温度を変えても跳ねないよう、温度の変化で見る
            self.d_filtered += (slope - self.d_filtered) * 0.3
        self.last_temp = temp
        d = -self.kp * self.td * self.d_filtered
        top = MAX_DUTY                              # 出せる強さの上限（強さ上限で止まっているなら、それ以上はためない）
        if self.ti > 0 and abs(err) <= I_BAND:      # I は設定温度の近くでだけためる（遠いうちにためると行き過ぎる）
            new_i = self.integral + self.kp * err * dt / self.ti
            raw = p + new_i + d
            # 出しきっているのにさらに足す（またはその逆）ことはしない（I がたまりすぎて行き過ぎるのを防ぐ）
            if not ((raw > top and err > 0) or (raw < 0 and err < 0)):
                self.integral = max(0.0, min(top, new_i))
        return max(0.0, min(top, p + self.integral + d))


def write_state(now, temp, on, reason, duty=None, recent=None, surface=None):
    """今の状態を heater.json に書く（置き換えで更新する）。recent は10秒ごとの表示（サイトの一覧用）"""
    with open(STATE_PATH + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"iso": now.astimezone().isoformat(timespec="seconds"), "on": on, "reason": reason,
                   "temp": temp, "target": TARGET, "band": BAND, "max": MAX_TEMP, "mode": MODE,
                   "duty": None if duty is None else round(duty, 1), "run": run_allowed(),
                   "max_duty": MAX_DUTY, "max_on_min": MAX_ON_MIN, "rest_min": REST_MIN, "kp": KP, "ti": TI, "td": TD,
                   "surface": None if surface is None else round(surface, 2),
                   "surface_max": SURFACE_MAX if SURFACE_PORT else None,     # 0 = 表面では切らない
                   "recent": list(recent or [])}, f, ensure_ascii=False)
    os.replace(STATE_PATH + ".tmp", STATE_PATH)


def test(seconds):
    """配線の確認: ヒーターを seconds 秒だけ入れて、切る"""
    heater = DigitalOutputDevice(HEATER_PIN, initial_value=False)
    try:
        print(f"ヒーターを {seconds:g} 秒だけ入れます（{HEATER_PIN}）。目を離さないでください", flush=True)
        heater.on()
        time.sleep(seconds)
    finally:
        heater.off()        # 何があっても必ず切る
        heater.close()
    print("切りました", flush=True)


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--test":
        test(min(float(sys.argv[2]), 60))   # 確認は60秒まで
        return
    if len(sys.argv) >= 2 and sys.argv[1] == "--read":
        reader = make_reader()              # 温度計が読めるかだけ確認する
        t = None
        for _ in range(15):                 # USB 温度計は約10秒ごとに届くので、15秒まで待つ
            t, _ = reader()
            if t is not None:
                break
            time.sleep(1)
        print("温度が読めません" if t is None else f"今の温度: {t:.1f}℃")
        return
    how = (f"PID（P {KP:g}・I {TI:g}秒・D {TD:g}秒・{PWM_HZ:g}Hz・強さ上限 {MAX_DUTY:g}%）" if MODE == "pid"
           else f"入り切り（幅 {BAND}℃）")
    print(f"ヒーター制御を始めました（設定 {TARGET}℃・{how}・上限 {MAX_TEMP}℃・{HEATER_PIN}・{sensor_name()}）", flush=True)
    if MODE == "pid":
        run_pid(HEATER_PIN)
    else:
        heater = DigitalOutputDevice(HEATER_PIN, initial_value=False)   # 最初は必ず OFF
        log = open_log()
        try:
            run_onoff(heater, log)
        finally:
            heater.off()            # 止まるときは必ず切る
            heater.close()
            log.close()


def sensor_name():
    return f"USB 温度計 {USB_PORT}" + (f"・表面 {SURFACE_PORT}（" + (f"{SURFACE_MAX:g}℃で切る）" if SURFACE_MAX > 0 else "見るだけ）") if SURFACE_PORT else "") if SENSOR == "usb" else f"SHT31 i2c-{I2C_BUS} {SHT31_ADDR:#x}"


def open_log():
    """1分ごとの記録ファイルを開く（新しいときは見出しを書く）"""
    log = Appender(LOG_PATH)
    if os.path.getsize(LOG_PATH) == 0:
        log.write(["日時", "温度(℃)", "ヒーター", "理由", "出力(%)", "表面(℃)"])
    return log


def run_pid(heater_pin):
    """PID で決めた強さ[%]で、ヒーターを細かく入り切り（PWM）する"""
    heater = PWMOutputDevice(heater_pin, initial_value=0, frequency=PWM_HZ)    # 最初は必ず OFF
    log = None
    reader = make_reader()
    pid = PID(KP, TI, TD)
    duty = 0.0
    last_sample = None
    last_print = 0.0
    recent = deque(maxlen=90)       # 10秒ごとの表示を15分ぶん（サイトの一覧用）
    guard = SurfaceGuard()
    full_since = rest_until = 0.0     # 100% で入れっぱなしになった時刻 / 休ませ終わる時刻
    last_reason = None
    last_min = None
    try:
        log = open_log()
        while True:
            now = datetime.now()
            now_sec = time.time()
            temp, sample = reader()
            load_settings()
            surf, surf_stop = guard.check()
            stop = "サイトで止めています" if not run_allowed() else (
                safety(temp, full_since > 0, full_since, rest_until, now_sec) or surf_stop)
            if stop == "入りっぱなしの上限を超えた":
                rest_until = now_sec + REST_MIN * 60
            if stop:
                heater.value = 0
                reason = stop
                last_sample = None                  # 戻ったら時間の数え直し
            else:
                if sample != last_sample:           # 新しい温度が届いたときだけ強さを決め直す（USB は約10秒ごと）
                    dt = INTERVAL if last_sample is None else min(sample - last_sample, 30)
                    last_sample = sample
                    duty = min(pid.update(temp, dt), MAX_DUTY)
                    if duty < 1:
                        duty = 0.0
                heater.value = duty / 100
                reason = "PID"
            if stop:
                duty = 0.0
            if now_sec - last_print >= 9.5:     # 10秒ごとに表示する（1秒ごとだと流れすぎる）
                last_print = now_sec
                p_part = None if temp is None else pid.kp * (TARGET - temp)
                recent.append({"t": int(now_sec * 1000), "temp": None if temp is None else round(temp, 2),
                               "duty": round(duty), "p": None if p_part is None else round(p_part),
                               "i": round(pid.integral), "reason": reason,
                               "surf": None if surf is None else round(surf, 1)})
                if not stop:
                    print(f"{now:%H:%M:%S}  温度 {temp:5.2f}℃  強さ {duty:3.0f}%"
                          f"  （P {p_part:+.0f} / I {pid.integral:+.0f}）", flush=True)
            if duty >= MAX_DUTY:                # 強さ上限のまま入れっぱなし
                full_since = full_since or now_sec
            else:
                full_since = 0.0
            if reason != last_reason:
                t = "--" if temp is None else f"{temp:.1f}"
                print(f"{now:%H:%M:%S}  {reason}（温度 {t}℃）", flush=True)
                last_reason = reason
            write_state(now, temp, duty > 0, reason, None if stop else duty, recent, surf)
            if now.minute != last_min:
                log.write([now.strftime("%Y-%m-%d %H:%M:%S"), "" if temp is None else f"{temp:.1f}",
                           "ON" if duty > 0 else "OFF", reason, "" if stop else f"{duty:.0f}",
                           "" if surf is None else f"{surf:.1f}"])
                last_min = now.minute
            time.sleep(INTERVAL)
    finally:
        heater.off()            # 止まるときは必ず切る
        heater.close()
        if log:
            log.close()


def run_onoff(heater, log):
    """設定温度で入れたり切ったりするだけ（前のやり方）"""
    reader = make_reader()
    guard = SurfaceGuard()
    on_since = rest_until = 0.0
    last_reason = None
    last_min = None
    while True:
        now = datetime.now()
        now_sec = time.time()
        load_settings()
        temp, _ = reader()
        on, reason = decide(temp, heater.value == 1, on_since, rest_until, now_sec)
        surf, surf_stop = guard.check()
        if surf_stop:
            on, reason = False, surf_stop
        if not run_allowed():
            on, reason = False, "サイトで止めています"
        if reason == "入りっぱなしの上限を超えた":
            rest_until = now_sec + REST_MIN * 60
        if on and heater.value != 1:
            heater.on()
            on_since = now_sec
        elif not on and heater.value == 1:
            heater.off()
        if reason != last_reason and reason != "そのまま":
            t = "--" if temp is None else f"{temp:.1f}"
            print(f"{now:%H:%M:%S}  {'ON ' if on else 'OFF'}  {reason}（温度 {t}℃）", flush=True)
            last_reason = reason
        write_state(now, temp, on, reason, surface=surf)
        if now.minute != last_min:
            log.write([now.strftime("%Y-%m-%d %H:%M:%S"), "" if temp is None else f"{temp:.1f}",
                       "ON" if on else "OFF", reason, ""])
            last_min = now.minute
        time.sleep(INTERVAL)


# このファイルを直接実行したときの入口
if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n止めました（ヒーターは切りました）", flush=True)
