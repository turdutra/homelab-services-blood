#!/bin/sh
# Prepare a machine for homelab-updater. Run as root from this folder:
#   sudo ./install.sh --pubkey "ssh-ed25519 AAAA... homelab-updater" [--no-update] [--no-reboot]
#
# The updater's SSH key can only run homelab-agent-ssh (forced command, no shell, no forwarding),
# which only runs the permitted homelab-agent verbs. --no-update / --no-reboot are enforced here on
# the machine, independent of the updater's own config.
#
# With sudo available, a dedicated user homelab-updater is created (configure user: homelab-updater).
# Without sudo (e.g. PiKVM), the restricted key is added to root (configure user: root).
set -eu

USER_NAME=homelab-updater
HOME_DIR=/var/lib/homelab-updater
MARK="homelab-updater"
HERE=$(cd "$(dirname "$0")" && pwd)
PUBKEY=""
VERBS="check update reboot"

while [ $# -gt 0 ]; do
  case "$1" in
    --pubkey) PUBKEY="$2"; shift 2 ;;
    --no-update) VERBS=$(echo "$VERBS" | sed 's/ update//'); shift ;;
    --no-reboot) VERBS=$(echo "$VERBS" | sed 's/ reboot//'); shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
case "$PUBKEY" in ssh-*|ecdsa-*) ;; *) echo "--pubkey \"ssh-ed25519 AAAA...\" is required" >&2; exit 2 ;; esac
command -v python3 >/dev/null || { echo "python3 is required" >&2; exit 1; }

# PiKVM keeps its root filesystem read-only; open it for the install and always close it again.
if command -v rw >/dev/null && command -v ro >/dev/null && command -v pikvm-update >/dev/null; then
  rw
  trap ro EXIT
fi

install -m 0755 -o root -g root "$HERE/homelab-agent" /usr/local/sbin/homelab-agent
install -m 0755 -o root -g root "$HERE/homelab-agent-ssh" /usr/local/sbin/homelab-agent-ssh
printf '%s\n' $VERBS > /etc/homelab-agent.allowed
chmod 0644 /etc/homelab-agent.allowed

KEYLINE=$(printf 'command="/usr/local/sbin/homelab-agent-ssh",restrict %s' "$PUBKEY")

if command -v sudo >/dev/null && command -v visudo >/dev/null; then
  MODE=user
  SSH_USER=$USER_NAME
  if ! id "$USER_NAME" >/dev/null 2>&1; then
    useradd --system --home-dir "$HOME_DIR" --create-home --shell /bin/sh "$USER_NAME"
  fi
  usermod -p '*' "$USER_NAME"  # key login only, no usable password
  install -d -m 0700 -o "$USER_NAME" -g "$USER_NAME" "$HOME_DIR/.ssh"
  printf '%s\n' "$KEYLINE" > "$HOME_DIR/.ssh/authorized_keys"
  chown "$USER_NAME:$USER_NAME" "$HOME_DIR/.ssh/authorized_keys"
  chmod 0600 "$HOME_DIR/.ssh/authorized_keys"

  TMP=$(mktemp)
  {
    echo "# Managed by homelab-updater install.sh"
    for verb in $VERBS; do
      echo "$USER_NAME ALL=(root) NOPASSWD: /usr/local/sbin/homelab-agent $verb"
    done
  } > "$TMP"
  visudo -cf "$TMP" >/dev/null
  install -m 0440 -o root -g root "$TMP" /etc/sudoers.d/homelab-updater
  rm -f "$TMP"
else
  MODE=root
  SSH_USER=root
  install -d -m 0700 /root/.ssh
  touch /root/.ssh/authorized_keys
  # Replace a previous homelab-updater line, keep every other key untouched.
  grep -v "homelab-agent-ssh" /root/.ssh/authorized_keys > /root/.ssh/authorized_keys.tmp || true
  printf '%s\n' "$KEYLINE" >> /root/.ssh/authorized_keys.tmp
  mv /root/.ssh/authorized_keys.tmp /root/.ssh/authorized_keys
  chmod 0600 /root/.ssh/authorized_keys
fi

if grep -Eqs '^\s*AllowUsers' /etc/ssh/sshd_config /etc/ssh/sshd_config.d/*.conf 2>/dev/null; then
  echo "WARNING: sshd has an AllowUsers rule; make sure $SSH_USER is allowed." >&2
fi

echo "Installed ($MODE mode). Allowed verbs: $(echo $VERBS)"
echo "In the updater config use:  user: $SSH_USER"
