# Olares agent migration 2.0.0-r6

This branch contains the shared offline importer, recovery code, tests and user guides for the OpenClaw and Hermes Agent 2.0.0 Charts. The input is a trusted, stopped instance owned by the same Olares user. Never import untrusted archives.

## Review the implementation

- [boot.py](migration/boot.py) implements read-only capture, SQLite checks, file request validation in `request_action`, ZIP export and restore, recovery journal replay, rejected requests and import rollback. A local export record, digest, application and profile generation must agree. Rejoining a rolled-back import also requires the retained generation. The previous profiles are kept separately.
- [shared.py](migration/shared.py) includes `pending_channels` for WhatsApp, Slack, Feishu and other adapters, `accept_settings` and `channels` for sender restrictions, plus job, skill and redacted review handling.
- [oc.py](migration/oc.py) and [hermes.py](migration/hermes.py) execute in the corresponding upstream application images for final validation. The migration image supplies these files to a shared temporary volume.
- [Tests](tests) use synthetic fixtures. The offline suite does not verify live channel delivery, Olares authentication or volume permissions in Kubernetes.

## Rebuild and test

Use the exact source commit linked in the Chart PR. The [Dockerfile](migration/Dockerfile) pins a multi-architecture Python base by digest. The OpenClaw activation step stages the terminal supervisor and [ttyd 1.7.7](https://github.com/tsl0922/ttyd/releases/tag/1.7.7) in a temporary volume. The Dockerfile verifies the upstream SHA-256 hashes. The application does not download ttyd at startup. The commands below run from the repository root with Docker Buildx and Linux containers. The release uses the same build inputs with a registry output for both architectures.

```sh
curl -fL https://github.com/tsl0922/ttyd/releases/download/1.7.7/ttyd.x86_64 -o migration/ttyd-amd64
curl -fL https://github.com/tsl0922/ttyd/releases/download/1.7.7/ttyd.aarch64 -o migration/ttyd-arm64
REV=$(git rev-parse HEAD)
EPOCH=$(git show -s --format=%ct "$REV")
docker buildx build --platform linux/amd64 --provenance=false --build-arg REVISION="$REV" --build-arg SOURCE_DATE_EPOCH="$EPOCH" --load -t agent-migration:local migration
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges --user 1000:1000 --tmpfs /tmp:rw,nosuid,nodev,mode=1777,size=384m -e TMPDIR=/tmp -e SQLITE_TMPDIR=/tmp -v "$PWD/migration:/checks/migration:ro" -v "$PWD/tests:/checks/tests:ro" -w /checks --entrypoint sh agent-migration:local -ec 'for f in tests/*.py; do python3 -IB -X utf8 "$f"; done'
docker buildx build --platform linux/amd64,linux/arm64 --provenance=false --build-arg REVISION="$REV" --build-arg SOURCE_DATE_EPOCH="$EPOCH" --output type=oci,dest=agent-migration.tar,rewrite-timestamp=true migration
```

Verify the published revision label and compare the Python files under `/migration` byte for byte with the checkout. Registry re-encoding and BuildKit versions can change manifest digests. Use the pinned mirror digest in the Chart when deploying.

## User guides

- en-US  [OpenClaw](docs/clawdbot-en-US.md) · [Hermes Agent](docs/hermesagent-en-US.md)
- zh-CN  [OpenClaw](docs/clawdbot-zh-CN.md) · [Hermes Agent](docs/hermesagent-zh-CN.md)
- ja-JP  [OpenClaw](docs/clawdbot-ja-JP.md) · [Hermes Agent](docs/hermesagent-ja-JP.md)
- de-DE  [OpenClaw](docs/clawdbot-de-DE.md) · [Hermes Agent](docs/hermesagent-de-DE.md)
- es-ES  [OpenClaw](docs/clawdbot-es-ES.md) · [Hermes Agent](docs/hermesagent-es-ES.md)
- fr-FR  [OpenClaw](docs/clawdbot-fr-FR.md) · [Hermes Agent](docs/hermesagent-fr-FR.md)
- it-IT  [OpenClaw](docs/clawdbot-it-IT.md) · [Hermes Agent](docs/hermesagent-it-IT.md)
