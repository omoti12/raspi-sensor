# 騒音測定（USBマイク）。1秒ごとの音量を noise_log.csv に記録する。
# マイクを抜くと終了し、systemd が10秒後に起動し直す（挿し直せばまた測り始める）。
import datetime
import os
import subprocess
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from safelog import Appender  # noqa: E402

DEVICE = "plughw:CARD=Device,DEV=0"   # USBマイク
RATE = 48000
INTERVAL = 1.0          # 何秒ごとに測るか
OFFSET = 90.0            # 騒音計との差（補正値）
LOG = "/home/sanngouki/noise_log.csv"

chunk = int(RATE * INTERVAL) * 2  # 16bit = 2バイト
rec = subprocess.Popen(
    ["arecord", "-q", "-D", DEVICE, "-f", "S16_LE",
     "-r", str(RATE), "-c", "1", "-t", "raw"],
    stdout=subprocess.PIPE)

log = Appender(LOG, sync_every=10)  # 10秒ごとにディスクへ確実に書き込む
print("測定中（終了は Ctrl + C）", flush=True)
try:
    while True:
        data = rec.stdout.read(chunk)
        if not data:
            break
        x = np.frombuffer(data, dtype=np.int16) / 32768.0
        rms = np.sqrt(np.mean(x ** 2))
        db = 20 * np.log10(max(rms, 1e-10)) + OFFSET
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        print(f"{now}  {db:6.1f} dB", flush=True)
        log.write([now, round(db, 1)])
except KeyboardInterrupt:
    pass
finally:
    rec.terminate()
    log.close()
