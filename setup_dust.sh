#!/bin/bash
# 粉塵・騒音の測定と GitHub Pages への送信を、ラズパイの起動時に自動で動くようにする
set -e
cd "$(dirname "$0")"
pkill -f '[d]ust_web.py' || true
pkill -f '[s]ps30.py' || true
pkill -f '[n]oise.py' || true
pkill -f '[p]ublish.py' || true
pkill -f '[l]ive.py' || true
sudo cp systemd/dust-web.service systemd/noise.service systemd/dust-publish.service systemd/sensor-live.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now dust-web noise dust-publish sensor-live
sudo systemctl restart dust-web noise dust-publish sensor-live
sleep 5
systemctl --no-pager status dust-web noise dust-publish sensor-live | grep -E "●|Active"
# 今の値を公開ページへ（Tailscale にログイン済み・Funnel 有効化済みのとき）
if command -v tailscale >/dev/null; then sudo tailscale funnel --bg 8003 || true; fi
echo "完了：https://omoti12.github.io/raspi-sensor/ （反映まで5〜10分かかります）"
