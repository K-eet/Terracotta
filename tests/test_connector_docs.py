import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture
def connector_examples() -> tuple[str, list[str]]:
    shell = shutil.which("sh")
    if shell is None:
        pytest.skip("POSIX shell is unavailable")
    guide = Path(__file__).resolve().parents[1] / "docs" / "MAILBOX_CONNECTORS.md"
    examples = re.findall(
        r"^```sh\n(.*?)^```$", guide.read_text(encoding="utf-8"), re.M | re.S
    )
    assert examples
    return shell, examples


def test_connector_guide_shell_examples_are_valid(
    connector_examples: tuple[str, list[str]],
) -> None:
    shell, examples = connector_examples
    for example in examples:
        result = subprocess.run(
            [shell, "-n"], input=example, text=True, capture_output=True, check=False
        )
        assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("source", ["synthetic", "graph", "gmail"])
def test_connector_smoke_check_matches_source_not_thread_count(
    connector_examples: tuple[str, list[str]], source: str
) -> None:
    shell, examples = connector_examples
    snippet = next((block for block in examples if "check_source()" in block), "")
    assert snippet, "Guide must show how to verify the configured source"
    definition, _, _ = snippet.partition("\ncheck_source synthetic")
    script = (
        "python=$1\nactual=$2\n"
        'python3() { "$python" "$@"; }\n'
        'curl() { printf \'{"source":"%s","thread_count":250}\' "$actual"; }\n'
        + definition
        + '\ncheck_source "$3"'
    )
    for expected in ("synthetic", "graph", "gmail"):
        result = subprocess.run(
            [shell, "-c", script, "sh", sys.executable, source, expected],
            text=True,
            capture_output=True,
            check=False,
        )
        assert (result.returncode == 0) == (source == expected), result.stderr
