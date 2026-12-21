#!/usr/bin/env python3
"""ヒーター制御: SHT31 の温度を見て、ヒーター（SSR）を入れたり切ったりする。"""
# ============================================================
# このプログラムの役割
#   5秒ごとに SHT31（Grove、I2C 0x44）の温度を読み、
#     温度が「設定温度 − 幅」より低い → ヒーターを入れる
#     温度が「設定温度」以上            → ヒーターを切る
#   （そのあいだは今の状態のまま。入り切りをくり返しすぎないため）
#
# 安全のため、次のときは必ず切る（ふだんの入り切りより優先）
#   ・温度が読めない（SHT31 が外れた・故障）
#   ・温度が上限（HEATER_MAX）以上
#   ・入りっぱなしが上限の時間（HEATER_MAX_ON_MIN）を超えた → 温まらない＝どこかおかしい。休ませる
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
import time
from datetime import datetime

from gpiozero import DigitalOutputDevice

from safelog import Appender

# ---- 設定値（systemd の Environment= で変えられる）----
HEATER_PIN = os.environ.get("HEATER_PIN", "BOARD16")        # ヒーターの合図を出すピン（16番ピン = GPIO23）
SHT31_ADDR = int(os.environ.get("HEATER_SHT31_ADDR", "0x44"), 0)    # SHT31 の I2C アドレス（Grove は 0x44）
I2C_BUS = os.environ.get("HEATER_I2C_BUS", "3")             # SHT31 をつなぐ I2C（3 = 29番・31番ピンに作った専用の I2C）
TARGET = float(os.environ.get("HEATER_TARGET", "40"))       # 設定温度[℃]。これ以上になったら切る
BAND = float(os.environ.get("HEATER_BAND", "1"))            # 幅[℃]。設定温度 − 幅 より低くなったら入れる
MAX_TEMP = float(os.environ.get("HEATER_MAX", "45"))        # 上限[℃]。これ以上なら必ず切る
MAX_ON_MIN = float(os.environ.get("HEATER_MAX_ON_MIN", "30"))   # 入りっぱなしの上限[分]
REST_MIN = float(os.environ.get("HEATER_REST_MIN", "10"))   # 入りっぱなしの上限を超えたら、休ませる時間[分]
INTERVAL = 5                                                # 確かめる間隔[秒]
LOG_PATH = os.path.expanduser(os.environ.get("HEATER_LOG", "~/heater_log.csv"))   # 1分ごとの記録
STATE_PATH = "/dev/shm/heater.json"                         # 今の状態（ほかのプログラムが見る用）


def crc8(data):
    # SHT31 のデータが壊れていないか確かめる計算（初期値0xFF、多項式0x31）
    crc = 0xFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x31) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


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


def write_state(now, temp, on, reason):
    """今の状態を heater.json に書く（置き換えで更新する）"""
    with open(STATE_PATH + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"iso": now.astimezone().isoformat(timespec="seconds"), "on": on, "reason": reason,
                   "temp": temp, "target": TARGET, "band": BAND, "max": MAX_TEMP}, f, ensure_ascii=False)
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
        t = read_temp()                     # SHT31 が読めるかだけ確認する
        print("温度が読めません" if t is None else f"今の温度: {t:.1f}℃")
        return
    heater = DigitalOutputDevice(HEATER_PIN, initial_value=False)   # 最初は必ず OFF
    print(f"ヒーター制御を始めました（設定 {TARGET}℃・幅 {BAND}℃・上限 {MAX_TEMP}℃・{HEATER_PIN}・SHT31 i2c-{I2C_BUS} {SHT31_ADDR:#x}）", flush=True)
    log = Appender(LOG_PATH)
    if os.path.getsize(LOG_PATH) == 0:
        log.write(["日時", "温度(℃)", "ヒーター", "理由"])
    on_since = rest_until = 0.0
    last_reason = None
    last_min = None
    try:
        while True:
            now = datetime.now()
            now_sec = time.time()
            temp = read_temp()
            on, reason = decide(temp, heater.value == 1, on_since, rest_until, now_sec)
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
            write_state(now, temp, on, reason)
            if now.minute != last_min:
                log.write([now.strftime("%Y-%m-%d %H:%M:%S"), "" if temp is None else f"{temp:.1f}",
                           "ON" if on else "OFF", reason])
                last_min = now.minute
            time.sleep(INTERVAL)
    finally:
        heater.off()            # 止まるときは必ず切る
        heater.close()
        log.close()


# このファイルを直接実行したときの入口
if __name__ == "__main__":
    main()
