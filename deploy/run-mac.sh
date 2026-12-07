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
  alert "微信备份失败：取不到密钥" "Mac 上找不到 Infisical 服务令牌（${token_file}），本次备份未执行。"
  exit 4
fi
export INFISICAL_TOKEN=$(cat "$token_file")

set +e
# --no-notify-failure 只有 incremental 认；其它子命令（stats/verify）带上会直接报错。
flag=
case " $* " in *wechat_vault.incremental*) flag=--no-notify-failure;; esac
infisical run --token="$INFISICAL_TOKEN" --env=dev --path=/wechat-vault -- \
  infisical run --token="$INFISICAL_TOKEN" --env=dev --path="/wechat-vault/$account/$device" -- \
  "$@" $flag
code=$?
set -e

if [ "$code" -ne 0 ]; then
  echo "backup failed with exit $code" >&2
  alert "微信备份失败：$device" "退出码 ${code}。日志：~/Library/Logs/wechat-vault/err.log"
fi
exit "$code"
