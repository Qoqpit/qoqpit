"""Where a note's PDF is made: a browser whose sandbox cannot start, or that makes no PDF
for another reason, is never run without its sandbox, and the printer built into Qoqpit
makes the PDF instead, as it does where there is no browser; each printing process gets an
environment of its own without the kernel's credentials; the built-in printer loads nothing
but `data:` resources; and when neither can make the PDF, one plain sentence gives the
reason and the way out, what they said goes to the kernel's log, cut short, and the kernel
goes on."""

import base64
import json
import logging
import os
import stat
import sys
import tempfile
from pathlib import Path

import pytest

from qoqpit.kernel import note_pdf
from qoqpit.kernel.api.table import REFUSED
from qoqpit.kernel.core import Kernel
from qoqpit.testing.fake_harness import FakeHarness
from qoqpit.testing.places import FakePlace
from tests.sessions import refusal, running
from tests.test_note_pdf import PICTURE, WIDE, pages, pictures, plain

KERNEL_VARIABLE = "QOQPIT_TEST_CREDENTIAL"
NOTE = f"<h1>Plan</h1><p>Text.</p>{WIDE}<img src='{PICTURE}' width='200' alt='dot'>"
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d4944415478da63f8ffff3f0005fe02fea7d6a4c90000000049454e44ae426082"
)


def sandboxless(tmp_path: Path) -> tuple[Path, Path]:
    """A browser whose sandbox cannot start, as in a container without user namespaces:
    it notes its arguments and environment and makes no PDF. Its path and its notes."""
    notes = tmp_path / "browser-saw.json"
    browser = tmp_path / "chrome"
    browser.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        f"open({str(notes)!r}, 'w').write(json.dumps([sys.argv[1:], dict(os.environ)]))\n"
        "sys.stderr.write('FATAL:zygote_host_impl_linux.cc No usable sandbox!\\n')\n"
        "sys.exit(1)\n"
    )
    browser.chmod(browser.stat().st_mode | stat.S_IXUSR)
    return browser, notes


ZYGOTE = (
    "[1209/101500.000000:FATAL:zygote_host_impl_linux.cc(247)] "
    "Failed to receive boot message from zygote\n"
    "[1209/101500.000000:ERROR:file_io_posix.cc(145)] open "
    "/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq: No such file or directory (2)\n"
    "[1209/101500.000000:ERROR:file_io_posix.cc(145)] open "
    "/sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq: No such file or directory (2)\n"
)
"""What Chrome said on the cockpit's machine, where no user namespace can be made."""


def zygote_failing(tmp_path: Path, extra: str = "") -> tuple[Path, Path]:
    """A stand-in browser that fails as Chrome does where its sandbox's zygote cannot start,
    with no word of the sandbox in what it says (and `extra` after it): it notes its
    arguments and makes no PDF. Its path and its notes."""
    notes = tmp_path / "zygote-saw.json"
    browser = tmp_path / "google-chrome"
    browser.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"open({str(notes)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
        f"sys.stderr.write({ZYGOTE + extra!r})\n"
        "sys.exit(133)\n"
    )
    browser.chmod(browser.stat().st_mode | stat.S_IXUSR)
    return browser, notes


async def with_note(kernel: Kernel, browser: str) -> None:
    await kernel.call("kernel.settings.set", {"key": "kernel.pdfBrowser", "value": browser})
    await kernel.call("kernel.notes.create", {"title": "Plan", "content": NOTE})


@pytest.mark.anyio
async def test_a_browser_without_its_sandbox_is_not_run_without_it_and_the_printer_makes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(KERNEL_VARIABLE, "do-not-pass")
    browser, notes = sandboxless(tmp_path)
    async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
        await with_note(kernel, str(browser))
        made = await kernel.call("kernel.notes.pdf", {"id": "plan"})
        again = await kernel.call("kernel.notes.pdf", {"id": "plan"})

    pdf = base64.b64decode(made["data"])
    arguments, environment = json.loads(notes.read_text())
    assert (made["name"], again["name"]) == ("Plan.pdf", "Plan.pdf")
    assert pages(pdf) == (1, {(595, 842)})
    assert pictures(pdf) == 1
    assert "--no-sandbox" not in arguments
    assert "--headless" in arguments
    folder = Path(environment["HOME"])
    assert set(environment) - {"LC_CTYPE", "PWD"} == set(note_pdf.environment(folder))
    assert environment["PATH"] == os.defpath
    assert KERNEL_VARIABLE not in environment
    assert list((tmp_path / "pdf").iterdir()) == []


@pytest.mark.anyio
async def test_a_browser_whose_zygote_cannot_start_leaves_the_pdf_to_the_built_in_printer(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    browser, notes = zygote_failing(tmp_path)
    caplog.set_level(logging.WARNING, logger=note_pdf.__name__)
    async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
        await with_note(kernel, str(browser))
        made = await kernel.call("kernel.notes.pdf", {"id": "plan"})

    pdf = base64.b64decode(made["data"])
    arguments = json.loads(notes.read_text())
    assert made["name"] == "Plan.pdf"
    assert pages(pdf) == (1, {(595, 842)})
    assert b"WeasyPrint" in plain(pdf)
    flags = {each.split("=", 1)[0] for each in arguments if each.startswith("--")}
    assert "--headless" in flags
    assert not {flag for flag in flags if "sandbox" in flag or "zygote" in flag}
    assert "Failed to receive boot message from zygote" in caplog.text
    assert list((tmp_path / "pdf").iterdir()) == []


@pytest.mark.anyio
async def test_where_neither_can_make_it_one_plain_sentence_is_given_and_the_log_kept(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    long = "".join(f"line {n} {'x' * 1000}\n" for n in range(200))
    browser, _ = zygote_failing(tmp_path, extra=long)
    caplog.set_level(logging.WARNING, logger=note_pdf.__name__)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(note_pdf, "PRINTER", "qoqpit.kernel.no_such_printer")
        async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
            await with_note(kernel, str(browser))
            error = await refusal(kernel, "kernel.notes.pdf", {"id": "plan"})
            still = await kernel.call("kernel.notes.get", {"id": "plan"})

    reason = error.data["reason"]
    assert error.code == REFUSED
    assert reason == (
        "the browser cannot print on this computer, most likely because its sandbox cannot "
        "start, and Qoqpit's own printer cannot run here either; install Pango for Qoqpit's "
        "printer, or allow Chromium's sandbox (unprivileged user namespaces)"
    )
    for raw in ("zygote", "FATAL", "cpufreq", "No module named", "line 199"):
        assert raw not in reason
    assert still["version"] == 1
    logged = [record.getMessage() for record in caplog.records if record.name == note_pdf.__name__]
    assert len(logged) == 2
    assert "line 199" in logged[0]
    assert "line 100" not in logged[0]
    assert len(logged[0]) < note_pdf.LOG_LINES * (note_pdf.LOG_WIDTH + 3) + 500
    assert "No module named qoqpit.kernel.no_such_printer" in logged[1]


@pytest.mark.anyio
async def test_without_a_browser_the_built_in_printer_makes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(note_pdf, "BROWSERS", ("no-such-browser-on-this-computer",))
    monkeypatch.setattr(note_pdf, "MAC_BROWSERS", ())
    async with running(tmp_path, FakeHarness(), FakePlace()) as kernel:
        await with_note(kernel, "")
        made = await kernel.call("kernel.notes.pdf", {"id": "plan"})

        monkeypatch.setattr(note_pdf, "PRINTER", "qoqpit.kernel.no_such_printer")
        error = await refusal(kernel, "kernel.notes.pdf", {"id": "plan"})

    assert made["name"] == "Plan.pdf"
    assert error.data["reason"].startswith(f"{note_pdf.NO_BROWSER}, and")
    assert "No module named" not in error.data["reason"]


@pytest.mark.anyio
async def test_the_built_in_printer_loads_only_data_resources() -> None:
    with tempfile.TemporaryDirectory() as name:
        outside = Path(name)
        (outside / "picture.png").write_bytes(PNG)
        (outside / "secret.txt").write_text("the kernel's secret")
        picture = (outside / "picture.png").as_uri()
        secret = (outside / "secret.txt").as_uri()
        page = (
            f"<html><head><link rel='attachment' href='{secret}'>"
            f"<link rel='stylesheet' href='{secret}'></head><body>"
            f"<p style=\"background:url('{picture}')\">Text</p><img src='{picture}'>"
            f"<svg width='40' height='40'><image href='{picture}' width='40' height='40'/></svg>"
            f"<a rel='attachment' href='{secret}'>file</a><img src='{PICTURE}' width='20'>"
            "</body></html>"
        )
        folder = outside / "print"
        folder.mkdir()
        done = await note_pdf.printing(note_pdf.printer(folder), folder, page)
        pdf = (folder / "note.pdf").read_bytes()

    assert done.returncode == 0
    assert pictures(pdf) == 1
    assert b"EmbeddedFile" not in plain(pdf)
    assert b"secret" not in plain(pdf)
