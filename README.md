# Olares agent migration 3.0.2-r1

This branch contains the shared offline importer, recovery code, tests and user guides for the OpenClaw and Hermes Agent 3.x Charts. The input is a trusted, stopped instance owned by the same Olares user. Never import untrusted archives.

## Hermes background work

Stop the source before taking a snapshot. The importer leaves async delegation, resumable subagent and delivery obligation records on the source, including finished records. It clears these three queues only in the disposable session database copy. The result reports nonzero row counts under `backgroundSkipped`. Unsent work in these queues will not resume on the destination. Review it on the source before deciding whether to reschedule anything. Never run both schedulers against the same channels.

Queued inputs become terminal with a cancelled outcome on the destination. Active loops, heartbeats and goals are paused. Review them before resuming. Resuming a loop with /loop resume can fire it within about five seconds. Use /goal resume to resume a goal. Started or uncertain admissions and worker receipts remain intact. If a session reports interrupted work, check for side effects first. Only use `/discard` if Hermes offers it and you intend to abandon the unresolved turn.

See `Data/hermesagent2/migration/result.json` for `backgroundSkipped`. The CLI summary only shows history counts. Nonzero `session_admissions` counts are cancelled queued inputs. The `loop`, `heartbeat` and `goal` counts are paused records.

The cron job definitions and execution history still follow the Chart's schedule and delivery checks. The source delivery spool and dispatch hold marker stay on the source. Cron run receipts keep the original job snapshot and request ID. Kanban history keeps board and task identifiers without restoring launch hooks. Pending and running handoffs become failed (handoff). Outstanding room revocations (hosted_room_owed_revokes) stay on the source. Hermes Desktop group chats, including retained records of dissolved rooms, require a standalone profile. An upgrade can reopen a rejected import for a new, explicitly confirmed attempt. It does not retry automatically.

## Review the implementation

- [boot.py](migration/boot.py) implements read-only capture, SQLite checks, file request validation in `request_action`, ZIP export and restore, recovery journal replay, rejected requests and import rollback. A local export record, digest, application and profile generation must agree. Rejoining a rolled-back import also requires the retained generation. The previous profiles are kept separately.
- [shared.py](migration/shared.py) includes `pending_channels` for WhatsApp, Slack, Feishu and other adapters, `accept_settings` and `channels` for sender restrictions, plus job, skill and redacted review handling.
- [snapshot.py](migration/snapshot.py) filters the cross-app archive and checks space before extraction. The archive and selected payload each have a 5 GiB ceiling. The 100,000-file limit applies to selected files, with separate memory guards for the ZIP directory (500,000 entries, 96 MiB). Disk space and client timeouts may reduce the practical limit.
- [recovery.py](migration/recovery.py) runs under the profile owner before native validation. It archives matching failed requests without replaying them. It journals restoration of the previous destination profile if native validation fails. Preserve all failed copies until you have checked the result.
- Current charts supply their own migration/validate.py and receive hook. The image also stages the legacy validation modules for compatibility.
- [Tests](tests) use synthetic fixtures. The offline suite does not verify live channel delivery, Olares authentication or volume permissions in Kubernetes.

## Rebuild and test

Use the exact source commit linked in the Chart PR. The [Dockerfile](migration/Dockerfile) pins a multi-architecture Python base by digest. The OpenClaw activation step stages the terminal supervisor and [ttyd 1.7.7](https://github.com/tsl0922/ttyd/releases/tag/1.7.7) in a temporary volume. The Dockerfile verifies the upstream SHA-256 hashes. The application does not download ttyd at startup. The commands below run from the repository root with Docker Buildx and Linux containers. The release uses the same build inputs with a registry output for both architectures.

```sh
curl -fL https://github.com/tsl0922/ttyd/releases/download/1.7.7/ttyd.x86_64 -o migration/ttyd-amd64
curl -fL https://github.com/tsl0922/ttyd/releases/download/1.7.7/ttyd.aarch64 -o migration/ttyd-arm64
REV=$(git rev-parse HEAD)
EPOCH=$(git show -s --format=%ct "$REV")
docker buildx build --platform linux/amd64 --provenance=false --build-arg REVISION="$REV" --build-arg SOURCE_DATE_EPOCH="$EPOCH" --load -t agent-migration:local migration
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges --user 1000:1000 --tmpfs /tmp:rw,nosuid,nodev,mode=1777,size=8g -e STRESS=1 --memory 768m -e TMPDIR=/tmp -e SQLITE_TMPDIR=/tmp -v "$PWD/migration:/checks/migration:ro" -v "$PWD/tests:/checks/tests:ro" -w /checks --entrypoint sh agent-migration:local -ec 'for f in tests/*.py; do python3 -IB -X utf8 "$f"; done'
docker buildx build --platform linux/amd64,linux/arm64 --provenance=false --build-arg REVISION="$REV" --build-arg SOURCE_DATE_EPOCH="$EPOCH" --output type=oci,dest=agent-migration.tar,rewrite-timestamp=true migration
```

Verify the published revision label and compare the Python files under `/migration` byte for byte with the checkout. Registry re-encoding and BuildKit versions can change manifest digests. Use the pinned mirror digest in the Chart when deploying.

## Chart release checks

Run the chart checks in a workspace containing both chart directories. The engine-only test suite does not run these checks. Run the two-UID handoff separately.

1. Run python3 checks/test_gateway.py against the actual OpenClaw validator.
2. Build and mirror the reviewed migration image before changing either chart pin.
3. Pin both receive and activate containers in both charts to the same mirrored digest.
4. Run python3 checks/check_pins.py before packaging. The check runs both linux/amd64 and linux/arm64 variants of the pinned image without network access inside its container. Docker may pull the pinned image if absent. A failed check blocks release.
5. Run the two-UID check below. A skipped case does not count as a pass.

The CLI can time out while the application continues validating. Check market state and migration/result.json before attempting another operation. A client timeout alone does not indicate a rejected import.

## Two-UID handoff check

From the repository root, run this after building the local image. Both containers use the same temporary volume. This checks recovery with a mode 0600 Files upload and does not require root.

```sh
set -eu
vol=$(docker volume create)
trap 'docker volume rm "$vol"' EXIT
for step in receive validate; do
  uid=1000
  if [ "$step" = validate ]; then uid=10000; fi
  docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
    --user "$uid:10000" -v "$vol:/tmp" -v "$PWD/migration:/checks/migration:ro" \
    -v "$PWD/tests:/checks/tests:ro" --entrypoint python3 agent-migration:local \
    -IB /checks/tests/dual_uid.py "$step"
done
```

## User guides

- en-US  [OpenClaw](docs/clawdbot-en-US.md) · [Hermes Agent](docs/hermesagent-en-US.md)
- zh-CN  [OpenClaw](docs/clawdbot-zh-CN.md) · [Hermes Agent](docs/hermesagent-zh-CN.md)
- ja-JP  [OpenClaw](docs/clawdbot-ja-JP.md) · [Hermes Agent](docs/hermesagent-ja-JP.md)
- de-DE  [OpenClaw](docs/clawdbot-de-DE.md) · [Hermes Agent](docs/hermesagent-de-DE.md)
- es-ES  [OpenClaw](docs/clawdbot-es-ES.md) · [Hermes Agent](docs/hermesagent-es-ES.md)
- fr-FR  [OpenClaw](docs/clawdbot-fr-FR.md) · [Hermes Agent](docs/hermesagent-fr-FR.md)
- it-IT  [OpenClaw](docs/clawdbot-it-IT.md) · [Hermes Agent](docs/hermesagent-it-IT.md)
