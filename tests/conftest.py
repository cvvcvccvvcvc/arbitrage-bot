"""Real dependencies, isolated credentials/files, and no Python network I/O."""

from pathlib import Path
import socket
import sys
import tempfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
pytest_plugins = ["pytester"]

_network_attempts = []
_guard_active = True
_session_patch = pytest.MonkeyPatch()
_session_files = None


def _deny_network(event, args):
    # Allow local capability probes (urllib3) and asyncio's AF_UNIX wake-up pipe;
    # block outbound operations, including saved socket references and DNS.
    if not _guard_active:
        return
    if event in {"socket.connect", "socket.sendto", "socket.sendmsg"}:
        forbidden = args[0].family in (socket.AF_INET, socket.AF_INET6)
    else:
        forbidden = event in {
            "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr",
            "socket.getnameinfo",
        }
    if forbidden:
        _network_attempts.append(event)
        raise RuntimeError(f"Network access is disabled in tests: {event}")


sys.addaudithook(_deny_network)


def _isolate_environment(patch, directory):
    # Replace inherited values before collection and again for every test.
    values = {
        "PYTHON_DOTENV_DISABLED": "1",
        "BINANCE_API_KEY": "test-key",
        "BINANCE_API_SECRET": "test-secret",
        "PRIVATE_KEY": "0x" + "01" * 32,
        "pair": "THEUSDC",
        "CAPITAL_TARGETS_PATH": str(directory / "capital_targets.json"),
        "DEPOSIT_RATIO_CHECKS_PATH": str(directory / "deposit_ratio_checks.jsonl"),
        "ACTION_STATE_PATH": str(directory / "pending_action.json"),
        "OPERATIONAL_JOURNAL_PATH": str(directory / "operational_journal.sqlite3"),
        **{f"{network}_RPC": "https://rpc.invalid" for network in ("BSC", "BASE", "SONIC")},
    }
    for key, value in values.items():
        patch.setenv(key, value)


def pytest_sessionstart(session):
    global _session_files
    _session_files = tempfile.TemporaryDirectory(prefix="arbitrage-pytest-")
    _isolate_environment(_session_patch, Path(_session_files.name))


@pytest.fixture(autouse=True)
def isolated_test_environment(monkeypatch, tmp_path):
    _isolate_environment(monkeypatch, tmp_path)
    attempts_before = len(_network_attempts)
    yield
    assert len(_network_attempts) == attempts_before, "Test attempted forbidden network I/O"


def pytest_sessionfinish(session, exitstatus):
    global _guard_active
    if _network_attempts:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        if reporter:
            reporter.write_sep("!", "Forbidden network I/O: " + ", ".join(sorted(set(_network_attempts))))
    _session_patch.undo()
    if _session_files is not None:
        _session_files.cleanup()
    _guard_active = False
