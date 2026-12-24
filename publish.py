# 粉塵（dust_log.csv）・騒音（noise_log.csv）・ヒーター（heater_log.csv）の記録を、5分ごとに GitHub Pages へ送る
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
HEATER_LOG = os.path.expanduser("~/heater_log.csv")   # ヒーター制御の記録（1分ごと）
WORK = os.path.expanduser("~/raspi-sensor-pages")
INTERVAL = 300    # 何秒ごとに送るか
GRAPH_HOURS = 24  # グラフ用に送る時間（1分ごとにまとめる）
CSV_DAYS = 7      # CSVに入れる日数
FMT = "%Y-%m-%d %H:%M:%S"
DAYS_DIR = os.path.expanduser("~/sensor-days")  # 終わった日の1分ごとのデータ（日ごとのグラフ用、消さずに残す）
SIZES = ["0.5µm以下", "1.0µm以下", "2.5µm以下", "4.0µm以下", "10µm以下"]
SELF_MTIME = os.path.getmtime(os.path.abspath(__file__))
last_day_scan = None  # 終わった日のまとめを最後に確認した日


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
        return
    if os.path.getmtime(os.path.abspath(__file__)) != SELF_MTIME:
        print("publish.py が更新されたので、新しいプログラムで動かし直します", flush=True)
        sys.exit(0)  # systemd が自動で起動し直す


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


class Minutes:
    """1分ごとに値をまとめる（合計と個数だけ持つので、何日分でもメモリをあまり使わない）。"""

    def __init__(self):
        self.m = {}

    def _get(self, t):
        k = t.replace(second=0, microsecond=0)
        if k not in self.m:
            self.m[k] = {"d": [0.0] * 7, "dn": [0] * 7, "c": [0.0] * 5, "cn": 0,
                         "e": 0.0, "nmax": None, "nn": 0, "ht": 0.0, "hn": 0, "hd": 0.0, "hdn": 0, "hs": 0.0, "hsn": 0}
        return self.m[k]

    def add_dust(self, t, line):
        m = self._get(t)
        for i, v in enumerate(to_float(v) for v in (line[1:8] + [""] * 7)[:7]):
            if v is not None:
                m["d"][i] += v
                m["dn"][i] += 1
        nc = [to_float(v) for v in (line[8:13] + [""] * 5)[:5]]
        if all(v is not None for v in nc):
            for i, v in enumerate(nc):
                m["c"][i] += v
            m["cn"] += 1

    def add_noise(self, t, line):
        db = to_float(line[1]) if len(line) > 1 else None
        if db is None:
            return
        m = self._get(t)
        m["e"] += 10 ** (db / 10)  # 音のエネルギーで平均する（Leq）
        m["nn"] += 1
        m["nmax"] = db if m["nmax"] is None else max(m["nmax"], db)

    def add_heater(self, t, line):
        """ヒーター制御の記録（日時,温度,ヒーター,理由,出力%,表面）"""
        temp = to_float(line[1]) if len(line) > 1 else None
        if temp is None:
            return
        m = self._get(t)
        m["ht"] += temp
        m["hn"] += 1
        duty = to_float(line[4]) if len(line) > 4 else None
        if duty is None and len(line) > 2 and line[2] == "OFF":
            duty = 0.0      # 安全のために切っていたとき（出力の欄が空）
        if duty is not None:
            m["hd"] += duty
            m["hdn"] += 1
        surf = to_float(line[5]) if len(line) > 5 else None
        if surf is not None:
            m["hs"] += surf
            m["hsn"] += 1

    def heater(self, k):
        """[温度, 強さ%, 表面]。記録がなければ None"""
        m = self.m[k]
        if not m["hn"]:
            return None
        return [round(m["ht"] / m["hn"], 2), round(m["hd"] / m["hdn"]) if m["hdn"] else None,
                round(m["hs"] / m["hsn"], 1) if m["hsn"] else None]

    def keys(self):
        return sorted(self.m)

    def count(self, k):
        """空気1Lあたりの個数（個/cm³ × 1000）。"""
        m = self.m[k]
        return [round(x / m["cn"] * 1000) for x in m["c"]] if m["cn"] else None

    def noise(self, k):
        m = self.m[k]
        if not m["nn"]:
            return None
        return [round(10 * math.log10(m["e"] / m["nn"]), 1), round(m["nmax"], 1)]

    def row(self, k):
        m = self.m[k]
        avg = [round(m["d"][i] / m["dn"][i], 1) if m["dn"][i] else None for i in range(7)]
        sps = avg[0:4] if any(v is not None for v in avg[0:4]) else None
        hm = avg[4:7] if any(v is not None for v in avg[4:7]) else None
        return {"t": int(k.timestamp() * 1000), "sps": sps, "hm": hm,
                "noise": self.noise(k), "count": self.count(k), "heater": self.heater(k)}

    def blocks(self, keys):
        """10分ごとに、1分ごとの個数を合計する（まだ10分たっていない区切りは集計中）。"""
        groups = {}
        for k in keys:
            c = self.count(k)
            if c:
                groups.setdefault(k.replace(minute=k.minute - k.minute % 10), []).append(c)
        out = []
        for b in sorted(groups):
            cs = groups[b]
            total = [sum(x) for x in zip(*cs)]
            out.append({"t": int(b.timestamp() * 1000), "n": len(cs), "sum": total,
                        "avg": [round(x / len(cs)) for x in total]})
        return out


def iter_log(path):
    """記録ファイルを最初から1行ずつ読む（終わった日のまとめ用）。"""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        for raw in f:
            try:
                line = next(csv.reader([raw.replace("\x00", "")]))
                yield datetime.datetime.strptime(line[0], FMT), line
            except (ValueError, IndexError, StopIteration, csv.Error):
                continue


def write_atomic(path, write):
    """途中で電源が切れても壊れたファイルが残らないように、一時ファイルに書いてから置き換える。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8-sig" if path.endswith(".csv") else "utf-8",
              newline="") as f:
        write(f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def write_day(folder, day, mins, keys):
    """1日分の1分ごとのデータを JSON（グラフ用）と CSV に書く。"""
    rows = [mins.row(k) for k in keys]
    data = {"date": day, "rows": rows, "blocks": mins.blocks(keys)}
    write_atomic(os.path.join(folder, day + ".csv"), lambda f: write_day_csv(f, rows))
    write_atomic(os.path.join(folder, day + ".json"), lambda f: json.dump(data, f))


def write_day_csv(f, rows):
    w = csv.writer(f)
    w.writerow(["日時", "SPS30_PM1.0", "SPS30_PM2.5", "SPS30_PM4.0", "SPS30_PM10",
                "HM3301_PM1.0", "HM3301_PM2.5", "HM3301_PM10"]
               + [f"個数_{x}(個/L)" for x in SIZES] + ["騒音_1分平均(dB)", "騒音_1分最大(dB)",
                                                         "ヒーター_温度(℃)", "ヒーター_強さ(%)", "ヒーター_表面(℃)"])
    for r in rows:
        t = datetime.datetime.fromtimestamp(r["t"] / 1000).strftime("%Y-%m-%d %H:%M")
        w.writerow([t] + (r["sps"] or [""] * 4) + (r["hm"] or [""] * 3)
                   + (r["count"] or [""] * 5) + (r["noise"] or [""] * 2)
                   + [("" if v is None else v) for v in ((r.get("heater") or []) + [None] * 3)[:3]])


def update_days():
    """終わった日（昨日以前）で、まだまとめていない日を記録ファイルから作る。1日1回だけ全体を読む。"""
    global last_day_scan
    today = datetime.date.today()
    if last_day_scan == today:
        return
    os.makedirs(DAYS_DIR, exist_ok=True)
    have = {f[:10] for f in os.listdir(DAYS_DIR) if f.endswith(".json")}
    mins = Minutes()
    for path, add in ((DUST_LOG, mins.add_dust), (NOISE_LOG, mins.add_noise), (HEATER_LOG, mins.add_heater)):
        for t, line in iter_log(path):
            if t.date() < today and t.strftime("%Y-%m-%d") not in have:
                add(t, line)
    by_day = {}
    for k in mins.keys():
        by_day.setdefault(k.strftime("%Y-%m-%d"), []).append(k)
    for day, keys in by_day.items():
        write_day(DAYS_DIR, day, mins, keys)
        print(day, "の日ごとのデータを作りました", flush=True)
    last_day_scan = today


def build():
    now = datetime.datetime.now()
    graph_from = now - datetime.timedelta(hours=GRAPH_HOURS)
    csv_from = now - datetime.timedelta(days=CSV_DAYS)

    dust_header, dust = read_recent(DUST_LOG, 15_000_000)
    _, noise = read_recent(NOISE_LOG, 25_000_000)
    mins = Minutes()
    dust_raw = []
    for t, line in dust:
        if t >= csv_from:
            dust_raw.append(line)
            mins.add_dust(t, line)
    for t, line in noise:
        if t >= csv_from:
            mins.add_noise(t, line)
    _, heater = read_recent(HEATER_LOG, 2_000_000)
    for t, line in heater:
        if t >= csv_from:
            mins.add_heater(t, line)
    keys = mins.keys()
    block_rows = mins.blocks(keys)

    with open(os.path.join(WORK, "data.json"), "w", encoding="utf-8") as f:
        json.dump({"updated": int(now.timestamp() * 1000),
                   "rows": [mins.row(k) for k in keys if k >= graph_from],
                   "blocks": [b for b in block_rows if b["t"] >= graph_from.timestamp() * 1000]}, f)
    with open(os.path.join(WORK, "data.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(dust_header or ["日時"])
        w.writerows(dust_raw)
    with open(os.path.join(WORK, "noise.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["日時", "騒音_1分平均(dB)", "騒音_1分最大(dB)"])
        w.writerows([[k.strftime("%Y-%m-%d %H:%M")] + mins.noise(k) for k in keys if mins.noise(k)])
    with open(os.path.join(WORK, "heater.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["日時", "ヒーター_温度(℃)", "ヒーター_強さ(%)", "ヒーター_表面(℃)"])
        w.writerows([[k.strftime("%Y-%m-%d %H:%M")] + ["" if v is None else v for v in mins.heater(k)]
                     for k in keys if mins.heater(k)])
    with open(os.path.join(WORK, "count_1min.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["日時"] + [f"{x}(個/L)" for x in SIZES])
        w.writerows([[k.strftime("%Y-%m-%d %H:%M")] + mins.count(k) for k in keys if mins.count(k)])
    with open(os.path.join(WORK, "count_10min.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["開始時刻", "集計した分数"] + [f"合計_{x}" for x in SIZES]
                   + [f"平均_{x}(個/L)" for x in SIZES])
        for b in block_rows:
            t = datetime.datetime.fromtimestamp(b["t"] / 1000).strftime("%Y-%m-%d %H:%M")
            w.writerow([t, b["n"]] + b["sum"] + b["avg"])

    # 日ごとのデータ（終わった日は ~/sensor-days から、今日の分は毎回作る）
    update_days()
    out = os.path.join(WORK, "days")
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(DAYS_DIR, out, ignore=shutil.ignore_patterns("*.tmp"))
    today = now.strftime("%Y-%m-%d")
    today_keys = [k for k in keys if k.strftime("%Y-%m-%d") == today]
    if today_keys:
        write_day(out, today, mins, today_keys)
    days = sorted({f[:10] for f in os.listdir(out) if f.endswith(".json") and f != "index.json"})
    with open(os.path.join(out, "index.json"), "w", encoding="utf-8") as f:
        json.dump(days, f)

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
