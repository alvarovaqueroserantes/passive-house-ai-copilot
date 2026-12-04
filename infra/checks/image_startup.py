"""Offline image check: real application import with an old mounted data volume.

Run inside an expendable container, never the running service. This deliberately
places an incompatible loader in the mutable data root, as an old volume can do.
It uses no model credentials, network, user workbook or production database.
"""
from __future__ import annotations

from pathlib import Path


def main() -> None:
    import os
    import sys

    if os.environ.get("PLATFORM_IMAGE_SMOKE") != "1":
        raise SystemExit("Requires PLATFORM_IMAGE_SMOKE=1 in an expendable container")
    root = Path("/srv")
    mutable = root / "data"
    # Require an empty ephemeral root rather than risking a real mounted volume.
    if any(mutable.iterdir()):
        raise SystemExit("Image smoke requires an empty /srv/data tmpfs")
    stale = mutable / "load_bodye_extract.py"
    stale.write_text("raise RuntimeError('STALE_VOLUME_LOADER_IMPORTED')\n")
    os.environ["PLATFORM_DB_PATH"] = "/tmp/platform-image-smoke.sqlite3"
    os.environ["PLATFORM_IGNORE_DOTENV"] = "1"
    sys.path.insert(0, "/srv/ai-svc")

    from app import main as application
    import load_bodye_extract as loader

    assert application.app is not None
    assert Path(loader.__file__).resolve() == root / "runtime_data/load_bodye_extract.py"
    assert loader.ROOT == root / "bodye_extracted_data"
    assert callable(loader.sanitize_building)
    # Import success alone can hide a broken ROOT after relocating the module.
    assert loader.parse_manufacturers(), "BODYE manufacturer extract is unavailable"
    assert loader.parse_buildings(), "BODYE building extract is unavailable"
    print("IMAGE_STARTUP_OK: current loader selected; reference data readable")


if __name__ == "__main__":
    main()
