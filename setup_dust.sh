#!/bin/bash
# 粉塵・騒音の測定と GitHub Pages への送信を、ラズパイの起動時に自動で動くようにする
set -e
cd "$(dirname "$0")"
pkill -f '[d]ust_web.py' || true
pkill -f '[s]ps30.py' || true
pkill -f '[n]oise.py' || true
pkill -f '[p]ublish.py' || true
sudo cp systemd/dust-web.service systemd/noise.service systemd/dust-publish.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now dust-web noise dust-publish
sudo systemctl restart dust-web noise dust-publish
sleep 5
systemctl --no-pager status dust-web noise dust-publish | grep -E "●|Active"
echo "完了：https://omoti12.github.io/raspi-sensor/ （反映まで5〜10分かかります）"
