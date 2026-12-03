#!/bin/bash
# 粉塵モニターを、ラズパイの起動時に自動で動くようにする
set -e
cd "$(dirname "$0")"
pkill -f '[d]ust_web.py' || true
pkill -f '[s]ps30.py' || true
pkill -f '[p]ublish.py' || true
sudo cp systemd/dust-web.service systemd/dust-publish.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now dust-web dust-publish
sleep 5
systemctl --no-pager status dust-web dust-publish | grep -E "●|Active"
echo "完了：https://omoti12.github.io/raspi-sensor/ （最初の表示まで数分かかります）"
