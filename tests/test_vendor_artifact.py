from pathlib import Path


def test_web_does_not_ship_the_private_design_kit() -> None:
    web = Path(__file__).resolve().parents[1] / "web"
    archive = "devin-ds-kit.tgz"
    assert not (web / "vendor" / archive).exists()
    for name in ("package.json", "package-lock.json"):
        manifest = (web / name).read_text(encoding="utf-8")
        assert "@devin/ds-kit" not in manifest, name
        assert archive not in manifest, name
