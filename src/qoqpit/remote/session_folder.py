"""Prepare a working directory using the session account's permissions."""

import os
import sys
from pathlib import Path


def main() -> None:
    try:
        folder = Path(sys.argv[1]).expanduser().absolute()
        folder.mkdir(parents=True, exist_ok=True)
        os.chdir(folder)
    except FileExistsError as error:
        raise SystemExit(f"{error.filename!r} is not a directory") from None
    except (OSError, RuntimeError, ValueError) as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
