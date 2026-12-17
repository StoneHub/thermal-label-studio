#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
repo_root=$(cd -- "$script_dir/.." && pwd -P)

if [[ $# -eq 1 ]]; then
  dist_dir="$repo_root/apps/web/dist"
  target=$1
elif [[ $# -eq 2 ]]; then
  dist_dir=$1
  target=$2
else
  echo "usage: $0 [/absolute/path/to/apps/web/dist] user@pi-host" >&2
  exit 64
fi

if [[ ! -f "$dist_dir/index.html" ]]; then
  echo "missing static build: $dist_dir/index.html" >&2
  exit 66
fi
if [[ ! "$target" =~ ^[A-Za-z0-9._@:-]+$ ]] || [[ "$target" == -* ]]; then
  echo "target has an invalid SSH form" >&2
  exit 64
fi

service_user=${SERVICE_USER:-}
if [[ -z "$service_user" && "$target" == *@* ]]; then
  service_user=${target%@*}
fi
if [[ -n "$service_user" && ! "$service_user" =~ ^[a-z_][a-z0-9_-]*$ ]]; then
  echo "service user has an invalid form: $service_user" >&2
  exit 64
fi

stage_dir=$(mktemp -d /tmp/fleet-label-studio-stage.XXXXXX)
archive=$(mktemp /tmp/fleet-label-studio-deploy.XXXXXX.tgz)
cleanup() {
  rm -rf -- "$stage_dir"
  rm -f -- "$archive"
}
trap cleanup EXIT

mkdir -p "$stage_dir/studio"
cp -R "$dist_dir/." "$stage_dir/studio/"
cp "$repo_root/services/pi-print-node/label_studio_server.py" "$stage_dir/"
cp "$repo_root/services/pi-print-node/geeetech_adapter.py" "$stage_dir/"
cp "$repo_root/services/pi-print-node/label_mcp.py" "$stage_dir/"
cp "$repo_root/services/pi-print-node/approved-3d-files.json" "$stage_dir/"
if [[ -n "$service_user" ]]; then
  sed -e "s/^User=.*/User=$service_user/" -e "s/^Group=.*/Group=$service_user/" \
    "$repo_root/services/pi-print-node/fleet-label-studio.service" > "$stage_dir/fleet-label-studio.service"
else
  cp "$repo_root/services/pi-print-node/fleet-label-studio.service" "$stage_dir/"
fi
# Record what is deployed so drift checks can compare the Pi with this repo.
revision() {
  local dir=$1 commit dirty=false
  commit=$(git -C "$dir" rev-parse HEAD 2>/dev/null || echo unknown)
  if [[ $commit != unknown ]] && [[ -n $(git -C "$dir" status --porcelain --untracked-files=no 2>/dev/null) ]]; then
    dirty=true
  fi
  local remote
  remote=$(git -C "$dir" config --get remote.origin.url 2>/dev/null | sed -E 's#^(https://|git@)github.com[:/]##; s#\.git$##' || true)
  printf '{"repo":"%s","commit":"%s","dirty":%s}' "${remote:-unknown}" "$commit" "$dirty"
}
printf '{"studio":%s,"deployedAt":"%s"}\n' \
  "$(revision "$repo_root")" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$stage_dir/DEPLOYED.json"

COPYFILE_DISABLE=1 tar -C "$stage_dir" -czf "$archive" .

remote_archive=/tmp/fleet-label-studio-deploy.tgz
scp "$archive" "$target:$remote_archive"
ssh "$target" 'set -eu
remote_stage=$(mktemp -d /tmp/fleet-label-studio-stage.XXXXXX)
cleanup_remote() {
  rm -rf -- "$remote_stage"
  rm -f -- /tmp/fleet-label-studio-deploy.tgz
}
trap cleanup_remote EXIT
# Agent image tools (crop, scale, label and QR detection, PDF pages) use Pillow, zbar and poppler from Debian.
installed=$(dpkg-query -W -f="\${db:Status-Abbrev}\n" python3-pil python3-pyzbar poppler-utils 2>/dev/null | grep -c "^ii" || true)
if [ "$installed" != 3 ]; then
  sudo apt-get update -q
  sudo apt-get install -y --no-install-recommends python3-pil python3-pyzbar poppler-utils
fi
tar -xzf /tmp/fleet-label-studio-deploy.tgz -C "$remote_stage"
sudo install -d -o root -g root -m 0755 /opt/fleet-print-node /opt/fleet-print-node/studio
sudo rsync -a --delete "$remote_stage/studio/" /opt/fleet-print-node/studio/
sudo install -o root -g root -m 0755 "$remote_stage/label_studio_server.py" /opt/fleet-print-node/label_studio_server.py
sudo install -o root -g root -m 0644 "$remote_stage/geeetech_adapter.py" /opt/fleet-print-node/geeetech_adapter.py
sudo install -o root -g root -m 0644 "$remote_stage/label_mcp.py" /opt/fleet-print-node/label_mcp.py
sudo install -o root -g root -m 0644 "$remote_stage/DEPLOYED.json" /opt/fleet-print-node/DEPLOYED.json
sudo install -d -o root -g root -m 0755 /etc/fleet-print-node
# Never enable 3D or replace an operator-reviewed allowlist during label deployment.
if ! sudo test -e /etc/fleet-print-node/approved-3d-files.json; then
  sudo install -o root -g root -m 0644 "$remote_stage/approved-3d-files.json" /etc/fleet-print-node/approved-3d-files.json
fi
sudo install -o root -g root -m 0644 "$remote_stage/fleet-label-studio.service" /etc/systemd/system/fleet-label-studio.service
sudo systemctl daemon-reload
sudo systemctl enable fleet-label-studio.service
sudo systemctl restart fleet-label-studio.service
sudo systemctl is-active fleet-label-studio.service
for attempt in 1 2 3 4 5 6 7 8 9 10; do
  if curl --fail --silent --show-error http://127.0.0.1:8142/api/status; then
    exit 0
  fi
  sleep 1
done
systemctl status fleet-label-studio.service --no-pager -l
exit 1
'
