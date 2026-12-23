#!/bin/sh
# Remove everything install.sh created. Run as root.
set -eu
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
if command -v rw >/dev/null && command -v ro >/dev/null && command -v pikvm-update >/dev/null; then
  rw
  trap ro EXIT
fi
rm -f /etc/sudoers.d/homelab-updater /etc/homelab-agent.allowed \
  /usr/local/sbin/homelab-agent /usr/local/sbin/homelab-agent-ssh
if id homelab-updater >/dev/null 2>&1; then
  userdel --remove homelab-updater
fi
if [ -f /root/.ssh/authorized_keys ]; then
  grep -v "homelab-agent-ssh" /root/.ssh/authorized_keys > /root/.ssh/authorized_keys.tmp || true
  mv /root/.ssh/authorized_keys.tmp /root/.ssh/authorized_keys
  chmod 0600 /root/.ssh/authorized_keys
fi
echo "homelab-updater removed"
