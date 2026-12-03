# dust_web.py が記録した dust_log.csv を、5分ごとに GitHub Pages へ送る
# 送り先：omoti12/raspi-sensor の gh-pages ブランチ
# 表示：https://omoti12.github.io/raspi-sensor/
# 準備：gh auth login でログイン済みであること（README の手順を参照）
# gh-pages は毎回1つのコミットに上書きするので、履歴は増えない。
import csv
import datetime
import json
import os
import shutil
import subprocess
import time

REPO_URL = "https://github.com/omoti12/raspi-sensor.git"
HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.expanduser("~/dust_log.csv")
WORK = os.path.expanduser("~/raspi-sensor-pages")
INTERVAL = 300   # 何秒ごとに送るか
GRAPH_HOURS = 24  # グラフ用に送る時間（1分平均）
CSV_DAYS = 7      # CSVに入れる日数（5秒ごとの生データ）


def git(*args):
    return subprocess.run(["git", "-C", WORK, *args],
                          check=True, capture_output=True, text=True)


def setup():
    if os.path.isdir(os.path.join(WORK, ".git")):
        return
    os.makedirs(WORK, exist_ok=True)
    git("init", "-q", "-b", "gh-pages")
    git("remote", "add", "origin", REPO_URL)
    git("config", "user.name", "raspi-sensor")
    git("config", "user.email", "raspi-sensor@users.noreply.github.com")


def to_float(s):
    try:
        return float(s)
    except ValueError:
        return None


def build():
    now = datetime.datetime.now()
    graph_from = now - datetime.timedelta(hours=GRAPH_HOURS)
    csv_from = now - datetime.timedelta(days=CSV_DAYS)
    header, raw, minutes = None, [], {}
    with open(LOG, encoding="utf-8-sig", newline="") as f:
        for line in csv.reader(f):
            if header is None:
                header = line
                continue
            try:
                t = datetime.datetime.strptime(line[0], "%Y-%m-%d %H:%M:%S")
            except (ValueError, IndexError):
                continue
            if t >= csv_from:
                raw.append(line)
            if t >= graph_from:
                vals = [to_float(v) for v in (line[1:8] + [""] * 7)[:7]]
                minutes.setdefault(t.replace(second=0), []).append(vals)

    rows = []
    for t in sorted(minutes):
        cols = list(zip(*minutes[t]))
        avg = []
        for c in cols:
            v = [x for x in c if x is not None]
            avg.append(round(sum(v) / len(v), 1) if v else None)
        sps = avg[0:4] if any(v is not None for v in avg[0:4]) else None
        hm = avg[4:7] if any(v is not None for v in avg[4:7]) else None
        rows.append({"t": int(t.timestamp() * 1000), "sps": sps, "hm": hm})

    with open(os.path.join(WORK, "data.json"), "w", encoding="utf-8") as f:
        json.dump({"updated": int(now.timestamp() * 1000), "rows": rows}, f)
    with open(os.path.join(WORK, "data.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(header or [])
        w.writerows(raw)
    shutil.copy(os.path.join(HERE, "docs", "index.html"), os.path.join(WORK, "index.html"))
    open(os.path.join(WORK, ".nojekyll"), "w").close()


def push():
    git("add", "-A")
    has_commit = subprocess.run(["git", "-C", WORK, "rev-parse", "HEAD"],
                                capture_output=True).returncode == 0
    msg = "測定データ " + datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    if has_commit:
        git("commit", "-q", "--amend", "-m", msg)
    else:
        git("commit", "-q", "-m", msg)
    git("push", "-q", "-f", "origin", "gh-pages")


if __name__ == "__main__":
    setup()
    print("5分ごとに GitHub Pages へ送ります（終了は Ctrl + C）", flush=True)
    while True:
        try:
            if os.path.exists(LOG):
                build()
                push()
                print(datetime.datetime.now().strftime("%H:%M"), "送信しました", flush=True)
            else:
                print("dust_log.csv がまだありません（dust_web.py を先に動かしてください）", flush=True)
        except subprocess.CalledProcessError as e:
            print("送信エラー：", (e.stderr or "").strip(), flush=True)
        except Exception as e:
            print("エラー：", e, flush=True)
        time.sleep(INTERVAL)
