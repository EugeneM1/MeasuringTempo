"""The snapshot-health workflow is started by name: it runs when the workflow
called "Daily market snapshot" completes. If that name is ever changed in
one file and not the other, GitHub reports no error; the health check just
never runs again. This keeps the two files in step. Plain text reading, so
no YAML package is needed."""

from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def workflow_name(path: Path) -> str:
    """The value of the top-level name: line."""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("name:"):
            return line.removeprefix("name:").strip().strip("\"'")
    raise AssertionError(f"{path} has no top-level name: line")


def test_snapshot_health_waits_for_the_daily_snapshot_workflow_by_its_real_name():
    daily = workflow_name(WORKFLOWS / "daily-snapshot.yml")
    health = (WORKFLOWS / "snapshot-health.yml").read_text(encoding="utf-8")
    assert f'workflows: ["{daily}"]' in health


def test_snapshot_health_cannot_write_to_the_repo():
    health = (WORKFLOWS / "snapshot-health.yml").read_text(encoding="utf-8")
    assert "contents: read" in health and "contents: write" not in health
