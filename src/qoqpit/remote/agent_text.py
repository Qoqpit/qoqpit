"""Text shared by harness plugins and hooks that run in a place."""


def asks(last: object) -> bool:
    """Whether an agent's last words end with a question."""
    closing = "*_`~)]}>\"'”“»\u2019 \t"
    return isinstance(last, str) and last.rstrip().rstrip(closing).endswith("?")
