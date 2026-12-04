#!/usr/bin/env bash
#
# Copy the backup directory somewhere the production box cannot destroy.
#
# `app/backup.py` runs this with the backup directory as the final argument, and
# without a shell — see PLATFORM_BACKUP_PUSH_CMD. It reports `pushed: true|false` into
# the backup report and /ops/backup, so a failure here is visible rather than
# silent.
#
# WHY THIS MATTERS MORE THAN IT LOOKS. Production is the Contabo VPS
# (docs/deployment.md), and it holds the only copy of data/arx.sqlite3 —
# conversations, the Evidence Ledger, projects, the uploads registry — and of
# ai-svc/data/uploads, the clients' own PHPP workbooks. `app/backup.py` writes its
# snapshots to data/backups, ON THE SAME DISK, which survives a mistake and does
# not survive the disk. This script is the step that makes the copy independent.
#
# WHY GOOGLE DRIVE AND NOT R2 OR B2. The Workspace subscription is already paid
# and already holds far more than this payload, so it adds no vendor and no card;
# R2 and B2 both want a payment method on file even inside their free tiers. That
# is the reason, and it is the ONLY reason that still holds: the size argument
# that used to sit here ("1.2 GB, and only a 10 GB free tier fits it") died when
# the backup started copying blobs instead of their hard links — CLAUDE.md
# measures 567.6 MB over 89 names collapsing to 34.7 MB over 24 blobs, taking the
# whole payload to roughly 200 MB. Anything free fits 200 MB. Chosen 2026-09-02
# by the operator, with that correction on the table.
#
# The destination is one variable, so moving to R2 later is one line in .env and
# an `rclone config` — nothing in this file changes.

set -euo pipefail

SRC="${1:?usage: backup-push.sh <backup-dir>}"

# THE DESTINATION IS REQUIRED, AND THAT IS DELIBERATE.
#
# This line used to read `${PLATFORM_BACKUP_REMOTE:-gdrive:phcopilot-backups}`, with a
# comment claiming the default existed "so a missing variable does not silently
# push to the wrong place". It did the opposite. infra/.env.prod.example told the
# operator to create a remote named `r2`; this file fell back to one named
# `gdrive`. Two files, two destinations, each with a confident rationale for a
# different vendor — so a blank variable pushed to a name nobody had configured,
# or, worse, to one that existed for some other purpose.
#
# A backup destination is not a thing to guess. Unset means refuse: the exit code
# reaches `push_offsite`, which reports `pushed: false`, which surfaces as
# `backup_offsite_failing` on /api/health. Loud beats convenient.
REMOTE="${PLATFORM_BACKUP_REMOTE:-}"
if [ -z "$REMOTE" ]; then
    echo "PLATFORM_BACKUP_REMOTE is not set: refusing to guess where the backups go." >&2
    echo "Set it in infra/.env.prod (e.g. gdrive:phcopilot-backups) and redeploy." >&2
    exit 2
fi

# `sync` mirrors deletions, which is what we want: retention lives in
# app/backup.py (PLATFORM_BACKUP_KEEP snapshots) and the remote follows it rather than
# growing forever. Chosen by the operator 2026-09-02 over `copy`, with the cost
# stated: at PLATFORM_BACKUP_KEEP=7 and PLATFORM_BACKUP_INTERVAL_H=24 the remote is a
# SEVEN-DAY WINDOW. Corruption you do not notice within a week is corruption the
# remote has already mirrored away. If that window ever needs to be longer, raise
# PLATFORM_BACKUP_KEEP — the remote follows automatically — rather than switching to
# `copy`, which grows without bound unless the destination has a lifecycle rule.
#
# --checksum, not --size-only: two SQLite snapshots of the same database can have
# identical sizes and different contents, and a size comparison would skip the
# upload of a file that genuinely changed. Drive serves MD5s for binary files, so
# this costs a metadata read, not a re-download.
#
# --tpslimit: Drive's API throttles per project. Ten transactions a second is far
# under the quota and keeps a 220-file sync from tripping it.
exec rclone sync "$SRC" "$REMOTE" \
    --stats-one-line \
    --transfers 4 \
    --checksum \
    --tpslimit 10 \
    --drive-acknowledge-abuse=false

# ── restoring, which is the part nobody tests ────────────────────────────────
#
# A copy you have never restored is a hope, not a backup. `ai-svc/scripts/
# restore_drill.py` answers the question this script cannot: it pulls the newest
# snapshot, opens it read-only, runs PRAGMA integrity_check, asserts the tables
# the platform cannot re-derive are present, and compares row counts against the
# live database. Read-only throughout, safe against production.
#
#   python ai-svc/scripts/restore_drill.py --remote gdrive:phcopilot-backups
#
# Exit 0 = a restore from this snapshot would work. Run it once now, and once a
# quarter. `app/backup.py` already verifies a snapshot when it MAKES it; what it
# cannot know is whether the bytes survived the trip and whether you can get them
# back. That part is yours.
