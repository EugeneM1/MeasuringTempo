"""docker-compose.yml: the collector's raw data must land in the folder that is
mounted from the host. Anything written elsewhere in the container is deleted
when the container is rebuilt, and raw data cannot be recorded again. Plain
text reading, like test_workflows.py, so no YAML package is needed."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def collector_service() -> list[str]:
    """The lines of the collector service, stripped, without comments."""
    lines, inside = [], False
    for line in (ROOT / "docker-compose.yml").read_text(encoding="utf-8").splitlines():
        if line.startswith("  ") and not line.startswith("   "):   # a service name
            inside = line.strip() == "collector:"
        elif inside and line.strip():
            lines.append(line.split(" #")[0].strip())
    return lines


def test_raw_dir_is_set_for_the_container_whatever_env_says():
    # "environment:" wins over "env_file:", so this overrides a laptop path
    # that .env may carry in TEMPO_RAW_DIR.
    assert "TEMPO_RAW_DIR: /app/data/raw" in collector_service()


def test_that_raw_dir_is_inside_the_folder_mounted_from_the_host():
    service = collector_service()
    assert "- ./data:/app/data" in service
    raw_dir = next(line for line in service if line.startswith("TEMPO_RAW_DIR:")).split(": ")[1]
    assert raw_dir.startswith("/app/data/")


def test_the_default_raw_dir_is_the_same_place_inside_the_image():
    # Without the override the collector writes to data/raw relative to the
    # image's WORKDIR. The two must agree, or setting the variable would
    # move the data away from where a run without it puts it.
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "WORKDIR /app" in dockerfile
