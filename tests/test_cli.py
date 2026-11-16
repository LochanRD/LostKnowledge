from typer.testing import CliRunner

from lostknowledge.cli import app

runner = CliRunner()


def test_import_then_status(tmp_path, export_path):
    home = str(tmp_path / "home")
    r = runner.invoke(app, ["import", str(export_path), "--home", home])
    assert r.exit_code == 0, r.output
    assert "New videos: 4" in r.output
    assert "collection(s)" in r.output

    r = runner.invoke(app, ["import", str(export_path), "--home", home])
    assert "Already imported" in r.output

    r = runner.invoke(app, ["status", "--home", home])
    assert r.exit_code == 0, r.output
    assert "Videos:  4" in r.output
    assert "metadata" in r.output and "pending 4" in r.output
    assert "2020-01-17 → 2026-11-03" in r.output


def test_bad_file_exits_nonzero(tmp_path):
    bad = tmp_path / "x.json"
    bad.write_text('{"Profile": {}}')
    r = runner.invoke(app, ["import", str(bad), "--home", str(tmp_path / "h")])
    assert r.exit_code == 1
    assert "no favorites or likes found" in r.output
