# raspi-sensor

Raspberry Pi 5 につないだセンサーで、粉塵・騒音などを測るプログラム集です。

**粉塵モニター（公開ページ）：https://omoti12.github.io/raspi-sensor/**

## できること
| 測るもの | センサー | プログラム |
|---|---|---|
| 粉塵（PM1.0 / PM2.5 / PM4.0 / PM10） | Sensirion SPS30（USB評価キット SEK-SPS30） | `sps30.py` |
| 粉塵（PM1.0 / PM2.5 / PM10） | Seeed Grove HM3301 | `pm25.py` |
| 粉塵の常時記録・グラフ表示 | 上の2台（片方だけでも動く） | `dust_web.py`・`publish.py` |
| 騒音（参考値） | USBマイク | `noise.py` |

## 粉塵モニターのしくみ
1. `dust_web.py` が5秒ごとに測って `~/dust_log.csv` に記録します。同じLAN内なら http://sanngou.local:8002 で見られます。
2. `publish.py` が5分ごとに、記録を `gh-pages` ブランチへ送ります。
3. GitHub Pages（`docs/index.html`）がそのデータを表示します。どこからでも見られます。

- グラフは直近24時間の1分平均、CSVは直近7日分（5秒ごと）です。
- `gh-pages` は毎回1つのコミットに上書きするので、履歴は増えません。
- **このリポジトリは公開です。測定データは誰でも見られます。**

## つなぎ方
| センサー | 接続 |
|---|---|
| SPS30 | USB端子に挿すだけ（`/dev/ttyUSB0`） |
| HM3301 | I2C（アドレス 0x40）。VCC=3.3V、GND、SDA=3番ピン、SCL=5番ピン |
| USBマイク | USB端子（ALSA名 `plughw:CARD=Device,DEV=0`） |

## はじめての設定（ラズパイ）
```
sudo apt install -y python3-serial python3-numpy gh
BROWSER=echo gh auth login -p https -w --insecure-storage
git clone https://github.com/omoti12/raspi-sensor ~/raspi-sensor
~/raspi-sensor/setup_dust.sh
```

- `gh auth login` で表示されたコードを、PCのブラウザで https://github.com/login/device に入れて承認します。確認コードを聞かれたら、2段階認証アプリの6桁を入れます。
- `--insecure-storage` は、自動起動したプログラムからもログイン情報を使えるようにするためのものです。
- `setup_dust.sh` を実行すると、ラズパイの起動時に粉塵モニターが自動で動くようになります。

GitHub側では、Settings → Pages で Branch を `gh-pages`・`/(root)` にしておきます。

## プログラムを更新したとき
```
cd ~/raspi-sensor && git pull
sudo systemctl restart dust-web dust-publish
```

## 動いているか確認する
```
systemctl status dust-web dust-publish
journalctl -u dust-publish -n 20
```

公開ページに「20分以上更新がありません」と出たら、ラズパイの電源・ネットワーク・上のログを確認してください。

## 単体で試す
```
python3 ~/raspi-sensor/sps30.py    # SPS30
python3 ~/raspi-sensor/pm25.py     # HM3301
python3 ~/raspi-sensor/noise.py    # 騒音
```

自動起動中の粉塵モニターとセンサーを取り合うので、試す前に `sudo systemctl stop dust-web` で止めてください。

## ファイル
| ファイル | 内容 |
|---|---|
| `dust_web.py` | 粉塵の測定・記録とローカル表示（:8002） |
| `publish.py` | 記録を GitHub Pages へ送る |
| `docs/index.html` | 公開ページ |
| `sps30.py` / `pm25.py` | 粉塵センサー単体の読み取り |
| `noise.py` | 騒音測定 |
| `setup_dust.sh` / `systemd/` | 自動起動の設定 |
| `CLAUDE.md` | 作業の引き継ぎメモ |
