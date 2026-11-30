# Grove HM3301（PM2.5センサー）を読み取って表示・記録する
# 追加ライブラリ不要（標準ライブラリだけで I2C を読む）
import csv
import datetime
import fcntl
import os
import time

ADDR = 0x40             # HM3301 の I2C アドレス
BUS = "/dev/i2c-1"
INTERVAL = 2.0          # 何秒ごとに測るか
LOG = "/home/sanngouki/pm25_log.csv"
I2C_SLAVE = 0x0703

fd = os.open(BUS, os.O_RDWR)
fcntl.ioctl(fd, I2C_SLAVE, ADDR)
os.write(fd, bytes([0x88]))   # I2C モードを有効にするコマンド
time.sleep(0.1)

def u16(d, i):
    return d[i] << 8 | d[i + 1]

print("測定中（終了は Ctrl + C）※電源を入れてから30秒ほどは値が安定しません")
try:
    while True:
        d = os.read(fd, 29)
        if (sum(d[:28]) & 0xFF) != d[28]:
            print("読み取りエラー（チェックサム不一致）")
            time.sleep(INTERVAL)
            continue
        # 大気環境での値（μg/m³）
        pm1, pm25, pm10 = u16(d, 10), u16(d, 12), u16(d, 14)
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        print(f"{now}  PM1.0 {pm1:4d}  PM2.5 {pm25:4d}  PM10 {pm10:4d}  μg/m³")
        with open(LOG, "a", newline="") as f:
            csv.writer(f).writerow([now, pm1, pm25, pm10])
        time.sleep(INTERVAL)
except KeyboardInterrupt:
    pass
finally:
    os.close(fd)
