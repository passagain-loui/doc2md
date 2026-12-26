"""The gate, the build scripts and the frozen entry point."""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(relative: str):
    name = "tool_" + Path(relative).stem
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell gate")
def test_the_gate_fails_a_check_that_never_ran():
    script = (ROOT / "tools" / "verify.ps1").read_text(encoding="utf-8-sig")
    function = re.search(r"function Invoke-Check \{.*?\n\}", script, re.S).group()
    code = f"""
$ErrorActionPreference = 'Continue'
$failures = New-Object System.Collections.Generic.List[string]
{function}
Invoke-Check -Name good -Body {{ cmd /c exit 0 }}
Invoke-Check -Name missing -Body {{ no-such-command-anywhere }}
Invoke-Check -Name nothing -Body {{ }}
Invoke-Check -Name throws -Body {{ throw 'broken' }}
Invoke-Check -Name bad -Body {{ cmd /c exit 3 }}
Invoke-Check -Name good2 -Body {{ cmd /c exit 0 }}
Write-Host "FAILED=$($failures -join ',')"
"""
    done = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", code], capture_output=True, text=True, timeout=60)
    assert "FAILED=missing,nothing,throws,bad" in done.stdout, done.stdout + done.stderr


def test_every_runtime_requirement_is_checked_before_a_build(monkeypatch):
    build_exe = _load("build_exe.py")
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    missing = {name.lower() for name in build_exe._missing_requirements()}
    wanted = {
        re.match(r"[A-Za-z0-9-]+", line).group().lower()
        for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    }
    assert wanted <= missing


def test_build_runs_from_the_project_folder(monkeypatch, tmp_path):
    build = _load("build.py")
    calls = []
    monkeypatch.setattr(build.subprocess, "run",
                        lambda cmd, **kw: calls.append((cmd, kw)) or types.SimpleNamespace(returncode=0))
    monkeypatch.chdir(tmp_path)
    assert build.main() == 0
    assert all(Path(kw["cwd"]) == ROOT and Path(cmd[1]).is_absolute() for cmd, kw in calls)


def test_installer_version_comes_from_the_project_file(monkeypatch, tmp_path):
    tool = _load("build_installer.py")
    project = tmp_path / "pyproject.toml"
    monkeypatch.setattr(tool, "PYPROJECT", project)
    project.write_text('[tool.other]\nversion = "9.9.9"\n[tool.poetry]\nversion = "1.2.3"\n', encoding="utf-8")
    assert tool.read_version() == "1.2.3"
    project.write_text("[tool.poetry]\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        tool.read_version()


def test_installer_text_matches_what_the_installer_does(monkeypatch, tmp_path, capsys):
    tool = _load("build_installer.py")
    source = (ROOT / "build_installer.py").read_text(encoding="utf-8")
    assert "Token-Optimized" not in source and "user PATH" not in source
    monkeypatch.setattr(tool, "PAYLOAD_EXE", tmp_path / "none.exe")
    monkeypatch.setattr(sys, "argv", ["build_installer.py"])
    assert tool.main() == 2
    assert "build_exe.py --onedir" in capsys.readouterr().out


def test_installer_script_is_safe_to_run_from_downloads_and_over_an_old_version():
    script = (ROOT / "setup_builder.iss").read_text(encoding="utf-8-sig")
    assert "Exec(ExpandConstant('{sys}\\taskkill.exe')" in script
    # The id existing installs have (Inno's default is AppName): another one
    # would install a second copy beside them.
    assert re.search(r"^AppId=doc2md$", script, re.M)
    assert re.search(r'\[InstallDelete\]\n(?:;.*\n)*Type: filesandordirs; Name: "\{app\}\\_internal"', script.replace("\r", ""))


def test_a_module_that_breaks_on_import_is_reported_not_fatal(monkeypatch, tmp_path, capsys):
    checks = _load("tools/verify_checks.py")
    package = tmp_path / "brokenpkg"
    (package / "sub").mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "sub" / "__init__.py").write_text("raise RuntimeError('no')", encoding="utf-8")
    import doc2md

    monkeypatch.setattr(doc2md, "__path__", [str(package)])
    monkeypatch.setattr(checks.importlib, "import_module", lambda name: (_ for _ in ()).throw(RuntimeError("no")))
    assert checks.check_imports() == 1
    assert "failed to import: ['doc2md.sub']" in capsys.readouterr().out


# ---------------------------------------------------------- regression tool


@pytest.fixture
def samples(tmp_path):
    folder = tmp_path / "samples"
    folder.mkdir()
    (folder / "a.txt").write_text("x", encoding="utf-8")
    return folder


def _convert(text, **meta):
    return lambda path, preset, timeout: (text, {"status": "Success", "quality": {}, **meta})


def test_a_carriage_return_is_no_change(samples):
    regress = _load("tools/regress.py")
    quiet = lambda *a: None  # noqa: E731
    first, _ = regress.run(samples, convert=_convert("one\rtwo\r\nthree"), out=quiet)
    regress.approve(samples, [], every=True, run_dir=first)
    second, verdicts = regress.run(samples, convert=_convert("one\rtwo\r\nthree"), out=quiet)
    assert verdicts[0].outcome == regress.SAME
    assert first != second  # two runs within a second keep their own folders
    assert regress.latest_run(samples) == second


@pytest.mark.parametrize("name", ["../outside", "a/../../outside", "C:/Windows/x"])
def test_only_files_of_the_run_can_be_approved(samples, name):
    regress = _load("tools/regress.py")
    run_dir, _ = regress.run(samples, convert=_convert("x"), out=lambda *a: None)
    for suffix in (".md", ".json"):
        (run_dir.parent / f"outside{suffix}").write_text("x", encoding="utf-8")
    with pytest.raises(SystemExit):
        regress.approve(samples, [name], run_dir=run_dir)
    assert not list(samples.rglob(".golden"))


def test_a_reason_with_line_breaks_stays_in_its_table_row(samples):
    regress = _load("tools/regress.py")
    text = regress.render_report(samples, "p", [regress.Verdict("a", regress.ERROR, reasons=["one\ntwo | three"])])
    assert text.splitlines()[-1] == "| a | ERROR |  | one two \\| three |"


def test_an_unknown_preset_is_refused_at_once(samples, capsys):
    regress = _load("tools/regress.py")
    with pytest.raises(SystemExit) as stop:
        regress.main(["--samples", str(samples), "run", "--preset", "Nope"])
    assert stop.value.code == 2
    assert "Balanced AI" in capsys.readouterr().err


# ------------------------------------------------------- frozen entry point


@pytest.mark.parametrize("argv, box", [
    (["doc2md.exe"], True), (["doc2md.exe", "gui"], True),
    (["doc2md.exe", "convert", "a.pdf"], False), (["doc2md.exe", "mcp"], False),
])
@pytest.mark.parametrize("has_stderr", [True, False])
def test_a_start_up_error_opens_a_box_only_for_the_window(monkeypatch, argv, box, has_stderr):
    entry = _load("doc2md_exe_entry.py")
    opened = []
    fake = types.ModuleType("PyQt6.QtWidgets")
    fake.QApplication = type("QApplication", (), {"__init__": lambda self, *a: None, "instance": staticmethod(lambda: None)})
    fake.QMessageBox = types.SimpleNamespace(critical=lambda *a, **k: opened.append("box"))
    monkeypatch.setitem(sys.modules, "PyQt6", types.ModuleType("PyQt6"))
    monkeypatch.setitem(sys.modules, "PyQt6.QtWidgets", fake)
    if not has_stderr:
        monkeypatch.setattr(sys, "stderr", None)
    with pytest.raises(SystemExit) as stop:
        entry.report_fatal(RuntimeError("broke"), argv)
    assert stop.value.code == 1
    assert bool(opened) is box
