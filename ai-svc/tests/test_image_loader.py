"""A-18: executable loader code cannot be supplied by an old data volume."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]


from app import data as _bodye_data  # noqa: E402
import pytest
pytestmark = pytest.mark.skipif(
    not _bodye_data.BODYE_LOADER_AVAILABLE,
    reason="needs the BODYE reference loader, which is not part of the public copy",
)

def _layout(tmp_path: Path, *, bundled: bool) -> Path:
    service = tmp_path / "ai-svc"
    # `shutil.copy`, not copytree's default `copy2`: these tests need the code,
    # not its metadata, and `copy2` also copies xattrs. Measured 2026-09-30 in
    # the gate image on a macOS checkout: a DLP agent's `com.dgagent.filedet`
    # xattr reads back as EIO through virtiofs, which `shutil._copyxattr` does
    # not ignore, so all three tests below failed on 139 files.
    shutil.copytree(REPO / "ai-svc/app", service / "app", copy_function=shutil.copy,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    mutable = tmp_path / "data"
    mutable.mkdir()
    if bundled:
        mutable.joinpath("load_bodye_extract.py").write_text(
            "raise RuntimeError('STALE_VOLUME_LOADER_IMPORTED')\n", encoding="utf-8")
        destination = tmp_path / "runtime_data"
        destination.mkdir()
    else:
        destination = mutable
    shutil.copyfile(REPO / "data/load_bodye_extract.py", destination / "load_bodye_extract.py")
    extract = tmp_path / "bodye_extracted_data"
    extract.mkdir()
    extract.joinpath("manufacturers.csv").write_text(
        "slug,manufacturer,component_count,component_types\nfixture,Fixture,1,window\n",
        encoding="utf-8")
    return service


@pytest.mark.parametrize("bundled", [True, False], ids=["old-volume", "source-checkout"])
def test_actual_data_import_selects_current_loader_and_keeps_extract_root(tmp_path, bundled):
    service = _layout(tmp_path, bundled=bundled)
    expected = "runtime_data" if bundled else "data"
    probe = (
        "from pathlib import Path; from app import data; import load_bodye_extract as loader; "
        f"assert Path(loader.__file__).parent.name == {expected!r}; "
        "assert loader.parse_manufacturers()[0]['slug'] == 'fixture'; "
        "row = {'n50_ach': -1}; data.sanitize_building(row); "
        "assert row['n50_ach'] is None; print('CURRENT_LOADER_OK')"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe], cwd=service, capture_output=True, text=True,
        env={**os.environ, "PLATFORM_IGNORE_DOTENV": "1",
             "PLATFORM_DB_PATH": str(tmp_path / "isolated.sqlite3")}, timeout=45,
    )
    assert result.returncode == 0, result.stderr
    assert "CURRENT_LOADER_OK" in result.stdout


def test_broken_bundled_loader_is_not_hidden_by_checkout_fallback(tmp_path):
    service = _layout(tmp_path, bundled=True)
    (tmp_path / "runtime_data/load_bodye_extract.py").write_text(
        "raise RuntimeError('BROKEN_IMAGE_LOADER')\n", encoding="utf-8")
    shutil.copyfile(REPO / "data/load_bodye_extract.py", tmp_path / "data/load_bodye_extract.py")
    result = subprocess.run(
        [sys.executable, "-c", "from app import data"], cwd=service,
        capture_output=True, text=True,
        env={**os.environ, "PLATFORM_IGNORE_DOTENV": "1",
             "PLATFORM_DB_PATH": str(tmp_path / "isolated.sqlite3")}, timeout=45,
    )
    assert result.returncode != 0
    assert "BROKEN_IMAGE_LOADER" in result.stderr


def test_image_bundles_loader_outside_persistent_volume():
    dockerfile = (REPO / "infra/ai-svc.Dockerfile").read_text(encoding="utf-8")
    copies = [line for line in dockerfile.splitlines()
              if line.startswith("COPY ") and "data/load_bodye_extract.py" in line]
    assert len(copies) == 1
    assert copies[0].split()[-1] == "runtime_data/load_bodye_extract.py"


def test_ci_runs_the_loaded_image_against_a_throwaway_old_volume():
    workflow = yaml.safe_load((REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["image"]["steps"]
    build = next(step for step in steps if "docker/build-push-action" in step.get("uses", ""))
    assert build["with"]["load"] is True
    assert build["with"]["push"] is False
    smoke = next(step["run"] for step in steps if "platform-image-startup.py" in step.get("run", ""))
    assert build["with"]["tags"] in smoke
    assert "--tmpfs /srv/data:" in smoke
    assert "--network none" in smoke
    assert "PLATFORM_IMAGE_SMOKE=1" in smoke
    assert "continue-on-error" not in next(step for step in steps if step.get("run") == smoke)


def test_deployment_checks_image_without_live_volumes_before_stopping_backend():
    workflow = yaml.safe_load((REPO / ".github/workflows/deploy.yml").read_text(encoding="utf-8"))
    step = next(s for s in workflow["jobs"]["build-and-deploy"]["steps"]
                if s.get("name") == "Deploy production")
    script = step["with"]["script"]
    check = script.index('/usr/local/bin/platform-image-startup.py')
    stop = script.index('stop backend')
    assert check < stop
    command = script[script.rfind('docker run', 0, check):check]
    assert '--tmpfs /srv/data:' in command
    assert '--network none' in command
    assert '-v ' not in command and '--mount ' not in command
    dockerfile = (REPO / "infra/ai-svc.Dockerfile").read_text(encoding="utf-8")
    assert 'infra/checks/image_startup.py /usr/local/bin/platform-image-startup.py' in dockerfile


def test_notification_has_scoped_github_incident_without_external_secret():
    workflow = yaml.safe_load((REPO / ".github/workflows/deploy.yml").read_text(encoding="utf-8"))
    job = workflow["jobs"]["notify-deploy-failure"]
    assert job["permissions"]["issues"] == "write"
    assert job["permissions"]["contents"] == "read"
    alert = next(step for step in job["steps"] if "github-script" in step.get("uses", ""))
    assert "notify-deploy-failure.cjs" in alert["with"]["script"]
    assert "if" not in alert  # never conditioned on the external webhook secret
    assert "continue-on-error" not in alert
