#!/usr/bin/env bash
# Starts the finished images the way the compose examples do. Usage: tests/images.sh <service> <image>
set -euo pipefail
SERVICE=$1 IMAGE=$2
HERE=$(cd "$(dirname "$0")/.." && pwd)
WORK=$(mktemp -d)
trap 'docker rm -f image-test >/dev/null 2>&1 || true; rm -rf "$WORK"' EXIT
LOCKED=(--read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges:true)

serve() { docker run -d --name image-test -p 18080:8080 "${LOCKED[@]}" -e BRIDGE_TOKEN=ci "$@" >/dev/null
  for _ in $(seq 30); do curl -sf localhost:18080/health >/dev/null && return; sleep 1; done
  docker logs image-test; exit 1; }
stops_quickly() { local from=$SECONDS; docker stop image-test >/dev/null; ((SECONDS - from < 8)); [ "$(docker inspect -f '{{.State.ExitCode}}' image-test)" = 0 ]; }

case $SERVICE in
immich-face-to-album)
  docker run --rm "${LOCKED[@]}" "$IMAGE" --version
  # A server that is not there: a clean error, not a crash.
  code=0; docker run --rm "${LOCKED[@]}" "$IMAGE" --key k --server http://127.0.0.1:9 --face f --album a || code=$?
  [ "$code" = 1 ]
  ;;
radicale-bridge)
  serve -e TZ=America/Toronto -e CALDAV_URL=http://127.0.0.1:9/ -e CALDAV_USERNAME=t -e CALDAV_PASSWORD=t "$IMAGE"
  docker exec image-test radicale-bridge --health
  [ "$(curl -s -o /dev/null -w '%{http_code}' localhost:18080/calendars)" = 401 ]
  [ "$(curl -s -o /dev/null -w '%{http_code}' -H 'Authorization: Bearer ci' localhost:18080/calendars)" = 502 ]
  stops_quickly
  ;;
homelab-updater)
  mkdir -p "$WORK/config" "$WORK/data"
  cp "$HERE/homelab-updater/config.example.yml" "$WORK/config/targets.yml"
  ssh-keygen -q -t ed25519 -N "" -f "$WORK/config/id_ed25519"
  chmod 0644 "$WORK/config/id_ed25519" # deliberately too open: the service must cope
  chmod 0777 "$WORK/data"
  serve -v "$WORK/config:/config:ro" -v "$WORK/data:/data" -e DISABLE_SCHEDULER=1 "$IMAGE"
  docker exec image-test homelab-updater --health
  curl -sf localhost:18080/health | grep -q '"ok":true'
  curl -sf -H "Authorization: Bearer ci" localhost:18080/targets | grep -q '"id":"pikvm"'
  docker exec image-test ssh -V
  stops_quickly
  ;;
esac
echo "$SERVICE image OK"
