import errno
import os
import socket
import subprocess
from pathlib import Path
from unittest.mock import ANY, patch

import pytest

from qoqpit.kernel.cli import main
from qoqpit.kernel.server import ServeAddress
from tests.kernel import QOQPIT, free_listener


def test_rejects_a_port_out_of_range() -> None:
    with pytest.raises(SystemExit) as exited:
        main(["serve", "--port", "70000"])
    assert exited.value.code == 2


def test_rejects_a_bad_port_in_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QOQPIT_PORT", "seven")
    with pytest.raises(SystemExit) as exited:
        main(["serve"])
    assert exited.value.code == 2


@pytest.mark.parametrize(
    ("option", "value", "reason"),
    [
        ("--host", "127.0.0.1:7800", "IP address"),
        ("--browser-origin", "http://preview.example.test", "HTTPS origin"),
        ("--browser-origin", "https://preview.example.test/other", "HTTPS origin"),
        ("--browser-origin", "https://preview.example.test?", "HTTPS origin"),
        ("--browser-origin", "https://preview.example.test:65536", "HTTPS origin"),
        ("--browser-origin", "https://name@preview.example.test", "HTTPS origin"),
    ],
)
def test_invalid_serve_options_are_reported(
    option: str, value: str, reason: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exited:
        main(["serve", option, value])
    assert exited.value.code == 2
    assert reason in capsys.readouterr().err


def test_listener_and_browser_origin_can_be_configured_in_the_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("QOQPIT_HOME", str(tmp_path))
    monkeypatch.setenv("QOQPIT_PORT", "7801")
    monkeypatch.setenv("QOQPIT_HOST", "127.0.0.2")
    monkeypatch.setenv("QOQPIT_BROWSER_ORIGIN", "https://Preview.Example.Test:443/")
    with patch("qoqpit.kernel.cli.serve") as serve:
        assert main(["serve"]) == 0
        serve.assert_called_once_with(
            ServeAddress(7801, host="127.0.0.2", browser_origin="https://preview.example.test"),
            tmp_path,
            restore_from=None,
            passphrase=ANY,
        )


@pytest.mark.parametrize(
    ("kept_settings", "restore"),
    [
        pytest.param(None, False, id="new-data"),
        pytest.param("{", False, id="unreadable-settings"),
        pytest.param(None, True, id="restore"),
    ],
)
def test_an_occupied_port_fails_without_changing_data(
    tmp_path: Path, kept_settings: str | None, *, restore: bool
) -> None:
    data = tmp_path / "data"
    settings = data / "settings.json"
    if kept_settings is not None:
        data.mkdir()
        settings.write_text(kept_settings)

    with free_listener() as (listener, port):
        command = [str(QOQPIT), "serve", "--port", str(port)]
        if restore:
            command.extend(["--restore-from", str(tmp_path / "backup.git")])
        failed = subprocess.run(
            command,
            env=os.environ | {"QOQPIT_HOME": str(data)},
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
            listener.settimeout(5)
            connection, _ = listener.accept()
            with connection, client.makefile("rb") as received:
                connection.sendall(b"still listening\n")
                assert received.readline() == b"still listening\n"

    assert failed.returncode != 0
    assert os.strerror(errno.EADDRINUSE) in failed.stderr
    if kept_settings is not None:
        assert sorted(data.iterdir()) == [settings]
        assert settings.read_text() == kept_settings
    else:
        assert not data.exists()
