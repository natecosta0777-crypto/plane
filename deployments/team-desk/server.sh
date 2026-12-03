#!/usr/bin/env bash
# Build and operate the private sales desk on a single Linux host.
set -euo pipefail
umask 077
repo=$(cd "$(dirname "$0")/../.." && pwd)
state_dir=${PLANE_STATE_DIR:-/var/lib/team-desk}
install -d -m 700 "$state_dir"
exec 9>"$state_dir/deploy.lock"
flock -n 9 || { echo "Another deployment is running." >&2; exit 1; }
env_file="$state_dir/plane.env"
export SOURCE_REVISION
SOURCE_REVISION=$(git -C "$repo" rev-parse HEAD)
compose=(docker compose --project-name team-desk --project-directory "$repo" --env-file "$env_file"
  -f "$repo/deployments/cli/community/docker-compose.yml" -f "$repo/deployments/team-desk/compose.yml")

case "${1:-}" in
  start)
    domain=${2:?Provide the application hostname}
    [[ "$domain" =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$ ]] || { echo "Invalid hostname." >&2; exit 1; }
    if [[ ! -e "$env_file" ]]; then
      temp=$(mktemp "$state_dir/plane.env.XXXXXX")
      trap 'rm -f "$temp"' EXIT
      {
        echo "APP_DOMAIN=$domain"
        echo "WEB_URL=https://$domain"
        echo "CORS_ALLOWED_ORIGINS=https://$domain"
        echo "SECRET_KEY=$(openssl rand -hex 48)"
        echo "LIVE_SERVER_SECRET_KEY=$(openssl rand -hex 48)"
        echo "POSTGRES_PASSWORD=$(openssl rand -hex 32)"
        echo "RABBITMQ_PASSWORD=$(openssl rand -hex 32)"
        echo "AWS_ACCESS_KEY_ID=$(openssl rand -hex 10)"
        echo "AWS_SECRET_ACCESS_KEY=$(openssl rand -hex 32)"
        echo "NUM_PROXIES=1"
      } > "$temp"
      mv "$temp" "$env_file"
    fi
    grep -Fxq "APP_DOMAIN=$domain" "$env_file" || { echo "This installation uses a different hostname." >&2; exit 1; }
    "${compose[@]}" config --quiet
    for service in api live space admin web proxy; do
      "${compose[@]}" build "$service"
    done
    "${compose[@]}" up -d plane-db plane-redis plane-mq plane-minio
    "${compose[@]}" run --rm --no-deps migrator
    "${compose[@]}" up -d --no-build --pull never api worker beat-worker live space admin web proxy
    ;;
  publish)
    owner=${2:?Provide the existing workspace administrator email}
    workspace=${3:?Provide the workspace slug}
    "${compose[@]}" exec -T api python manage.py setup_team_desk --workspace "$workspace" --owner "$owner"
    "${compose[@]}" exec -T api python manage.py shell -c '
from django.core.management.base import CommandError
from plane.license.models import Instance, InstanceAdmin, InstanceConfiguration
if not (Instance.objects.filter(is_setup_done=True).exists() and InstanceAdmin.objects.exists()
        and InstanceConfiguration.objects.filter(key="ENABLE_SIGNUP", value="0").exists()):
    raise CommandError("Complete instance setup with invitation-only signup before publishing.")
'
    domain=$(sed -n 's/^APP_DOMAIN=//p' "$env_file")
    temp=$(mktemp "$state_dir/plane.env.XXXXXX")
    trap 'rm -f "$temp"' EXIT
    sed '/^PLANE_BIND_ADDRESS=/d; /^PLANE_SITE_ADDRESS=/d' "$env_file" > "$temp"
    printf 'PLANE_BIND_ADDRESS=0.0.0.0\nPLANE_SITE_ADDRESS=%s\n' "$domain" >> "$temp"
    mv "$temp" "$env_file"
    "${compose[@]}" up -d --no-build --no-deps --pull never proxy
    ;;
  status) "${compose[@]}" ps ;;
  *) echo "Usage: server.sh start HOSTNAME | publish OWNER WORKSPACE | status" >&2; exit 2 ;;
esac
