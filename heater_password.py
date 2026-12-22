#!/usr/bin/env python3
"""公開ページの「動かす／止める」に使うパスワードを決める（ラズパイの中だけに保存する）。
パスワードそのものは保存せず、元に戻せない形（PBKDF2）にして ~/.config/heater/password.json に書く。
使い方: python3 ~/raspi-sensor/heater_password.py   （2回入力する。画面には出ない）
変えたあとは sudo systemctl restart sensor-live"""
import getpass
import hashlib
import json
import os
import secrets
import sys

PATH = os.path.expanduser("~/.config/heater/password.json")
ROUNDS = 200_000


def make(password):
    salt = secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ROUNDS)
    return {"salt": salt.hex(), "hash": h.hex(), "rounds": ROUNDS}


def main():
    p1 = getpass.getpass("新しいパスワード（8文字以上）: ")
    if len(p1) < 8:
        sys.exit("8文字以上にしてください")
    if getpass.getpass("もう一度: ") != p1:
        sys.exit("1回目と2回目がちがいます")
    os.makedirs(os.path.dirname(PATH), mode=0o700, exist_ok=True)
    fd = os.open(PATH + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(make(p1), f)
    os.replace(PATH + ".tmp", PATH)
    print("保存しました。sudo systemctl restart sensor-live で反映します")


if __name__ == "__main__":
    main()
