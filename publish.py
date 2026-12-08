# 粉塵（dust_log.csv）と騒音（noise_log.csv）の記録を、5分ごとに GitHub Pages へ送る
# 送り先：omoti12/raspi-sensor の gh-pages ブランチ
# 表示：https://omoti12.github.io/raspi-sensor/
# 準備：gh auth login でログイン済みであること（README の手順を参照）
# gh-pages は毎回1つのコミットに上書きするので、履歴は増えない。
import csv
import datetime
import io
import json
import math
import os
import shutil
import subprocess
import sys
import time

REPO_URL = "https://github.com/omoti12/raspi-sensor.git"
HERE = os.path.dirname(os.path.abspath(__file__))
DUST_LOG = os.path.expanduser("~/dust_log.csv")
NOISE_LOG = os.path.expanduser("~/noise_log.csv")
WORK = os.path.expanduser("~/raspi-sensor-pages")
INTERVAL = 300    # 何秒ごとに送るか
GRAPH_HOURS = 24  # グラフ用に送る時間（1分ごとにまとめる）
CSV_DAYS = 7      # CSVに入れる日数
FMT = "%Y-%m-%d %H:%M:%S"


def git(*args):
    return subprocess.run(["git", "-C", WORK, *args],
                          check=True, capture_output=True, text=True)


def git_ok(path):
    """そのフォルダの git が正常に使えるか。"""
    if not os.path.isdir(os.path.join(path, ".git")):
        return False
    r = subprocess.run(["git", "-C", path, "status", "--porcelain"],
                       capture_output=True, timeout=60)
    return r.returncode == 0


def reset_work():
    """送信用の作業フォルダを消して作り直す（中身は毎回作り直すので消しても問題ない）。"""
    print("送信用の作業フォルダが壊れているため、作り直します", flush=True)
    shutil.rmtree(WORK, ignore_errors=True)
    setup()


def setup():
    if os.path.isdir(os.path.join(WORK, ".git")):
        if git_ok(WORK):
            return
        shutil.rmtree(WORK, ignore_errors=True)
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


def read_recent(path, max_bytes):
    """記録ファイルの末尾だけを読む（ファイルが大きくなっても遅くならないように）。
    (1行目の見出し, [(時刻, 行), ...]) を返す。"""
    if not os.path.exists(path):
        return None, []
    with open(path, "rb") as f:
        first = f.readline().decode("utf-8-sig", "replace")
        size = os.path.getsize(path)
        f.seek(max(0, size - max_bytes))
        if f.tell() > 0:
            f.readline()  # 途中から読んだ最初の行は捨てる
        text = f.read().decode("utf-8", "replace").replace("\x00", "")
    header = next(csv.reader([first.replace("\x00", "")]), None)
    rows = []
    for line in csv.reader(io.StringIO(text)):
        try:
            rows.append((datetime.datetime.strptime(line[0], FMT), line))
        except (ValueError, IndexError):
            continue
    try:  # 見出しが無いファイル（noise_log.csv）は1行目もデータ
        datetime.datetime.strptime(header[0], FMT)
        header = None
    except (ValueError, IndexError, TypeError):
        pass
    return header, rows


def mean(values):
    v = [x for x in values if x is not None]
    return round(sum(v) / len(v), 1) if v else None


def update_repo():
    """ラズパイ上の raspi-sensor を最新にする（ページの変更が自動で反映される）。
    git が壊れていたら、取り直して入れ替える。"""
    try:
        if not git_ok(HERE):
            repair_repo()
            return
        subprocess.run(["git", "-C", HERE, "pull", "-q", "--ff-only"],
                       capture_output=True, timeout=60)
    except Exception as e:
        print("更新の確認でエラー：", e, flush=True)


def repair_repo():
    """壊れた ~/raspi-sensor を GitHub から取り直して入れ替える。
    壊れた方は ~/raspi-sensor.broken に残す（前回の分は消す）。"""
    print("raspi-sensor の git が壊れているため、GitHub から取り直します", flush=True)
    new, old = HERE + ".new", HERE + ".broken"
    shutil.rmtree(new, ignore_errors=True)
    r = subprocess.run(["git", "clone", "-q", REPO_URL, new],
                       capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        print("取り直しに失敗しました（次回また試します）：", r.stderr.strip(), flush=True)
        shutil.rmtree(new, ignore_errors=True)
        return
    shutil.rmtree(old, ignore_errors=True)
    os.rename(HERE, old)
    os.rename(new, HERE)
    print("取り直しました。新しいプログラムで動かし直します", flush=True)
    sys.exit(0)  # systemd が自動で起動し直す


def build():
    now = datetime.datetime.now()
    graph_from = now - datetime.timedelta(hours=GRAPH_HOURS)
    csv_from = now - datetime.timedelta(days=CSV_DAYS)
    minutes = {}

    # 粉塵：1分ごとの平均
    dust_header, dust = read_recent(DUST_LOG, 15_000_000)
    dust_raw = []
    count_min = {}  # 1分ごとの個数（SPS30）
    for t, line in dust:
        if t >= csv_from:
            dust_raw.append(line)
            nc = [to_float(v) for v in (line[8:13] + [""] * 5)[:5]]
            if all(v is not None for v in nc):
                count_min.setdefault(t.replace(second=0), []).append(nc)
        if t >= graph_from:
            vals = [to_float(v) for v in (line[1:8] + [""] * 7)[:7]]
            minutes.setdefault(t.replace(second=0), {"d": [], "n": []})["d"].append(vals)

    # 個数：1分ごとの平均を「空気1Lあたりの個数」にする（個/cm³ × 1000）
    counts = {}
    for t in sorted(count_min):
        counts[t] = [round(sum(c) / len(c) * 1000) for c in zip(*count_min[t])]
        if t >= graph_from:
            minutes.setdefault(t, {"d": [], "n": []})["c"] = counts[t]
    # 10分ごとに、1分ごとの値を合計する（まだ10分たっていない区切りは集計中）
    blocks = {}
    for t, c in counts.items():
        b = t.replace(minute=t.minute - t.minute % 10)
        blocks.setdefault(b, []).append(c)
    block_rows = []
    for b in sorted(blocks):
        cs = blocks[b]
        total = [sum(x) for x in zip(*cs)]
        block_rows.append({"t": int(b.timestamp() * 1000), "n": len(cs), "sum": total,
                           "avg": [round(x / len(cs)) for x in total]})

    # 騒音：1分ごとの平均（音のエネルギーで平均＝Leq）と最大
    _, noise = read_recent(NOISE_LOG, 25_000_000)
    noise_min = {}
    for t, line in noise:
        db = to_float(line[1]) if len(line) > 1 else None
        if db is None or t < csv_from:
            continue
        noise_min.setdefault(t.replace(second=0), []).append(db)
    noise_rows = []
    for t in sorted(noise_min):
        v = noise_min[t]
        leq = round(10 * math.log10(sum(10 ** (x / 10) for x in v) / len(v)), 1)
        noise_rows.append((t, leq, round(max(v), 1)))
        if t >= graph_from:
            minutes.setdefault(t, {"d": [], "n": []})["n"] = [leq, round(max(v), 1)]

    rows = []
    for t in sorted(minutes):
        m = minutes[t]
        sps = hm = None
        if m["d"]:
            avg = [mean(c) for c in zip(*m["d"])]
            sps = avg[0:4] if any(v is not None for v in avg[0:4]) else None
            hm = avg[4:7] if any(v is not None for v in avg[4:7]) else None
        rows.append({"t": int(t.timestamp() * 1000), "sps": sps, "hm": hm,
                     "noise": m["n"] or None, "count": m.get("c")})

    with open(os.path.join(WORK, "data.json"), "w", encoding="utf-8") as f:
        json.dump({"updated": int(now.timestamp() * 1000), "rows": rows,
                   "blocks": [b for b in block_rows if b["t"] >= graph_from.timestamp() * 1000]}, f)
    with open(os.path.join(WORK, "data.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(dust_header or ["日時"])
        w.writerows(dust_raw)
    with open(os.path.join(WORK, "noise.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["日時", "騒音_1分平均(dB)", "騒音_1分最大(dB)"])
        w.writerows([[t.strftime("%Y-%m-%d %H:%M"), a, b] for t, a, b in noise_rows])
    sizes = ["0.5µm以下", "1.0µm以下", "2.5µm以下", "4.0µm以下", "10µm以下"]
    with open(os.path.join(WORK, "count_1min.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["日時"] + [f"{x}(個/L)" for x in sizes])
        w.writerows([[t.strftime("%Y-%m-%d %H:%M")] + c for t, c in counts.items()])
    with open(os.path.join(WORK, "count_10min.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["開始時刻", "集計した分数"] + [f"合計_{x}" for x in sizes]
                   + [f"平均_{x}(個/L)" for x in sizes])
        for b in block_rows:
            t = datetime.datetime.fromtimestamp(b["t"] / 1000).strftime("%Y-%m-%d %H:%M")
            w.writerow([t, b["n"]] + b["sum"] + b["avg"])
    shutil.copy(os.path.join(HERE, "docs", "index.html"), os.path.join(WORK, "index.html"))
    open(os.path.join(WORK, ".nojekyll"), "w").close()


def push():
    try:
        commit()
    except subprocess.CalledProcessError:
        reset_work()
        build()
        commit()
    git("push", "-q", "-f", "origin", "gh-pages")


def commit():
    git("add", "-A")
    has_commit = subprocess.run(["git", "-C", WORK, "rev-parse", "HEAD"],
                                capture_output=True).returncode == 0
    msg = "測定データ " + datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    if has_commit:
        git("commit", "-q", "--amend", "-m", msg)
    else:
        git("commit", "-q", "-m", msg)


if __name__ == "__main__":
    setup()
    print("5分ごとに GitHub Pages へ送ります（終了は Ctrl + C）", flush=True)
    while True:
        try:
            if os.path.exists(DUST_LOG) or os.path.exists(NOISE_LOG):
                update_repo()
                if not git_ok(WORK):
                    reset_work()
                build()
                push()
                print(datetime.datetime.now().strftime("%H:%M"), "送信しました", flush=True)
            else:
                print("記録ファイルがまだありません（dust_web.py / noise.py を先に動かしてください）", flush=True)
        except subprocess.CalledProcessError as e:
            print("送信エラー：", (e.stderr or "").strip(), flush=True)
        except Exception as e:
            print("エラー：", e, flush=True)
        time.sleep(INTERVAL)
