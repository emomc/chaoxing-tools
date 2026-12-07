#!/usr/bin/env bash
set -Eeuo pipefail

stage=/tmp/ai-windows-release-20261019
test -f "$stage/xingguang"
test -f "$stage/src/server/api/admin/browserWindows.js"
test -f "$stage/ai-windows.conf"

queue_idle() {
  python3 - <<'PY'
import json, urllib.request
from pathlib import Path
token = Path('/var/lib/webai-bridge/operator-token').read_text().strip()
request = urllib.request.Request(
    'http://127.0.0.1:3000/admin/queue',
    headers={'Authorization': 'Bearer ' + token})
with urllib.request.urlopen(request, timeout=10) as response:
    queue = json.load(response)
if any(queue.get(key, 0) != 0 for key in ('processing', 'waiting', 'total')):
    raise SystemExit('AI queue is busy; release was not applied')
print('AI queue is idle')
PY
}

queue_idle
backup=$(mktemp -d /var/backups/ai-windows-20261019-XXXXXX)
chmod 0700 "$backup"
tar -cf "$backup/webai.tar" -C /opt/webai \
  src/server/server.js src/server/api/index.js src/server/api/admin/routes.js
cp -p /opt/xingguang/xingguang "$backup/xingguang"
dropin=/etc/systemd/system/xingguang-remote.service.d/70-ai-windows.conf
if test -e "$dropin"; then
  cp -p "$dropin" "$backup/dropin.conf"
fi
if test -e /opt/webai/src/server/api/admin/browserWindows.js; then
  cp -p /opt/webai/src/server/api/admin/browserWindows.js "$backup/browserWindows.js"
fi
if test -e /var/lib/xingguang-remote/ai-windows-token; then
  cp -p /var/lib/xingguang-remote/ai-windows-token "$backup/ai-windows-token"
fi
ai_restarted=0
web_restarted=0

rollback() {
  trap - ERR
  tar -xf "$backup/webai.tar" -C /opt/webai
  if test -e "$backup/browserWindows.js"; then
    cp -p "$backup/browserWindows.js" /opt/webai/src/server/api/admin/browserWindows.js
  else
    rm -f /opt/webai/src/server/api/admin/browserWindows.js
  fi
  cp -p "$backup/xingguang" /opt/xingguang/xingguang.rollback
  mv -f /opt/xingguang/xingguang.rollback /opt/xingguang/xingguang
  if test -e "$backup/dropin.conf"; then
    cp -p "$backup/dropin.conf" "$dropin"
  else
    rm -f "$dropin"
  fi
  if test -e "$backup/ai-windows-token"; then
    cp -p "$backup/ai-windows-token" /var/lib/xingguang-remote/ai-windows-token
  else
    rm -f /var/lib/xingguang-remote/ai-windows-token
  fi
  systemctl daemon-reload
  if test "$ai_restarted" = 1; then
    systemctl restart webai-bridge
  fi
  if test "$web_restarted" = 1; then
    systemctl restart xingguang-remote
  fi
  echo "Release failed; previous services restored. Backup: $backup"
  exit 1
}
trap rollback ERR

for file in src/server/server.js src/server/api/index.js \
  src/server/api/admin/routes.js src/server/api/admin/browserWindows.js; do
  install -o webai -g webai -m 0644 "$stage/$file" "/opt/webai/$file"
done
install -o root -g root -m 0755 "$stage/xingguang" /opt/xingguang/xingguang.next
mv -f /opt/xingguang/xingguang.next /opt/xingguang/xingguang
install -o chaoxing -g chaoxing -m 0600 /var/lib/webai-bridge/operator-token \
  /var/lib/xingguang-remote/ai-windows-token
install -d -m 0755 /etc/systemd/system/xingguang-remote.service.d
install -o root -g root -m 0644 "$stage/ai-windows.conf" "$dropin"
queue_idle
systemctl daemon-reload
ai_restarted=1
systemctl restart webai-bridge
web_restarted=1
systemctl restart xingguang-remote

python3 - <<'PY'
import json, time, urllib.request
deadline = time.monotonic() + 180
while True:
    try:
        with urllib.request.urlopen('http://127.0.0.1:3312/api/ai-windows', timeout=8) as response:
            windows = json.load(response)['windows']
        if len(windows) == 2 and all(window['available'] for window in windows):
            print('Both AI browser windows are ready')
            break
    except Exception:
        pass
    if time.monotonic() > deadline:
        raise SystemExit('AI display readiness check failed')
    time.sleep(3)
PY
systemctl is-active webai-bridge xingguang-remote chaoxing-backend
echo "AI windows deployed. Backup: $backup"
