import pytest

from qoqpit.kernel.cli import main


def test_rejects_a_port_out_of_range() -> None:
    with pytest.raises(SystemExit) as exited:
        main(["serve", "--port", "70000"])
    assert exited.value.code == 2


def test_rejects_a_bad_port_in_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QOQPIT_PORT", "seven")
    with pytest.raises(SystemExit) as exited:
        main(["serve"])
    assert exited.value.code == 2
