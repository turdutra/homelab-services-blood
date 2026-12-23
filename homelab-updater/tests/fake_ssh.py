#!/usr/bin/env python3
"""Stand-in for the ssh binary in tests (SSH_BINARY). Emulates homelab-agent on fake hosts:
  pi      apt machine with two updates (cleared by `update`)
  kvm     pikvm machine, up to date, reboot required
  down    unreachable
State lives in $FAKE_SSH_STATE (a JSON file) so `update` affects the next `check`.
"""

import json
import os
import sys

args = sys.argv[1:]
verb = args[-1]
host = args[-2].split("@", 1)[1]
state_file = os.environ["FAKE_SSH_STATE"]
try:
    state = json.load(open(state_file))
except (OSError, json.JSONDecodeError):
    state = {"pi_updated": False}

if host == "down":
    print("ssh: connect to host down port 22: Connection refused", file=sys.stderr)
    sys.exit(255)

if verb == "check":
    if host == "pi":
        updates = [] if state["pi_updated"] else [
            {"name": "openssl", "current": "3.0.15-1", "available": "3.0.16-1"},
            {"name": "raspi-firmware", "current": "1:1.2024", "available": "1:1.2025"},
        ]
        print(json.dumps({"kind": "apt", "os": "Debian GNU/Linux 12 (bookworm)", "updates": updates,
                          "rebootRequired": state["pi_updated"]}))
    else:
        print(json.dumps({"kind": "pikvm", "os": "PiKVM", "updates": [], "rebootRequired": True}))
elif verb == "update":
    print("$ apt-get update")
    print("Reading package lists...")
    print("Setting up openssl (3.0.16-1) ...")
    state["pi_updated"] = True
    json.dump(state, open(state_file, "w"))
    print('@@RESULT {"ok": true, "exitCode": 0, "rebootRequired": true}')
elif verb == "reboot":
    if host == "kvm":
        print("homelab-agent-ssh: 'reboot' is disabled on this machine", file=sys.stderr)
        sys.exit(3)
    print("Rebooting in 5 seconds")
    print('@@RESULT {"ok": true}')
