#!/usr/bin/env python3
"""Fail-fast checks for stateful production configuration.

The compose file can start with an empty off-site backup command because the
backend reports that state as a degradation.  That is useful for local/dev
diagnostics but unsafe as a production promotion gate: a deploy must not replace
the known-good container while its only copy remains on the same disk.

This checker reads a dotenv file without printing values.  It is intentionally
stdlib-only so the VPS can run it before the application image is pulled.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if value and value[0] in "\"'" and value[-1:] == value[0]:
            value = value[1:-1]
        values[key] = value
    return values


def validate(env_file: Path, secrets_file: Path | None = None) -> list[str]:
    if not env_file.exists():
        return [f"production env file is missing: {env_file}"]
    values = _dotenv(env_file)
    errors: list[str] = []
    if values.get("PLATFORM_BACKUP_AUTO", "1").lower() in {"0", "false", "no"}:
        errors.append("PLATFORM_BACKUP_AUTO disables the required production backup")
    if not values.get("PLATFORM_BACKUP_PUSH_CMD", "").strip():
        errors.append("PLATFORM_BACKUP_PUSH_CMD is not configured")
    if not values.get("PLATFORM_BACKUP_REMOTE", "").strip():
        errors.append("PLATFORM_BACKUP_REMOTE is not configured")
    if secrets_file is not None and not secrets_file.exists():
        errors.append(f"off-site backup credentials are missing: {secrets_file}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--secrets-file", type=Path)
    args = parser.parse_args(argv)
    errors = validate(args.env_file, args.secrets_file)
    if errors:
        print("production configuration is not ready:")
        for error in errors:
            print(f"- {error}")
        return 1
    print("production configuration: backup destination and credentials are configured")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
