# immich-face-to-album

Adds every photo of one or more people to an existing Immich album, and keeps doing so. A port of
[romainrbr/immich-face-to-album](https://github.com/romainrbr/immich-face-to-album) with the same options.

After the first full scan, only assets uploaded since the last successful run are looked at.

```yaml
services:
  immich-face-to-album:
    image: ghcr.io/turdutra/immich-face-to-album-blood:latest
    restart: unless-stopped
    command: >-
      --key ${IMMICH_API_KEY}
      --server http://immich-server:2283
      --face PERSON_ID
      --album ALBUM_ID
      --run-every-seconds 3600
    volumes:
      - ./data:/data # the state file; must be writable by uid 568
    read_only: true
    cap_drop: [ALL]
    security_opt: [no-new-privileges:true]
```

The person and album ids are the last part of their page's address in Immich. The API key needs the
permissions `asset.read`, `albumAsset.create` and, to remove photos, `albumAsset.delete`.

| Option | |
|---|---|
| `--key`, `--server`, `--album` | required |
| `--face ID` | required, repeatable: photos of any of these people |
| `--require-all-faces` | only photos showing all of them |
| `--no-other-faces` | only photos showing nobody else |
| `--skip-face ID` | repeatable: leave out photos of these people |
| `--asset-type TYPE` | only `IMAGE`, `VIDEO`, `AUDIO` or `OTHER` |
| `--remove-non-matching` | also remove album photos that do not match; always scans everything |
| `--full-scan` | ignore the saved state |
| `--state-file PATH` | default `~/.config/immich-face-to-album/state.json`; `~` is `/data` in the image |
| `--run-every-seconds N` | repeat; `0` (default) runs once |
| `--verbose` | print every step |

The original image runs as root and keeps its state in `/root/.config/immich-face-to-album`. Copy that
file to `data/.config/immich-face-to-album/` to carry on from it; without it the first run is a full scan.
