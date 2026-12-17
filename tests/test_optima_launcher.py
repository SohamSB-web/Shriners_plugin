# -*- coding: utf-8 -*-
"""The batch file QTM starts for the C3D export must find Python and the session, then leave no window."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

if sys.platform != "win32":
    pytest.skip("Windows batch file", allow_module_level=True)

TEMPLATES = (Path(__file__).resolve().parents[1] / "Shriners_Gait_Model_PAF_v1.0" / "Shriners_Gait_Model_PAF_v1.0"
             / "Templates")
PROFILE = "User (Gait Lab) & Co"  # characters that break unquoted batch paths


@pytest.fixture
def layout(tmp_path):
    """A plugin folder without patient data, and a home folder whose environments are stand-ins."""
    templates = tmp_path / "plugin copy" / "PAF" / "PAF" / "Templates"
    session = tmp_path / "Data (2026) & more" / "session 1"
    home = tmp_path / PROFILE
    for folder in (templates, session, home):
        folder.mkdir(parents=True)
    (session / "session.xml").write_text("<Session/>")
    shutil.copyfile(TEMPLATES / "prepare_optima_export.bat", templates / "prepare_optima_export.bat")
    (templates / "prepare_optima_export.py").write_text(
        "import os, sys; from pathlib import Path\n"
        "ran = Path(__file__).with_name('ran.txt'); tmp = ran.with_suffix('.tmp')\n"
        "tmp.write_text('|'.join(['RAN', os.environ['PATH'].split(';')[0], sys.argv[1], str(sys.stdout)]), encoding='utf-8')\n"
        "os.replace(tmp, ran)")
    return tmp_path / "plugin copy", session, home


def environment(folder, works=True):
    """A folder whose python.exe is real (a venv redirector) or present but unusable."""
    if works:
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", "--system-site-packages", str(folder)], check=True)
        for name in ("python.exe", "pythonw.exe"):
            shutil.copyfile(folder / "Scripts" / name, folder / name)
        shutil.copyfile(folder / "pyvenv.cfg", folder.parent / "pyvenv.cfg")
    else:
        folder.mkdir(parents=True)
        for name in ("python.exe", "pythonw.exe"):
            (folder / name).write_bytes(b"not a program")
    return folder


def launch(layout, argument=None, folder=None, **extra):
    plugin, session, home = layout
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "CONDA"))}
    env.update(USERPROFILE=str(home), LOCALAPPDATA=str(home / "Local"), ProgramData=str(home / "ProgramData"),
               SHRINERS_NO_PAUSE="1", **extra)
    bat = plugin / "PAF" / "PAF" / "Templates" / "prepare_optima_export.bat"
    # QTM quotes every argument of Settings.paf, and may start in its own program folder.
    passed = f' "{session if argument is None else argument}"' if argument != "" else ""
    result = subprocess.run(f'"cmd.exe" "/D" "/C" "{bat}"{passed}', cwd=folder or plugin, env=env,
                            capture_output=True, text=True, timeout=60)
    # The script runs on its own, without a window, after the batch file has ended.
    ran, deadline = bat.with_name("ran.txt"), time.monotonic() + (20 if result.returncode == 0 else 1)
    while not ran.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    result.ran = ran.read_text(encoding="utf-8").split("|") if ran.exists() else None
    ran.unlink(missing_ok=True)
    return result


def test_marker_is_used(layout, tmp_path):
    chosen = environment(tmp_path / "chosen" / "python-example")
    (layout[0] / ".env.python-example").write_text(f"{chosen}\n")
    result = launch(layout)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.ran[1] == str(chosen) and "NOTE" not in result.stdout
    assert result.ran[3] == "None"  # pythonw: no console


def test_new_worktree_without_marker_finds_the_shared_environment(layout):
    shared = environment(layout[2] / "anaconda3" / "envs" / "python-example")
    result = launch(layout)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.ran[1:3] == [str(shared), str(layout[1] / "session.xml")]
    assert "pre.bat has not been run in this folder" in result.stdout


def test_session_folder_does_not_depend_on_where_qtm_starts(layout):
    environment(layout[2] / "anaconda3" / "envs" / "python-example")
    for options in ({}, {"argument": f"{layout[1]}\\"}, {"argument": "", "folder": layout[1]}):
        result = launch(layout, **options)
        assert result.returncode == 0, result.stdout + result.stderr
        assert Path(result.ran[2]).resolve() == (layout[1] / "session.xml").resolve()


def test_missing_session_is_explained(layout):
    environment(layout[2] / "anaconda3" / "envs" / "python-example")
    result = launch(layout, argument="")
    assert result.returncode == 1 and result.ran is None
    assert f'No session.xml was found in: "{layout[0]}"' in result.stdout and "reopen the project" in result.stdout


def test_paf_passes_the_session_folder():
    paf = (TEMPLATES.parent / "Settings.paf").read_text(encoding="utf-8")
    assert "prepare_optima_export.bat', '$WorkingDirectory$']" in paf


def test_stale_marker_falls_back(layout):
    (layout[0] / ".env.python-example").write_text("C:\\gone\\python-example\n")
    shared = environment(layout[2] / "miniconda3" / "envs" / "python-example")
    result = launch(layout)
    assert result.returncode == 0 and result.ran[1] == str(shared)
    assert "saved by pre.bat is missing" in result.stdout


def test_unusable_environment_is_not_accepted(layout):
    environment(layout[2] / "anaconda3" / "envs" / "python-example", works=False)
    result = launch(layout)
    assert result.returncode == 1 and result.ran is None
    assert str(layout[0] / "pre.bat") in result.stdout
    assert str(layout[0] / ".env.python-example") in result.stdout
