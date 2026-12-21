# ラズパイ センサー監視プロジェクト 引き継ぎメモ

## 進め方の希望
- 回答は必ず日本語で、短めに。
- 機器・部品を提案するときは、Pi 5に実際につなげるか（対応・接続方法・必要部品）を確認してから提案する。
- 部品の購入先はモノタロウ・ミスミ・アスクルで探す。国内発送のもの。
- はんだ付けはしない。

## 環境
- 本体：Raspberry Pi 5、OSは Raspberry Pi OS 64-bit（Debian 13ベース、USBメモリから起動）
- ホスト名：`sanngou`（`sanngou.local`、IPは 192.168.0.25 だったことがある）
- ユーザー：`sanngouki`（ホームは `/home/sanngouki`）
- 操作：WindowsのPowerShellから `ssh sanngouki@sanngou.local`（別の階からはTailscale経由 `ssh sanngouki@sanngou`）
- Remote Control：ラズパイで `tmux new -d -s rc 'cd ~/work && claude remote-control'` を実行すると、クラウドのセッションから `create_session`（bridge環境 `sanngou:work:…`）で作業を頼める。再起動すると止まる。sudo はパスワードが必要
- Wi-Fi：NetworkManager（`nmcli`）。12/11に温度センサーのラズパイ（`iot-user@raspberrypi.local`、Pi 5）と同じ構成にした：`2F_WiFi_5GHz`（接続名、優先順位10、SSIDは `2F_Wifi_5GHz` に修正済み）、`New-air-tech-air`（3F、0）、`raspi-seminar`・`raspi-seminar2`（0、パスワード未保存なので自動ではつながらない見込み）。`2F_Wifi_2GHz` は削除、`wifi_roam.sh` は使っていない（cronなし）。注意：NetworkManagerは今の接続が切れない限り乗り換えないので、2Fで3Fの弱い電波につながったままになることがある（12/11に送信失敗）。温度センサー側の 2F_WiFi_5GHz は SSID が大文字の `WiFi` のままで、2Fにはつながらない設定（未修正）。NetworkManagerの記録は再起動後も残る（`/var/log/journal`）。パスワードはリポジトリに書かない
- I2C：有効化済み（`i2cdetect -y 1` で確認）
- `pip` や `apt` で入らないパッケージがある（`python3-sounddevice` は apt に無かった）。標準パッケージと `arecord` などの既存コマンドで済ませる方針。

## つないでいる機器
| 機器 | 接続 | 状態 |
|---|---|---|
| Camera Module 3（imx708） | CAM/DISP端子、Pi 5用のミニケーブル | 動作確認済み。最初は接触不良でタイムアウトしたが、差し直しで解決 |
| AMG8833 赤外線アレイ（8×8） | I2C、アドレス 0x68。3.3V=1番、SDA=3番、SCL=5番、GND=6番ピン | 動作確認済み。線がゆるんで `Remote I/O error` が出たことがある |
| USBマイク（USB PnP Sound Device） | USB。ALSA名 `plughw:CARD=Device,DEV=0`（カード2） | 認識済み。騒音測定を作成中 |
| Grove HM3301 PM2.5センサー（Seeed） | I2C、アドレス 0x40。VCC(赤)=17番(3.3V)、GND(黒)=9番、SDA(白)=3番、SCL(黄)=5番（SDA/SCLはAMG8833と共有） | `i2cdetect` で 40 を確認済み |
| SPS30（USB評価キット SEK-SPS30、アスクルで購入） | USB。`/dev/ttyUSB0`、SHDLC 115200bps。`python3-serial` を使用 | 動作確認済み（PM2.5で20〜27 µg/m³ 程度、室内） |

## ラズパイ上のプログラム（~/）
| ファイル | 内容 | URL |
|---|---|---|
| `stream.py` | カメラ映像のブラウザ配信（picamera2、MJPEG） | http://sanngou.local:8000 |
| `thermo.py` | AMG8833の8×8温度を端末に数字で表示 | — |
| `thermo_view.py` | 熱画像をブラウザ表示（8×8マス目、ぼかしなし） | http://sanngou.local:8001 |
| `thermo_view2.py` | 熱画像を32×32に補間＋色を12段階で表示 | http://sanngou.local:8001 |
| `thermo_cam.py` | カメラ映像に熱画像を重ねて表示。本人は「重ねるのはなし」と判断 | http://sanngou.local:8000 |
| `pm25.py` | HM3301でPM1.0/2.5/10を2秒ごとに表示・`pm25_log.csv` に記録（標準ライブラリのみ） | — |
| `sps30.py` | SPS30でPM1.0/2.5/4.0/10を5秒ごとに表示・`sps30_log.csv` に記録。`SPS30` クラスは dust_web.py からも使う | — |
| `dust_web.py` | SPS30とHM3301を5秒ごとに測って `dust_log.csv` に記録し、ブラウザで現在値とグラフを表示（片方だけでも動く） | http://sanngou.local:8002 |
| `publish.py` | `dust_log.csv` と `noise_log.csv` を5分ごとに gh-pages ブランチへ強制プッシュ（1コミットに上書き）。グラフ用は直近24時間の1分平均、CSVは直近7日の生データ。日ごとのデータ（`days/日付.json/.csv`、1分ごと、期限なし）も作る（終わった日は `~/sensor-days` に保存）。自分のファイルが更新されたら自動で再起動 | https://omoti12.github.io/raspi-sensor/ |
| `wifi_roam.sh` | （未使用）弱いときに強いWi-Fiへ切り替え、ネットに出られなければ戻す。使うときは `/etc/cron.d/wifi_roam` に `* * * * * root /home/sanngouki/raspi-sensor/wifi_roam.sh` | — |
| `live.py` | 今の値（粉塵・個数・騒音の直近1分）を `/live` で返す（127.0.0.1:8003、systemd `sensor-live`）。Tailscale Funnel（`tailscale funnel --bg 8003`）で公開し、公開ページのカードが5秒ごとに読む | https://sanngou.taildf0ddf.ts.net/live |
| `noise.py` | 騒音測定。`arecord` で録音し、numpyで1秒ごとの音量を計算して表示・`noise_log.csv` に記録 | — |

注意：カメラは同時に1つのプログラムしか使えない（`Device or resource busy` のときは `pkill -f stream.py` など）。

## サーモグラフィーの経緯
- AMG8833（8×8）で熱画像をブラウザに表示するところまでできている（`thermo_view.py` / `thermo_view2.py`）。
- 本人の希望：もっとはっきりした画像にしたい。目標は note の記事（ノイルテックス）の画像くらいの見え方。→ `thermo_view2.py`（32×32補間＋12段階の色）で対応。
- カメラ映像に重ねる表示（`thermo_cam.py`）は試したが、本人は不要と判断。
- 8×8ではソフトの補間に限界があるため、MLX90640（32×24）に買い替える方針。届いたら MLX90640 用の読み取りプログラムを新しく作り、今と同じくブラウザで見られるようにする。MLX90640は温度への変換計算が重いので、ライブラリの有無（apt で入るか）を先に確認すること。
- D6T-44L-06（4×4）も購入予定。画像の細かさは AMG8833 より粗いと本人に伝え済み。用途（人の検知など）は未確定。

## 粉塵測定（ALINKフィルターの件）
- 目的：中性能フィルターが取った粉塵をラズパイで測る。フィルターの手前と後ろの値を比べる。
- センサー：SPS30（動作確認済み）、HM3301（I2Cで認識済み）。PMS5003は未注文。
- SPS30のPM4.0/PM10は細かい粒からの推定値なので、比べるのはPM1.0とPM2.5が中心。
- 本人の希望でリポジトリを公開にし、GitHub Pages（gh-pages ブランチ、表示ページは `docs/index.html`）でどこからでも見られるようにした。測定データは誰でも見られる。
- 常時動かす：`setup_dust.sh` で systemd の `dust-web`（粉塵）・`noise`（騒音）・`dust-publish`（送信）を登録。
- 自動修復：`publish.py` が毎回 `git status` で確認し、`~/raspi-sensor-pages` が壊れていたら作り直し、`~/raspi-sensor` が壊れていたら clone し直して入れ替え（旧は `.broken`）、終了して systemd に再起動させる。CSVの NUL 文字は読み飛ばす。
- 抜き差し・電源断対策：`safelog.py` の Appender で追記ごとに fsync（騒音は10行ごと）、起動時に末尾の NUL と途中で切れた行を修復。`dust_web.py` はセンサーが3回続けて読めなければ外れたとみなし、30秒ごとにつなぎ直す（起動時にセンサーが無くても終了しない）。SPS30 のポートは `/dev/serial/by-id/*` か `/dev/ttyUSB*` から自動で探す。
- 粒の個数：SPS30の個数濃度（NC0.5〜NC10、個/cm³、0.3µm〜その大きさまでの累積）を `dust_log.csv` の9〜13列目に記録。公開ページでは1分平均を×1000で「空気1Lあたりの個数」にし、10分ごとに1分値10回分を**合計**（本人の希望）＋平均も表示。センサーの吸気量は非公開なので、実際に通った粒の総数ではない。HM3301は個数を出さない。
- リアルタイム表示（本人の希望）：公開ページのカードは `live.py` から5秒ごとに取得、グラフ・CSVは従来どおり5分ごと。Tailscale はログイン済み、ホスト名 `sanngou`。Wi-Fi状態を見るページは本人が不要と判断し削除した。
- 公開ページには騒音も表示（1分ごとのLeqと最大、`noise.csv` は1分ごと7日分）。記録ファイルは末尾だけ読むので大きくなっても遅くならない。
- ラズパイの GitHub ログインは `BROWSER=echo gh auth login -p https -w --insecure-storage`（systemd から使えるようトークンをファイル保存）。メールの確認コードは届かなかったので、2段階認証アプリのコードを使う。
- 2台で手前・後ろを同時に測るなら、先に同じ場所に並べて2台の差を確認する必要がある（本人にはまだどちらの方法か未決定）。

## 今やっていること：騒音測定
- `noise.py` は動作中。値は dBFS（マイナス、0に近いほど大きい）に `OFFSET` を足して表示。
- 見やすくするため `OFFSET = 90.0` に変更した（仮の値）。本人は「手を叩くと下がっているかも」と言っていたので、実際に上がるか未確認。
- 次の候補：騒音計（またはスマホアプリ）と比べて `OFFSET` を補正する／ブラウザでグラフ表示する／マイクの自動音量調整（AGC）の影響を確認する。

## 注文予定の部品（モノタロウ）
- Qwiic-MLX90640搭載赤外線アレイモジュール（SparkFun SFE-SEN-14843、32×24、I2C 0x33、3.3V）
- オムロン D6T-44L-06（4×4、I2C 0x0A、**電源は5V**）。専用ハーネス D6T-HARNESS-02 は取扱い終了のため、JST GHR-04V-S＋圧着済み電線 SSHL-28L300＋ターミナルブロックで代用予定
- Adafruit ジャンプワイヤー JST-SHメス–オス 150mm（MLX90640用、はんだ不要）
- ジャンプワイヤー（オス–メスが必要。カートにはメス–メスが入っていたので要修正と伝えた）
- 温湿度センサー：秋月のAE-SHT31はモノタロウに無い。代わりに Adafruit SHT40（STEMMA QT、I2C 0x44）を提案済み
- 電源：Pi 5用の公式27W（SC1419）を提案済み。SSHが何度か勝手に切れたので、電源不足を疑っている

## ヒーター制御（12/17〜、温湿度モニターのリポジトリから移した）
- 目的：24V シリコンラバーヒーター（八光 SBH2753、60W、2.5A、サーモスタットなし）を、このラズパイで SHT31 の温度を見て入り切りする。設定 40℃（39℃で再び入れる）、上限 45℃。
- 部品：ACアダプタ DC24V 5A（DS-24500-1、ヒーター専用）→ NSK パワーコネクター（ネジ端子）。SSR は Crydom DRA1-CMXE100D6（DC入力 20〜28V、DC出力 100V 6A）。入力は24Vが要るので、16番ピン → 1kΩ → KSP2222A（エミッタ接地、ベース–GND 10kΩ）で SSR の A2 側を引く。SSR の +A1 は 24V のプラス。
- ブレッドボード（左半分）：トランジスタ C10(E)・C11(B)・C12(C)、平らな面を A 側。1kΩ は 5番–11番、10kΩ は 11番–マイナス列、10番–マイナス列は線。A5 ← 16番ピン、マイナス列 ← 14番ピン と NSK のマイナス、E12 → SSR A2。
- 手で入り切りするテスト（SSR 入力に24Vを直接）は成功。出力の向き（+13 が手前）も確認済み。ACアダプタからコイル鳴きの音がするが問題なし。
- ラズパイから `--test 3` で SSR がつくのを確認済み（12/21）。
- SHT31 は HM3301 と線を共有しないよう、i2c-gpio で専用の I2C（バス3、SDA=GPIO5=29番、SCL=GPIO6=31番）を作ってつなぐ方針。電源は1番（3.3V）、GND は30番。
- 未完：SHT31 の接続、サーモスタット（Honeywell 2455R L100C、端子はタブ式なのでメスの平形端子が要る）と温度ヒューズ（DZ-S109J、はんだ不可。予備の NSK のネジ端子を中継に使う予定）の取り付け。ヒューズホルダー F-7155 ははんだ端子なので使わないことにした。
- 自動運転（systemd の heater-control）は、サーモスタットと温度ヒューズを付けてから始める。
- 12/21：PID 制御に変更（HEATER_MODE=pid が既定）。最初は20秒区切りの時間比例にしたが、ヒーターの温まりが速くすぐ行き過ぎるとの指摘で、PWM（5Hz、1秒ごとに PID で強さを決める）に直した。既定 KP=8・TI=180秒・TD=15秒、強さ上限 HEATER_MAX_DUTY=100。手元の簡単なシミュレーションでは行き過ぎ 0.3℃以内。実機での調整はまだ。今は SHT31 をヒーター表面に付けて試している（本番は箱の中の空気を測る予定）。
- 12/21：温度計は USB の温度モジュール（CH340、/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0）に変更。温湿度モニター側の pt100_logger.py と同じ Y2Kb のモジュール（921600bps、「現在,平均,最大,最小」を約10秒ごと）と見て対応した（HEATER_SENSOR=usb が既定）。Pt100 か K型熱電対かは未確認。PID は新しい温度が届いたときだけ更新。
- 12/21：sanngou の config.txt から i2c-gpio の行が sed で消されていた（ユーザー操作）。SHT31 をバス3で使うなら入れ直しが要る。
- 買う予定（モノタロウ）：耐熱アルミテープ 3M ALT-50（/p/0716/8761/）、ワニ口テストリード T.SIN TLA-61（/p/1888/5107/、サーモスタットのタブ用。圧着なし）。管ヒューズは見送り中。

## 未確認・気になる点
- SSHが勝手に切れる件：`uptime` と `vcgencmd get_throttled` の結果はまだ見ていない。
- 部品が届いたら、各センサーの配線確認と読み取りプログラムを用意する（全部 I2C の SDA/SCL を共有、アドレスは重ならない）。
