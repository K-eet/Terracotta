import re
from pathlib import Path


def test_repository_map_links_to_current_project_paths() -> None:
    root = Path(__file__).resolve().parents[1]
    architecture = (root / "ARCHITECTURE.md").read_text(encoding="utf-8")
    _, heading, contents = architecture.partition("## Repository map\n")
    assert heading, "Architecture guide needs a repository map"

    section = contents.split("\n## ", 1)[0]
    destinations = set(re.findall(r"\[[^\]]+\]\(([^)]+)\)", section))
    assert {"web/src/app", "api/main.py", "terracotta/agent"} <= destinations
    for destination in destinations:
        assert (root / destination).exists(), destination
