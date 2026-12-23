# homelab-updater

Checks homelab machines for pending updates and installs them on request, for a Homarr widget.

```
Homarr widget ──JSON──▶ homelab-updater ──TrueNAS API (wss)──▶ TrueNAS apps
                                        └─SSH (forced command)─▶ homelab-agent on Pi / PiKVM / ...
```

- **TrueNAS apps** (TrueNAS 25.04+): catalog upgrades and new images for custom apps, per app or all.
- **SSH machines**: Debian family (`apt`, e.g. Raspberry Pi OS), PiKVM (`pikvm-update`), Arch (`pacman`).
  The machine type is detected by the agent.

## Security model

- The updater's SSH key is installed with a **forced command**: it can only run
  `homelab-agent-ssh`, never a shell, port forward or file transfer.
- That wrapper accepts only `check`, `update` or `reboot`, and only the verbs listed in the
  machine's root-owned `/etc/homelab-agent.allowed`. `install.sh --no-update` / `--no-reboot`
  disable verbs on the machine itself, whatever the updater config says.
- With `sudo` available, the agent runs via a sudo rule that allows exactly those verbs for a
  dedicated `homelab-updater` user. Without `sudo` (PiKVM), the restricted key is added to root.
- Host keys are pinned on first contact (`/data/known_hosts`); a changed key is refused.
- The API needs `Authorization: Bearer $BRIDGE_TOKEN`. Adding machines or changing permissions
  is only possible in the config file and on the machines, never through the API.
- TrueNAS: one API key file per TrueNAS under `/secrets` (owner 568:568, the TrueNAS apps user, mode 400), never in the
  config or environment; create each key as a dedicated user limited to app management.

## Setup

1. **Create the updater's SSH key** (once), in the folder you will mount as `/config`:

   ```
   ssh-keygen -t ed25519 -N "" -C homelab-updater -f config/id_ed25519
   ```

2. **Prepare each SSH machine**: copy the `agent/` folder to it and run the installer as root
   with the public key:

   ```
   scp -r agent/ pi@raspberrypi:/tmp/homelab-agent
   ssh -t pi@raspberrypi sudo /tmp/homelab-agent/install.sh --pubkey "$(cat config/id_ed25519.pub)"
   ```

   Add `--no-reboot` (or `--no-update`) to forbid that action on the machine. The installer prints
   which `user:` to put in the config. `uninstall.sh` removes everything again.

3. **TrueNAS API keys**: one key file per TrueNAS, in a folder only the updater can read:

   ```
   install -d -m 700 -o 568 -g 568 secrets
   install -m 400 -o 568 -g 568 /dev/null secrets/truenas.key
   nano secrets/truenas.key            # paste the key, save
   ```

   Create each key in TrueNAS (user menu → API Keys), ideally as a dedicated user that may only
   manage apps: the key can do whatever its user can. Point the target at it with
   `api_key_file: /secrets/truenas.key`. The `url` must be `https://`: TrueNAS revokes keys sent
   over plain HTTP. Keys are refused inside `targets.yml`; `api_key_env` (an environment
   variable) also works but is visible in `docker inspect`.

4. **Config**: copy `config.example.yml` to `config/targets.yml` and edit it.

5. **Run**: see `compose.example.yml`. `./data` must be writable by uid 568 (apps)
   (`sudo chown 568:568 data`).

## Adding a machine later

Run step 2 on it, add a target to `targets.yml`, then restart the container or
`curl -X POST -H "Authorization: Bearer $BRIDGE_TOKEN" http://<updater>/reload`.
The Homarr widget lists whatever the updater reports; it needs no change.

## API

| Method | Path | |
|---|---|---|
| GET | `/health` | liveness and config errors |
| GET | `/targets` | every target with status, pending updates, last job |
| POST | `/targets/{id}/check` | check now (returns a job) |
| POST | `/targets/{id}/update` | `{"item": ""}` = everything; TrueNAS: `{"item": "<app>"}` for one app |
| POST | `/targets/{id}/reboot` | only where `allow_reboot: true` (never TrueNAS) |
| GET | `/jobs/{id}` | job state and full log |
| POST | `/reload` | re-read `targets.yml` |

Checks run every `check_interval` and at startup. One job runs per target at a time (409 otherwise).
With `NTFY_URL` set, new updates and failed jobs are sent as ntfy notifications.

## Self-signed certificates

The TrueNAS certificate is always checked. TrueNAS's own default certificate is self-signed and only
valid for the name `localhost`, so save it next to the config and say what name to expect:

```
openssl s_client -connect truenas.example.lan:443 </dev/null | openssl x509 > config/truenas.pem
```

```yaml
    tls_ca_file: /config/truenas.pem
    tls_server_name: localhost
```

Run the first command from a network you trust: whatever certificate it receives is the one trusted from
then on. Repeat it when TrueNAS renews the certificate. For a certificate from your own CA, put the CA's
certificate in `tls_ca_file` and leave `tls_server_name` out.

## Tests

`pytest tests` runs the service end to end against a fake TrueNAS (JSON-RPC over WebSocket) and fake SSH
hosts, plus agent parser and forced-command wrapper tests.

The agent in `agent/` runs on the updated machines, not in the container, and is still Python.
