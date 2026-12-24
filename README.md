# raspi-sensor

Raspberry Pi 5 につないだセンサーで、粉塵・騒音などを測るプログラム集です。

**センサーモニター（公開ページ、粉塵・騒音）：https://omoti12.github.io/raspi-sensor/**

## できること
| 測るもの | センサー | プログラム |
|---|---|---|
| 粉塵（PM1.0 / PM2.5 / PM4.0 / PM10） | Sensirion SPS30（USB評価キット SEK-SPS30） | `sps30.py` |
| 粉塵（PM1.0 / PM2.5 / PM10） | Seeed Grove HM3301 | `pm25.py` |
| 粉塵の常時記録・グラフ表示 | 上の2台（片方だけでも動く） | `dust_web.py`・`publish.py` |
| 騒音（参考値）の常時記録 | USBマイク | `noise.py` |

## 公開ページのしくみ
1. `dust_web.py` が粉塵を5秒ごとに測って `~/dust_log.csv` に記録します。同じLAN内なら http://sanngou.local:8002 で見られます。
2. `noise.py` が騒音を1秒ごとに測って `~/noise_log.csv` に記録します。
3. `publish.py` が5分ごとに、両方の記録を `gh-pages` ブランチへ送ります。
4. GitHub Pages（`docs/index.html`）がそのデータを表示します。どこからでも見られます。
5. `live.py` が今の値（粉塵・個数・騒音）を返し、Tailscale Funnel で https://sanngou.taildf0ddf.ts.net/live として公開しています。公開ページの数値（カード）は5秒ごとにここから読み込みます。つながらないときは5分ごとの値を表示します。

- グラフは直近24時間を1分ごとにまとめたものです。騒音は1分間の平均（音のエネルギーで平均）と最大を表示します。
- **粒の個数（SPS30）**：1分ごとに空気1Lあたりの個数（0.3µmから各大きさまでの粒の数）を記録し、10分ごとに10回分を合計して表に出します。
- CSVは直近7日分です（粉塵は5秒ごと、騒音と個数は1分ごと、個数の10分合計も別にあり）。
- **日ごとのグラフ**：ページ上部の「グラフの日付」で日を選ぶと、その日の0〜24時のグラフと10分ごとの合計を表示します。日ごとのデータ（`days/日付.json`・`days/日付.csv`、1分ごと）は期限なしで残ります。終わった日の分は `~/sensor-days` に保存し、1日1回まとめます。
- ラズパイの記録ファイル（`~/dust_log.csv`、`~/noise_log.csv`）は消さずにすべて残っています。
- 騒音の値は騒音計で補正していない参考値です（`noise.py` の `OFFSET` で補正できます）。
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
公開ページ（`docs/index.html`）の変更は、`publish.py` が5分ごとに自動で取り込むので、何もしなくても反映されます。`publish.py` 自体が変わったときも、自動で動かし直します。Pythonのプログラムを変えたときだけ、次を実行します。
```
cd ~/raspi-sensor && git pull
sudo systemctl restart dust-web noise dust-publish
```

## 急な抜き差し・電源断への対策
- **記録ファイル（CSV）**：1行書くごとにディスクへ確実に書き込みます（騒音は10秒ごと）。電源が切れて最後の行が途中で切れたり、壊れた文字が残ったりしても、次に起動したときに自動で直してから記録を続けます。
- **センサーを抜いたとき**：プログラムは止まらず、抜けたセンサーの分だけ空欄で記録を続けます。挿し直すと30秒以内に自動でつなぎ直します（SPS30はポート名が変わっても見つけます）。
- **マイクを抜いたとき**：騒音の測定がいったん止まり、10秒ごとに起動し直して、挿し直すと測定を再開します。

## 壊れたときの自動修復
作業用のファイルが壊れても、`publish.py` が5分ごとに確認して自動で直します。
- 送信用の作業フォルダ（`~/raspi-sensor-pages`）が壊れたら、消して作り直します（中身は毎回作り直すので、データは失われません）。
- `~/raspi-sensor` の git が壊れたら、GitHub から取り直して入れ替えます。壊れた方は `~/raspi-sensor.broken` に残します。
- 記録ファイル（CSV）に壊れた行があっても、その行だけ飛ばして読みます。
- プログラムが止まっても、systemd が10〜30秒後に自動で起動し直します。

## 動いているか確認する
```
systemctl status dust-web noise dust-publish
journalctl -u dust-publish -n 20
```

公開ページに「20分以上更新がありません」と出たら、ラズパイの電源・ネットワーク・上のログを確認してください。

## 単体で試す
```
python3 ~/raspi-sensor/sps30.py    # SPS30
python3 ~/raspi-sensor/pm25.py     # HM3301
python3 ~/raspi-sensor/noise.py    # 騒音
```

自動起動中の粉塵モニターとセンサーやマイクを取り合うので、試す前に `sudo systemctl stop dust-web noise` で止めてください。

## ヒーター制御
温度計の温度を見て、24V のシリコンラバーヒーター（60W）を SSR で制御します（`heater_control.py`）。

- 温度計は **USB の温度モジュール**（Y2Kb、CH340、約10秒ごとに温度を送ってくる）が既定です（`HEATER_SENSOR=usb`）。Grove SHT31（I2C）にするときは `HEATER_SENSOR=sht31`。

- **PID 制御**で **40℃** に保ちます。1秒ごとに強さ（0〜100%）を決め、SSR を1秒に5回細かく入り切りして（PWM）その強さにします。
- PID の強さ（`HEATER_KP`・`HEATER_TI`・`HEATER_TD`）と強さの上限（`HEATER_MAX_DUTY`）は service で変えられます。`HEATER_MODE=onoff` で前の入り切り（40℃で切り、39℃より下で入れる）に戻せます。
- **45℃** 以上は必ず切ります。
- 温度が読めないとき・30分入りっぱなし（強さ100%が続く）のとき（10分休ませる）・プログラムが止まったときも、必ず切ります。
- 1分ごとに `~/heater_log.csv` に記録します。今の状態は `/dev/shm/heater.json`。
- 公開ページ（粉塵のサイト）の「ヒーターの温度」の欄と「ヒーター」タブで見られます（今の値と10秒ごとの数字は5秒ごと、グラフは5分ごと）。
- 「ヒーター」タブの **動かす／止める** で操作できます（パスワードが要る。5回まちがえると15分使えない）。パスワードはラズパイで `python3 ~/raspi-sensor/heater_password.py` を実行して決めます（ハッシュだけを `~/.config/heater/password.json` に保存。リポジトリには入れない）。押した結果は `~/.heater_control.json` に残り、`heater_control.py` が毎秒読みます。
- ヒーターの表面に K型熱電対（Y2Kb の USB モジュール）。表面の温度をサイトに出します（見るだけ。本人の希望で、初期は表面では切らない）。サイトの「表面で切る温度」を40〜150℃にすると、それ以上で切り、5℃下がるとまた入れます（そのときは読めないときも切る）。0 で切らない。
- 温度計は2つとも同じ CH340 なので、by-id の名前が同じになります。service では **挿している USB の口（by-path）** で指定しています（空気＝usb-0:2、表面＝usb-0:1）。口を差し替えたら service も直してください。
- 「設定を変える」から、必ず切る温度（25〜60℃。設定温度より3℃以上高く）、設定温度（15〜57℃）・強さの上限（10〜100%）・上限のまま何分続いたら（10〜180分）何分休ませるか（1〜60分）も変えられます（パスワードが要る。`~/.heater_control.json` に保存され、再起動なしで数秒で反映。systemd の値より優先）。
- 自動起動（systemd）のときは、サイトで「動かす」を押すまでヒーターは切ったままです（`HEATER_WAIT_FOR_START=1`）。
- 設定は `systemd/heater-control.service` の `Environment=` で変えます。

| つなぐところ | ラズパイ側 |
|---|---|
| 合図（16番ピン = GPIO23） | → 1kΩ → トランジスタ KSP2222A のベース（ベース–GND に 10kΩ） |
| GND（14番ピン） | ブレッドボードのマイナスの列（24V のマイナスもここ） |
| SHT31（Grove） | 専用の I2C（バス3）：赤=1番（3.3V）、黒=30番（GND）、白=29番（SDA）、黄=31番（SCL） |

トランジスタのコレクタ → SSR（DRA1-CMXE100D6）の A2、SSR の +A1 → 24V のプラス。SSR の出力（+13・14）にヒーターをつなぎます。ラズパイと関係なく止める温度ヒューズ（109℃）とサーモスタット（100℃）も入れます。

SHT31 用の I2C（バス3）は、`/boot/firmware/config.txt` の最後に次の1行を足して再起動すると使えます（3番・5番の I2C は HM3301 が使っているため分けています）。
```
dtoverlay=i2c-gpio,bus=3,i2c_gpio_sda=5,i2c_gpio_scl=6
```

```
python3 ~/raspi-sensor/heater_control.py --read     # 温度計が読めるか（USB は15秒まで待つ）
python3 ~/raspi-sensor/heater_control.py --test 3   # ヒーターを3秒だけ入れる（目を離さない）

# 自動起動（サーモスタットを付けてから）
sudo cp ~/raspi-sensor/systemd/heater-control.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now heater-control
journalctl -u heater-control -n 20                  # ログを見る
```

## ファイル
| ファイル | 内容 |
|---|---|
| `dust_web.py` | 粉塵の測定・記録とローカル表示（:8002） |
| `publish.py` | 記録を GitHub Pages へ送る |
| `docs/index.html` | 公開ページ |
| `sps30.py` / `pm25.py` | 粉塵センサー単体の読み取り |
| `noise.py` | 騒音の測定・記録 |
| `heater_control.py` | ヒーター制御（USB 温度計の温度で SSR を PID 制御） |
| `heater_password.py` | 公開ページの「動かす／止める」のパスワードを決める |
| `safelog.py` | 記録ファイルを壊れにくく書く共通処理 |
| `setup_dust.sh` / `systemd/` | 自動起動の設定 |
| `CLAUDE.md` | 作業の引き継ぎメモ |
