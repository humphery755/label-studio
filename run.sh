#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

COMPOSE_FILE="docker-compose.local.yml"

usage() { echo "Usage: $0 <build|up|down>"; exit 1; }
[ $# -eq 1 ] || usage

# 加载 .env.local（source 原样解析，规避密码等特殊字符）
[ -f .env.local ] || { echo "ERR: .env.local missing"; exit 1; }
set -a; . ./.env.local; set +a

# 镜像仓库地址必须显式提供（不写死、无默认值）
[ -n "${IMAGE_REGISTRY:-}" ] || { echo 'ERR: IMAGE_REGISTRY is not set in .env.local'; exit 1; }

# 映射并校验 VECTOR_DB_* -> POSTGRE_*（缺失即报错退出）
for src in VECTOR_DB_HOST VECTOR_DB_PORT VECTOR_DB_NAME VECTOR_DB_USER VECTOR_DB_PASSWORD; do
  [ -n "${!src:-}" ] || { echo "ERR: $src is not set in .env.local"; exit 1; }
done
POSTGRE_HOST="$VECTOR_DB_HOST"
POSTGRE_PORT="$VECTOR_DB_PORT"
POSTGRE_NAME="$VECTOR_DB_NAME"
POSTGRE_USER="$VECTOR_DB_USER"
POSTGRE_PASSWORD="$VECTOR_DB_PASSWORD"
export POSTGRE_HOST POSTGRE_PORT POSTGRE_NAME POSTGRE_USER POSTGRE_PASSWORD

case "$1" in
  build) docker compose -f "$COMPOSE_FILE" build ;;
  up)    docker compose -f "$COMPOSE_FILE" up -d ;;
  down)  docker compose -f "$COMPOSE_FILE" down ;;
  *)     usage ;;
esac