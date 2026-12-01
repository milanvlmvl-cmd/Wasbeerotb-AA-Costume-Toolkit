import subprocess
import sys

import pytest

from aacm import __version__
from aacm.cli import main


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"aacm {__version__}"


def test_no_command_prints_help(capsys):
    assert main([]) == 0
    assert "usage: aacm" in capsys.readouterr().out


def test_module_entry_point():
    out = subprocess.run(
        [sys.executable, "-m", "aacm", "--version"], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == f"aacm {__version__}"
