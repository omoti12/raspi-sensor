# Sensirion SPS30（USB評価キット SEK-SPS30）を読み取って表示・記録する
# 必要なもの：sudo apt install -y python3-serial
# 単体で実行すると、端末に表示して sps30_log.csv に記録する。
# dust_web.py からは SPS30 クラスとして読み込んで使う。
import csv
import datetime
import glob
import os
import struct
import time

import serial

PORT = "/dev/ttyUSB0"
LOG = "/home/sanngouki/sps30_log.csv"
INTERVAL = 5  # 何秒ごとに記録するか


def _checksum(body):
    return (~sum(body)) & 0xFF


def _stuff(data):
    out = bytearray()
    for b in data:
        if b in (0x7E, 0x7D, 0x11, 0x13):
            out += bytes([0x7D, b ^ 0x20])
        else:
            out.append(b)
    return out


def _unstuff(data):
    out, i = bytearray(), 0
    while i < len(data):
        if data[i] == 0x7D and i + 1 < len(data):
            out.append(data[i + 1] ^ 0x20)
            i += 2
        else:
            out.append(data[i])
            i += 1
    return out


def find_port():
    """SPS30 のシリアルポートを探す（抜き差しで ttyUSB1 などに変わっても見つける）。
    ほかの USB 機器（ヒーター用の温度計 CH340 など）を開いてしまわないよう、Sensirion のケーブルだけを選ぶ。"""
    ports = sorted(glob.glob("/dev/serial/by-id/*Sensirion*"))
    if not ports:
        raise FileNotFoundError("SPS30 が見つかりません（USBを確認してください）")
    return ports[0]


class SPS30:
    """SHDLC（シリアル）で SPS30 とやりとりする。"""

    def __init__(self, port=None):
        self.ser = serial.Serial(port or find_port(), 115200, timeout=2)

    def _cmd(self, cmd, data=b""):
        body = bytes([0x00, cmd, len(data)]) + data
        self.ser.reset_input_buffer()
        self.ser.write(b"\x7e" + _stuff(body + bytes([_checksum(body)])) + b"\x7e")
        self.ser.read_until(b"\x7e")
        resp = _unstuff(self.ser.read_until(b"\x7e")[:-1])
        if len(resp) < 5 or resp[2] != 0:
            raise RuntimeError(f"SPS30からエラー応答: {resp.hex()}")
        return bytes(resp[4:4 + resp[3]])

    def start(self):
        try:
            self._cmd(0x01)  # 前回の測定が残っていたら止める
        except RuntimeError:
            pass
        self._cmd(0x00, bytes([0x01, 0x03]))  # 測定開始（float形式）

    def read_all(self):
        """10個の値を返す。新しい値がなければ None。
        [0:4] 重さ PM1.0, PM2.5, PM4.0, PM10（μg/m³）
        [4:9] 個数 NC0.5, NC1.0, NC2.5, NC4.0, NC10（個/cm³、0.3µm〜その大きさまでの粒の数）
        [9]   代表的な粒の大きさ（µm）"""
        d = self._cmd(0x03)
        if len(d) != 40:
            return None
        return struct.unpack(">10f", d)

    def read(self):
        """(PM1.0, PM2.5, PM4.0, PM10) を μg/m³ で返す。新しい値がなければ None。"""
        v = self.read_all()
        return v[:4] if v else None

    def stop(self):
        try:
            self._cmd(0x01)
        except Exception:
            pass

    def close(self):
        self.stop()
        try:
            self.ser.close()
        except Exception:
            pass


if __name__ == "__main__":
    sensor = SPS30()
    sensor.start()
    print("測定開始（終了は Ctrl + C）")
    time.sleep(3)
    if not os.path.exists(LOG):
        with open(LOG, "w", newline="") as f:
            csv.writer(f).writerow(["日時", "PM1.0", "PM2.5", "PM4.0", "PM10"])
    try:
        while True:
            v = sensor.read()
            if v:
                now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                print(f"{now}  PM1.0 {v[0]:6.1f}  PM2.5 {v[1]:6.1f}  "
                      f"PM4.0 {v[2]:6.1f}  PM10 {v[3]:6.1f}  µg/m3")
                with open(LOG, "a", newline="") as f:
                    csv.writer(f).writerow([now] + [round(x, 1) for x in v])
            time.sleep(INTERVAL)
    except KeyboardInterrupt:
        pass
    finally:
        sensor.close()
