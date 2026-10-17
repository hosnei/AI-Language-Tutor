#!/usr/bin/env bash
# Runs on the VM, in /opt/sprechstunde. Called over SSH by GitHub Actions, or by hand.
#
#   bash deploy.sh staging sha-abc1234   switch staging to that image
#   bash deploy.sh app v0.3.0            switch production (backup first)
#   bash deploy.sh backup                nightly backup of the production database (cron)
#   bash deploy.sh status                what runs where
#
# A deploy pulls the image first (a missing tag changes nothing), starts the new
# container (it runs the migrations on startup), waits until /readyz reports the new
# version, and puts the previous tag back if it never gets there.
set -euo pipefail
cd "$(dirname "$0")"

log() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
die() { log "ERROR: $*" >&2; exit 1; }

env_get() { grep -E "^$1=" .env | tail -n 1 | cut -d= -f2- | tr -d "'\""; }
env_set() {
  if grep -qE "^$1=" .env; then sed -i "s|^$1=.*|$1=$2|" .env; else echo "$1=$2" >>.env; fi
}

running() { docker compose ps --status running --services | grep -qx "$1"; }

ready_version() {
  docker compose exec -T "$1" python -c \
    "import json, urllib.request as u; print(json.load(u.urlopen('http://localhost:8000/readyz', timeout=2))['version'])" \
    2>/dev/null || true
}

wait_ready() { # service expected-version
  local _
  for _ in $(seq 1 45); do
    [[ "$(ready_version "$1")" == "$2" ]] && return 0
    sleep 2
  done
  return 1
}

backup() { # extra args go to python -m app.tools.backup
  running app || die "production is not running, nothing to back up"
  docker compose exec -T app python -m app.tools.backup "$@"
}

[[ -f .env ]] || die "missing /opt/sprechstunde/.env (copy stack.env.example)"
action=${1:-}

case "$action" in
  backup)
    backup
    exit 0
    ;;
  status)
    docker compose ps
    for svc in app staging; do
      running "$svc" && log "$svc: $(ready_version "$svc")"
    done
    exit 0
    ;;
  app) var=PROD_TAG ;;
  staging) var=STAGING_TAG ;;
  *) die "usage: deploy.sh app|staging <tag> | backup | status" ;;
esac

tag=${2:-}
[[ "$tag" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$ ]] || die "invalid image tag '$tag'"
image=$(env_get IMAGE)
[[ -n "$image" ]] || die "IMAGE is not set in .env"
previous=$(env_get "$var")

log "pull $image:$tag"
docker pull --quiet "$image:$tag" >/dev/null || die "cannot pull $image:$tag (does the tag exist?)"

if [[ "$action" == app ]] && running app; then
  log "backup before deploying production"
  backup --dir /data/backups/before-deploy --keep 10
fi

docker compose up -d --no-deps caddy

log "deploy $action: ${previous:-none} -> $tag"
env_set "$var" "$tag"
docker compose up -d --no-deps "$action"

if wait_ready "$action" "$tag"; then
  docker compose exec -T caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile ||
    log "warning: caddy reload failed, the previous Caddyfile stays active"
  log "$action is running $tag"
  exit 0
fi

log "$action did not become ready with $tag, last logs:"
docker compose logs --no-color --tail 80 "$action" || true
if [[ -n "$previous" && "$previous" != "$tag" ]]; then
  log "rolling back $action to $previous"
  env_set "$var" "$previous"
  docker compose up -d --no-deps "$action"
  if wait_ready "$action" "$previous"; then
    log "rolled back to $previous"
  else
    log "rollback did not become ready either, check: docker compose logs $action"
  fi
fi
exit 1
