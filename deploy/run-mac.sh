#!/bin/sh
set -eu
# Account/device are explicit so credentials cannot bleed across machines.
account=${WECHAT_ACCOUNT_ID:?Set WECHAT_ACCOUNT_ID to the real WeChat wxid}
device=${WECHAT_DEVICE_ID:?Set WECHAT_DEVICE_ID to the secret folder for this machine}
case "$account:$device" in *[!a-zA-Z0-9_:\-]*) echo 'Invalid account/device identifier' >&2; exit 2;; esac
project_id=79c61872-d992-44c7-a5ae-d3e70e004e7f
# 长期服务令牌：不依赖交互式登录会话（会话过期会让备份静默失败）
token_file=${INFISICAL_TOKEN_FILE:-$HOME/.config/wechat-vault/infisical.token}
[ -r "$token_file" ] || { echo "missing Infisical service token: $token_file" >&2; exit 4; }
export INFISICAL_TOKEN=$(cat "$token_file")
exec infisical run --token="$INFISICAL_TOKEN" --env=dev --path=/wechat-vault -- \
  infisical run --token="$INFISICAL_TOKEN" --env=dev --path="/wechat-vault/$account/$device" -- "$@"
