#!/bin/sh
set -eu
# Account/device are explicit so credentials cannot bleed across machines.
account=${WECHAT_ACCOUNT_ID:?Set WECHAT_ACCOUNT_ID to the real WeChat wxid}
device=${WECHAT_DEVICE_ID:?Set WECHAT_DEVICE_ID to the secret folder for this machine}
case "$account:$device" in *[!a-zA-Z0-9_:\-]*) echo 'Invalid account/device identifier' >&2; exit 2;; esac
project_id=79c61872-d992-44c7-a5ae-d3e70e004e7f
# 自托管实例必须显式指定域名；不指定时 CLI 默认打 app.infisical.com，令牌会报 404。
export INFISICAL_DOMAIN=${INFISICAL_DOMAIN:-https://secrets.a4.fit}

# 独立告警通道：不依赖 Infisical，因为最常见的失败就是取不到密钥。
alert() {
  python3 "$(dirname "$0")/alert.py" "$1" "$2" || echo "alert delivery failed" >&2
}

# 长期服务令牌：不依赖交互式登录会话（会话过期会让备份静默失败）
token_file=${INFISICAL_TOKEN_FILE:-$HOME/.config/wechat-vault/infisical.token}
if [ ! -r "$token_file" ]; then
  echo "missing Infisical service token: $token_file" >&2
  alert "微信聊天记录｜个人 Mac mini｜失败" "Mac 上找不到 Infisical 服务令牌，本次备份未执行。"
  exit 4
fi
export INFISICAL_TOKEN=$(cat "$token_file")

# 每 3 天才真正同步一次（省表格存储的外网流量）。
# launchd 仍每天 09:00 触发，间隔不够就直接退出——手动补跑用 WECHAT_FORCE=1 绕过。
stamp=$HOME/.config/wechat-vault/last-success
gap_hours=${WECHAT_MIN_GAP_HOURS:-60}
if [ "${WECHAT_FORCE:-0}" != "1" ] && [ -f "$stamp" ] && [ -n "$(echo " $* " | grep -o 'wechat_vault.incremental')" ]; then
  last=$(stat -f %m "$stamp" 2>/dev/null || echo 0)
  now=$(date +%s)
  if [ "$last" -gt 0 ] && [ $((now - last)) -lt $((gap_hours * 3600)) ]; then
    echo "$(date '+%F %T') [run-mac] 跳过：距上次成功 $(((now - last) / 3600)) 小时（< ${gap_hours}）" >>"$HOME/Library/Logs/wechat-vault/out.log"
    exit 0
  fi
fi

set +e
# --no-notify-failure 只有 incremental 认；其它子命令（stats/verify）带上会直接报错。
flag=
case " $* " in *wechat_vault.incremental*) flag=--no-notify-failure;; esac
infisical run --token="$INFISICAL_TOKEN" --env=dev --path=/wechat-vault -- \
  infisical run --token="$INFISICAL_TOKEN" --env=dev --path="/wechat-vault/$account/$device" -- \
  "$@" $flag
code=$?
set -e

# 只有真正跑完 incremental 才刷新「上次成功」时间戳，其它子命令不算
if [ "$code" -eq 0 ] && echo " $* " | grep -q 'wechat_vault.incremental'; then
  mkdir -p "$(dirname "$stamp")"
  touch "$stamp"
fi

if [ "$code" -ne 0 ]; then
  echo "backup failed with exit $code" >&2
  alert "微信聊天记录｜个人 Mac mini｜失败" "退出码 ${code}。日志：~/Library/Logs/wechat-vault/err.log"
fi
exit "$code"
