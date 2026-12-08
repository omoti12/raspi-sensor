# 記録ファイル（CSV）を、急な電源断や抜き差しで壊れにくく書くための共通処理
import csv
import os


def repair_tail(path):
    """電源断などで壊れたファイルの末尾を直す。
    ・末尾に残った NUL 文字（0x00）を取り除く
    ・最後の行が途中で切れていたら改行を足して、次の行がくっつかないようにする"""
    if not os.path.exists(path):
        return
    with open(path, "rb+") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        if size == 0:
            return
        back = min(size, 65536)
        f.seek(size - back)
        tail = f.read()
        stripped = tail.rstrip(b"\x00")
        if len(stripped) != len(tail):
            f.truncate(size - back + len(stripped))
            print(f"{os.path.basename(path)}：末尾の壊れた部分を取り除きました", flush=True)
        if stripped and not stripped.endswith(b"\n"):
            f.seek(0, os.SEEK_END)
            f.write(b"\r\n")
        f.flush()
        os.fsync(f.fileno())


class Appender:
    """1行ずつ追記する。sync_every 行ごとにディスクへ確実に書き込む（fsync）。"""

    def __init__(self, path, sync_every=1):
        repair_tail(path)
        self.path = path
        self.sync_every = sync_every
        self.count = 0
        self.f = open(path, "a", newline="", encoding="utf-8")

    def write(self, row):
        csv.writer(self.f).writerow(row)
        self.f.flush()
        self.count += 1
        if self.count >= self.sync_every:
            os.fsync(self.f.fileno())
            self.count = 0

    def close(self):
        try:
            self.f.flush()
            os.fsync(self.f.fileno())
            self.f.close()
        except Exception:
            pass
