"""Local socket behavior relevant to stopping and restarting the demo."""

import os
import socket

import pytest

from scripts.run_demo import port_available


def test_active_listener_is_not_available():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        assert not port_available(listener.getsockname()[1])


@pytest.mark.skipif(os.name == "nt", reason="POSIX TIME_WAIT/reuse semantics")
def test_closed_server_can_be_restarted_while_connections_are_in_time_wait():
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(2)
        port = listener.getsockname()[1]
        with socket.create_connection(("127.0.0.1", port), timeout=2) as client:
            connection, _ = listener.accept()
            with connection:
                connection.shutdown(socket.SHUT_WR)
                assert client.recv(1) == b""
    assert port_available(port)


@pytest.mark.skipif(os.name != "posix", reason="Bash local model launcher")
def test_local_ai_pairs_server_and_client_key_without_regeneration(tmp_path, monkeypatch):
    import shutil
    import subprocess
    from pathlib import Path

    script_dir = tmp_path / "scripts"
    script_dir.mkdir()
    executable = script_dir / "local_ai.sh"
    shutil.copy2(Path(__file__).resolve().parents[1] / "scripts" / executable.name, executable)
    server = tmp_path / "model-server"
    server.write_text('#!/bin/sh\nwhile [ "$1" != "--api-key-file" ]; do shift; done\ntest -s "$2"\n')
    server.chmod(0o700)
    monkeypatch.setenv("LLAMA_SERVER", str(server))
    monkeypatch.setenv("GGUF_MODEL", str(tmp_path / "model.gguf"))
    subprocess.run([executable, "model"], check=True)
    key_file = tmp_path / ".local" / "llm.key"
    original = key_file.read_bytes()
    assert key_file.stat().st_mode & 0o077 == 0
    subprocess.run([executable, "model"], check=True)
    assert key_file.read_bytes() == original
    (script_dir / "check_routes.py").write_text(
        "import os, sys\nfrom pathlib import Path\n"
        "assert sys.argv[1:] == ['--configured-provider']\n"
        "assert os.environ['LLM_API_KEY'] == Path('.local/llm.key').read_text().strip()\n"
        "assert os.environ['LLM_BASE_URL'] == 'http://127.0.0.1:8081/v1'\n"
    )
    subprocess.run([executable, "check"], check=True)


@pytest.mark.parametrize(
    "variation,require_model,expected",
    [
        ({"correct_actions": 1}, False, False),
        ({"correct_intents": 1}, True, False),
        ({"fallbacks": 1}, True, False),
        ({"sources": {"mock": 2}}, True, False),
        ({}, True, True),
        ({"sources": {"mock": 2}}, False, True),
    ],
)
def test_evaluation_requires_correct_actions_and_intents(variation, require_model, expected):
    from scripts.check_routes import passed

    report = {
        "cases": 2,
        "correct_actions": 2,
        "correct_intents": 2,
        "fallbacks": 0,
        "sources": {"llm": 2},
        **variation,
    }
    assert passed(report, require_model=require_model) is expected
