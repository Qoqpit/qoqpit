"""The PDF printer built into Qoqpit, for a computer where no Chromium-family browser runs
in its sandbox: `python -I -m qoqpit.kernel.note_print <pdf>` reads the document
note_pdf.py wrote as text on its standard input and prints it with WeasyPrint, which runs
no script, loading nothing but `data:` resources, pictures, drawings and attachments
alike. note_pdf.py runs it as a process of its own, with an environment of its own and a
time limit, in the folder it prints in; it holds itself to MEMORY."""

import sys
from pathlib import Path

MEMORY = 2 << 30
"""The bytes of memory the printer may take at most."""
UNAVAILABLE = 3
"""The exit code when WeasyPrint cannot run here, as without Pango."""


def limit_memory(most: int) -> None:
    """Hold this process to `most` bytes of address space, where the system allows it."""
    try:
        import resource  # noqa: PLC0415 - not on every system

        resource.setrlimit(resource.RLIMIT_AS, (most, most))
    except (ImportError, ValueError, OSError):
        pass


def main(arguments: list[str], document: str) -> int:
    limit_memory(MEMORY)
    try:
        from weasyprint import HTML  # noqa: PLC0415 - loads Pango only to print
        from weasyprint.urls import URLFetcher  # noqa: PLC0415 - with HTML
    except (ImportError, OSError) as error:
        sys.stderr.write(f"WeasyPrint cannot run here: {error}\n")
        return UNAVAILABLE
    fetcher = URLFetcher(allowed_protocols={"data"})
    page = HTML(string=document, url_fetcher=fetcher)
    page.write_pdf(Path(arguments[0]), presentational_hints=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], sys.stdin.buffer.read().decode("utf-8")))
