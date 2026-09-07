"""Check the shared isolation in fresh pytest processes, including caught errors."""

from pathlib import Path

import pytest


CONFTEST = Path(__file__).with_name("conftest.py")


@pytest.mark.parametrize("phase", ["collection", "test"])
def test_network_attempt_fails_even_when_application_catches_it(pytester, phase):
    pytester.makeconftest(CONFTEST.read_text())
    attempt = """
import socket

def caught_attempt():
    with socket.socket() as connection:
        try:
            connection.connect(("127.0.0.1", 1))
        except Exception:
            pass
"""
    if phase == "collection":
        attempt += "\ncaught_attempt()\n\ndef test_result():\n    pass\n"
    else:
        attempt += "\ndef test_result():\n    caught_attempt()\n"
    pytester.makepyfile(attempt)

    result = pytester.runpytest_subprocess("-q", timeout=10)

    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(["*Forbidden network I/O: socket.connect*"])


def test_session_uses_real_libraries_and_isolates_inherited_environment(pytester, monkeypatch):
    pytester.makeconftest(CONFTEST.read_text())
    monkeypatch.setenv("PRIVATE_KEY", "inherited-key-must-not-reach-test")
    monkeypatch.setenv("CAPITAL_TARGETS_PATH", "/shared/must-not-be-read.json")
    monkeypatch.delenv("PYTHON_DOTENV_DISABLED", raising=False)
    pytester.makepyfile('''
import os
from pathlib import Path

import binance
import dotenv
import eth_abi
import web3

# These checks run at collection, before function-scoped fixtures can help.
assert os.environ["PRIVATE_KEY"] == "0x" + "01" * 32
assert os.environ["CAPITAL_TARGETS_PATH"] != "/shared/must-not-be-read.json"
assert os.environ["PYTHON_DOTENV_DISABLED"] == "1"
assert all(Path(module.__file__).is_file() for module in (binance, dotenv, eth_abi, web3))

def test_isolated_state(tmp_path):
    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text("PRIVATE_KEY=must-not-be-loaded\\n")
    assert dotenv.load_dotenv(dotenv_file, override=True) is False
    assert os.environ["PRIVATE_KEY"] == "0x" + "01" * 32
    assert Path(os.environ["CAPITAL_TARGETS_PATH"]).parent == tmp_path
    assert Path(os.environ["DEPOSIT_RATIO_CHECKS_PATH"]).parent == tmp_path
''')

    result = pytester.runpytest_subprocess("-q", timeout=10)

    result.assert_outcomes(passed=1)
    assert result.ret == pytest.ExitCode.OK
