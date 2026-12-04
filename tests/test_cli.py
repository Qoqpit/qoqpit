import pytest

from qoqpit.kernel.cli import main


def test_rejects_a_port_out_of_range() -> None:
    with pytest.raises(SystemExit) as exit:
        main(["serve", "--port", "70000"])
    assert exit.value.code == 2


def test_rejects_a_bad_port_in_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QOQPIT_PORT", "seven")
    with pytest.raises(SystemExit) as exit:
        main(["serve"])
    assert exit.value.code == 2
