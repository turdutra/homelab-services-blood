# homelab-services-blood

Three small homelab services written in [Blood](https://github.com/anomalyco/blood), ported from Python:

| Service | Image | What it does |
|---|---|---|
| [radicale-bridge](radicale-bridge/) | `ghcr.io/turdutra/radicale-bridge-blood` | JSON API over Radicale (CalDAV and CardDAV) for calendar and to-do widgets |
| [homelab-updater](homelab-updater/) | `ghcr.io/turdutra/homelab-updater-blood` | Shows pending updates (TrueNAS apps, Raspberry Pi, PiKVM, ...) and installs them on request |
| [immich-face-to-album](immich-face-to-album/) | `ghcr.io/turdutra/immich-face-to-album-blood` | Keeps an Immich album in sync with the photos of chosen people |

The first two are backends for [Homarr](https://homarr.dev) custom widgets, but serve plain JSON to anything.

> [!WARNING]
> Blood is an early pre-alpha language, and its TLS and cryptography have not been audited. These
> services use them for every `https://` connection. Keep them on a trusted network, and do not
> expose their ports to the internet.

## Differences from the Python versions

Configuration, API, command line and stored state are the same, so each image can replace its Python
counterpart, except for these points:

- **TLS 1.3 only**, and only over IPv4. A server or reverse proxy limited to TLS 1.2 cannot be reached.
- **Certificates are always checked.** homelab-updater has no `verify_tls: false`; pin the server's
  certificate with `tls_ca_file` instead ([how](homelab-updater/README.md#self-signed-certificates)).
- **amd64 only.**
- radicale-bridge changes only the properties you edit and refuses to overwrite an item that another
  program changed meanwhile. Moving an event stored with a `DURATION` keeps its length.
- immich-face-to-album does a failed run again in full. The original recorded it as done, so photos
  could be left out for good.

## Development

You need Blood 0.0.19 and Clang.

```sh
blood pkg fetch
blood check && blood test
blood build radicale_bridge.main -o build/radicale-bridge
blood build homelab_updater.main -o build/homelab-updater
blood build face_to_album.main -o build/immich-face-to-album

pip install -r requirements-test.txt
pytest radicale-bridge/tests; pytest homelab-updater/tests; pytest immich-face-to-album/tests
```

The Python tests run the finished programs against a real Radicale and against stand-ins for TrueNAS,
SSH and Immich. `docker build --target test .` does all of the above.

`common/` and `service/` hold the shared code. Blood gives each package only the capabilities its
`package.blood` lists.

Every push to `main`, and a weekly schedule, builds, tests, scans and publishes the images.

## License

[MIT](LICENSE). immich-face-to-album is a port of
[romainrbr/immich-face-to-album](https://github.com/romainrbr/immich-face-to-album), which is under
the [WTFPL](immich-face-to-album/UPSTREAM-LICENCE.txt).
