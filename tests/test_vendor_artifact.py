import json
from pathlib import Path


def test_vendor_notice_identifies_the_locked_ui_package() -> None:
    web = Path(__file__).resolve().parents[1] / "web"
    lock = json.loads((web / "package-lock.json").read_text(encoding="utf-8"))
    name = "@devin/ds-kit"
    package = lock["packages"][f"node_modules/{name}"]
    archive = web / package["resolved"].removeprefix("file:")
    notice = archive.with_name("README.md")

    assert archive.is_file()
    assert notice.is_file()
    text = notice.read_text(encoding="utf-8")
    assert f"`{archive.name}`" in text
    assert f"`{name}@{package['version']}`" in text
