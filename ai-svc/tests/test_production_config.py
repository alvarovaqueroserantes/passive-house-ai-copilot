from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra" / "checks"))

from production_config import validate  # noqa: E402


def test_validate_rejects_disabled_or_incomplete_offsite_backup(tmp_path: Path):
    env_file = tmp_path / ".env.prod"
    env_file.write_text(
        "PLATFORM_BACKUP_AUTO=0\n"
        "PLATFORM_BACKUP_PUSH_CMD=\n"
        "PLATFORM_BACKUP_REMOTE=\n",
        encoding="utf-8",
    )

    errors = validate(env_file, tmp_path / "rclone.conf")

    assert "PLATFORM_BACKUP_AUTO disables the required production backup" in errors
    assert "PLATFORM_BACKUP_PUSH_CMD is not configured" in errors
    assert "PLATFORM_BACKUP_REMOTE is not configured" in errors
    assert any("off-site backup credentials are missing" in error for error in errors)


def test_validate_accepts_complete_offsite_backup_configuration(tmp_path: Path):
    env_file = tmp_path / ".env.prod"
    secrets_file = tmp_path / "rclone.conf"
    env_file.write_text(
        "PLATFORM_BACKUP_AUTO=1\n"
        "PLATFORM_BACKUP_PUSH_CMD=/srv/infra/backup-push.sh\n"
        "PLATFORM_BACKUP_REMOTE=r2:platform-prod\n",
        encoding="utf-8",
    )
    secrets_file.write_text("[remote]\ntoken=placeholder\n", encoding="utf-8")

    assert validate(env_file, secrets_file) == []
