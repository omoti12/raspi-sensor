#!/bin/bash
# Wi-Fi の電波が弱くなったら、登録済みの中でより強い Wi-Fi に切り替える
# 1分ごとに root で実行する（/etc/cron.d/wifi_roam）
WEAK=50      # 今の電波がこれより弱いと切り替えを検討（0〜100）
MARGIN=15    # 今より これ以上強い Wi-Fi があるときだけ切り替える
LOG=/home/sanngouki/wifi_roam.log

# 周りの Wi-Fi を調べる（IN-USE:SSID:SIGNAL）
list=$(nmcli -t -f IN-USE,SSID,SIGNAL dev wifi list --rescan yes 2>/dev/null)

# 今つながっている Wi-Fi
cur=$(echo "$list" | awk -F: '$1=="*"{print $2":"$3; exit}')
[ -z "$cur" ] && exit 0          # 未接続なら NetworkManager に任せる
cur_ssid=${cur%%:*}
cur_sig=${cur##*:}
[ "$cur_sig" -ge "$WEAK" ] && exit 0

# 登録済みの Wi-Fi の中で一番強いものを探す
best_con=""; best_ssid=""; best_sig=0
while IFS=: read -r name type; do
    [ "$type" = "802-11-wireless" ] || continue
    ssid=$(nmcli -g 802-11-wireless.ssid connection show "$name")
    sig=$(echo "$list" | awk -F: -v s="$ssid" '$2==s && $3>m {m=$3} END{print m+0}')
    if [ "$sig" -gt "$best_sig" ]; then
        best_con=$name; best_ssid=$ssid; best_sig=$sig
    fi
done < <(nmcli -t -f NAME,TYPE connection show)

if [ -n "$best_con" ] && [ "$best_ssid" != "$cur_ssid" ] \
   && [ "$best_sig" -ge $((cur_sig + MARGIN)) ]; then
    echo "$(date '+%F %T') $cur_ssid($cur_sig) -> $best_ssid($best_sig)" >> "$LOG"
    nmcli connection up "$best_con" >/dev/null 2>&1
fi
