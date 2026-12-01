#!/usr/bin/env bash
# Script deploy trên VM Ubuntu (ví dụ đặt tại /opt/api/deploy.sh)
# Đảm bảo: image định danh theo git SHA, kiểm tra readiness và tự động rollback nếu lỗi.
set -euo pipefail

SHA="${1:?Thiếu tham số git SHA}"
REPO="${GHCR_REPO:-noone9725/hk1_2627_int3503e_2}"
CONTAINER_NAME="flask-api"
PORT="8000"
NEW_IMG="ghcr.io/${REPO}:${SHA}"

# Lưu lại image đang chạy hiện tại để rollback khi cần
PREV_IMG="$(docker inspect --format='{{.Config.Image}}' "${CONTAINER_NAME}" 2>/dev/null || true)"

echo "[1/4] Pull image mới: ${NEW_IMG}"
docker pull "${NEW_IMG}"

echo "[2/4] Khởi chạy container mới"
docker rm -f "${CONTAINER_NAME}" 2>/dev/null || true
docker run -d \
  --name "${CONTAINER_NAME}" \
  --restart unless-stopped \
  -p "127.0.0.1:${PORT}:8000" \
  -e APP_VERSION="${SHA}" \
  -e APP_READY="true" \
  "${NEW_IMG}"

echo "[3/4] Kiểm tra readiness probe (/readyz) và smoke test (/healthz)"
READY=0
for i in {1..15}; do
  if curl -fsS "http://127.0.0.1:${PORT}/readyz" >/dev/null && \
     curl -fsS "http://127.0.0.1:${PORT}/healthz" >/dev/null; then
    READY=1
    break
  fi
  sleep 2
done

if [[ "${READY}" -eq 1 ]]; then
  echo "[4/4] Deploy thành công bản ${SHA}"
  exit 0
fi

echo "[ERROR] Readiness check thất bại! Tiến hành rollback..."
docker logs "${CONTAINER_NAME}" || true
docker rm -f "${CONTAINER_NAME}" 2>/dev/null || true

if [[ -n "${PREV_IMG}" ]]; then
  docker run -d \
    --name "${CONTAINER_NAME}" \
    --restart unless-stopped \
    -p "127.0.0.1:${PORT}:8000" \
    "${PREV_IMG}"
  echo "[ROLLBACK] Đã khôi phục về image trước đó: ${PREV_IMG}"
fi

exit 1
