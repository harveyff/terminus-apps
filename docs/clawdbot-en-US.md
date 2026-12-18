# OpenClaw 2026.12.13 — Upgrade, backup, restore and rollback guide

Requires Olares 1.12.8 or later. Users on 1.12.7 must upgrade Olares first to receive this update.

**Your original data stays in place even if migration fails.** The new version uses a separate copy. New chats and edits never sync back to the old version. Deleting app data during uninstall can erase both copies.

**Before you upgrade**
Open `Data/clawdbot/` in Files. All paths below start there. Back up the app data outside this folder, securely record your settings and keep the old installer. Leave space for both copies. Upgrade the main installation first, then each clone separately. For each clone use its own ID folder under `Data/`.

**After the first start**
The app reads `config/` in read-only mode and copies supported chats, memory, workspace files, credentials, scheduled tasks and custom skills from the default profile to `agent/live/`. It skips import if a new profile already exists. Compatible channels and tasks keep their on/off state and may resume immediately. Check your old chats, paused items and conflicts. Send a test message with `default-chat`.

**If migration seems incomplete**
Open `migration/result.json` in Files and check `status`.

- `VERIFYING` means checks are running. Check again later. `IMPORTED` means the import succeeded. `historyStatus` = `NO_DATABASE` means there was no history database. Other data can still migrate.
- For `REJECTED`, keep the originals and check `reason`. Free disk space if needed. If the import is too large, back up externally before temporarily moving large or excess workspace files out. Allow room for metadata within 1 GiB and 20,000 entries. Stop and start the app after fixing the cause, then check the report again. Startup checks disk space and database integrity. If the app rejects the imported copy during validation, leave `agent/rejected/` untouched.
- If you see a database error, the report stays missing, you see `FRESH` despite having old data, or retrying fails, keep the app installed and leave database and journal files intact. Send only the status and reason to the maintainer. Never send secrets or backups.

**Return to the old app version**
If you have clones, keep the main installation and all clones installed. Ask the maintainer for an in-place recovery package that preserves their IDs. This update does not include one. Do not recreate clones.

Only follow these steps for a standalone installation with no clones.

1. Back up the new data and settings. Confirm you have a working copy of the old installer.
2. Uninstall with the option to keep app data. Stop if you cannot confirm the data will be kept.
3. Reinstall the old package, restore settings as needed and check an old chat. Activity from the new version stays separate.

**Other changes**
Open **OpenClaw CLI** from the Olares desktop. This private terminal runs Bash in the app container and can change settings, read credentials and install plugins. Run only trusted commands. Use the main OpenClaw entrance for chat. Check old terminal links, API endpoints, authentication and scripts. Tools run over SSH without root in `sandbox/`. Access to Home and External is optional.

Review WhatsApp pairing, Slack and Feishu settings. The old `node/`, `brew/` and `docker/` directories stay in place. Installed tools, images and volumes are skipped. Docker, Buildx and Compose are clients only. There is no bundled engine or host socket mount.

**Optional actions that keep the new app version**
Use Files to create a plain text file without a `.txt` extension. Submit one request per restart and check the result.

- **Export the new profile.** Write `backup` in `migration/backup`. Restart and check `migration/backup.json` for `BACKED_UP`. Save a secure copy of the ZIP named by `archive` outside the app. It contains credentials and excludes the sandbox, SSH identity keys and app settings. Keep your full backup too. The export covers up to 19,999 regular files and 1 GiB.
- **Restore that ZIP on the same installation.** Leave the original ZIP in `migration/` and keep the matching export record. In both the filename `migration/restore-HASH` and the file contents `restore HASH`, replace `HASH` with the full `sha256` from `migration/backup.json`. Restart and check `migration/restore.json` for `RESTORED` and a new `operation`. Each restore needs space for a separate copy of the previous profile under `agent/`. See `saved` for its folder name.
- **Undo the import and start with a clean profile.** Back up first. In both the filename `migration/rollback-ID` and the file contents `rollback ID`, replace `ID` with the full `id` from the successful import in `migration/result.json`. Restart and check that report for `ROLLED_BACK`. The imported profile stays in `agent/rolled-back/`.

If the request is invalid, duplicated or mismatched, check `migration/request-error.json`. Rejected files are renamed `rejected-…`. Keep your data, correct the issue and send one new request. If an interruption occurs during the switch, keep all files and restart to resume.

After undoing an import, the same installation can restore a ZIP from that same import. `saved` identifies the previous clean profile including later edits. `retained` identifies the imported profile preserved at undo. Check for a new `operation` rather than relying on an older receipt.

The `review` list covers channels, jobs and skills. `index` counts from 1 in `.migration-review/index.json` inside the backup ZIP. Never share the ZIP or private configuration.
