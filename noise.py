import csv
import datetime
import subprocess
import numpy as np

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

print("測定中（終了は Ctrl + C）")
try:
    while True:
        data = rec.stdout.read(chunk)
        if not data:
            break
        x = np.frombuffer(data, dtype=np.int16) / 32768.0
        rms = np.sqrt(np.mean(x ** 2))
        db = 20 * np.log10(max(rms, 1e-10)) + OFFSET
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        print(f"{now}  {db:6.1f} dB")
        with open(LOG, "a", newline="") as f:
            csv.writer(f).writerow([now, round(db, 1)])
except KeyboardInterrupt:
    pass
finally:
    rec.terminate()
