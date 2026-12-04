#!/usr/bin/env bash
#
# Copy the backup directory somewhere this instance cannot destroy.
#
# `PLATFORM_BACKUP_PUSH_CMD` points at a script like this one, and `app/backup.py`
# runs it with the backup directory as the final argument, without a shell.
# Copy this file, fill in the destination, make it executable, and set:
#
#     PLATFORM_BACKUP_PUSH_CMD=/srv/infra/backup-push.sh
#
# WHY THIS IS A SCRIPT AND NOT AN S3 CLIENT IN PYTHON. Adding boto3 to
# `requirements.lock.txt` puts a large dependency tree behind a nightly copy, and
# that lock file is the reason the published retrieval numbers describe a
# reproducible machine. A one-line `rclone` call does the same job, works with
# every provider, and keeps the credentials in the tool that owns them.
#
# WHAT TO PUSH TO. Measured 2026-08-24: the whole backup directory is 1.2 GB
# (7 SQLite snapshots 704 MB, uploads 541 MB, corpus 17 MB); the newest snapshot
# alone is ~660 MB. Two free tiers cover that comfortably:
#
#   Cloudflare R2  — 10 GB free, egress $0 at ANY volume, per-bucket `eu`
#                    jurisdiction. Egress being free is what makes a RESTORE
#                    affordable, which is the half of "backup" everyone forgets.
#   Backblaze B2   — 10 GB free, EU Central (Amsterdam), free egress up to 3x
#                    stored per month — about two full restores here.
#
# Either is configured once with `rclone config`. Neither needs this file to
# change.

set -euo pipefail

SRC="${1:?usage: backup-push.sh <backup-dir>}"

# ── fill this in ──────────────────────────────────────────────────────────────
REMOTE="${PLATFORM_BACKUP_REMOTE:-r2:phcopilot-backups}"

# `sync` mirrors deletions, which is what you want: the retention policy lives in
# app/backup.py (PLATFORM_BACKUP_KEEP snapshots) and the remote should follow it
# rather than growing forever. If you would rather the remote NEVER forget, use
# `copy` instead and set a lifecycle rule on the bucket.
exec rclone sync "$SRC" "$REMOTE" \
    --stats-one-line \
    --transfers 4 \
    --checksum

# ── restoring, which is the part nobody tests ────────────────────────────────
#
# A copy you have never restored is a hope, not a backup. Do this once, now, and
# then once a quarter — it takes ten minutes:
#
#   rclone copy r2:phcopilot-backups/db /tmp/restore-drill
#   sqlite3 /tmp/restore-drill/arx.sqlite3.<stamp> "PRAGMA integrity_check;"
#   sqlite3 /tmp/restore-drill/arx.sqlite3.<stamp> \
#       "SELECT COUNT(*) FROM conversations; SELECT COUNT(*) FROM messages;"
#
# `app/backup.py` already runs `PRAGMA integrity_check` and compares row counts
# against the live database when it MAKES the snapshot, so a corrupt snapshot
# never gets written. What it cannot know is whether the bytes survived the trip
# and whether you can actually get them back. That part is yours.
