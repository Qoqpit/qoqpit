"""Check and install file-backed Codex login on its own host."""

import json
import os
import shutil
import stat
import subprocess
import sys
import tomllib
from contextlib import suppress
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

DEFAULT_CODEX_DIRECTORY = Path.home() / ".codex"
SYSTEM_CODEX_DIRECTORY = Path("/etc/codex")
SIGNED_IN, SIGNED_OUT, UNAVAILABLE, PROTECTED, NATIVE_CONFIGURATION = 0, 1, 2, 3, 4
CHATGPT_URL = "https://chatgpt.com/backend-api"
OPENAI_URL = "https://api.openai.com/v1"
OTHER_AUTH = (
    "OPENAI_API_KEY",
    "CODEX_API_KEY",
    "CODEX_ACCESS_TOKEN",
    "OPENAI_IDENTITY_TOKEN_FILE",
)
LOGIN_CONFIG = {
    "forced_login_method": ("chatgpt",),
    "cli_auth_credentials_store": ("file", "auto"),
}
BASE_URLS = {"openai_base_url": OPENAI_URL, "chatgpt_base_url": CHATGPT_URL}


def exists(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def read_config(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as file:
            return tomllib.load(file)
    except FileNotFoundError:
        return {}


def default_url(value: object, url: str) -> bool:
    return value is None or (isinstance(value, str) and value.rstrip("/") == url)


def codex_directory(default: Path) -> Path:
    return Path(os.environ.get("CODEX_HOME") or default).expanduser().absolute()


def managed_login_is_compatible(requirements: dict[str, Any]) -> bool:
    return (
        "chatgpt" in requirements.get("allowed_login_methods", ["chatgpt"])
        and not requirements.get("allowed_chatgpt_workspaces")
        and requirements.get("cli_auth_credentials_store", "file") in ("file", "auto")
    )


def configuration(home: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    requirements = read_config(SYSTEM_CODEX_DIRECTORY / "requirements.toml")
    config = read_config(SYSTEM_CODEX_DIRECTORY / "config.toml") | read_config(home / "config.toml")
    return config, requirements


def has_native_configuration(config: dict[str, Any], requirements: dict[str, Any]) -> bool:
    return (
        config.get("model_provider", "openai") != "openai"
        or bool(config.get("profile"))
        or "openai" in config.get("model_providers", {})
        or bool(requirements.get("config_server"))
        or not default_url(requirements.get("chatgpt_base_url"), CHATGPT_URL)
        or any(os.environ.get(name) for name in OTHER_AUTH)
        or any(not default_url(config.get(key), url) for key, url in BASE_URLS.items())
        or any(not default_url(os.environ.get(key.upper()), url) for key, url in BASE_URLS.items())
    )


def accepts_file(config: dict[str, Any], requirements: dict[str, Any]) -> bool:
    return (
        all(config.get(key, allowed[0]) in allowed for key, allowed in LOGIN_CONFIG.items())
        and not config.get("forced_chatgpt_workspace_id")
        and managed_login_is_compatible(requirements)
    )


def native_file_account(home: Path) -> bool:
    config, requirements = configuration(home)
    return (
        not home.is_symlink()
        and not has_native_configuration(config, requirements)
        and accepts_file(config, requirements)
    )


def chatgpt_file(path: Path) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        metadata = os.fstat(fd)
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_uid != os.geteuid()
            or stat.S_IMODE(metadata.st_mode) & 0o077
        ):
            raise ValueError("the login file is not private")
        content = file.read()
    value = json.loads(content)
    if (
        not isinstance(value, dict)
        or value.get("auth_mode") != "chatgpt"
        or value.get("OPENAI_API_KEY")
    ):
        raise ValueError("the login file does not hold a ChatGPT account")
    tokens = value.get("tokens")
    if not isinstance(tokens, dict) or not all(
        isinstance(tokens.get(key), str) and tokens[key]
        for key in ("access_token", "id_token", "refresh_token")
    ):
        raise ValueError("the ChatGPT login is incomplete")
    return content


def native_status() -> int:
    executable = shutil.which("codex")
    if executable is None:
        return UNAVAILABLE
    result = subprocess.run(  # noqa: S603 - check the same Codex CLI the harness launches
        (executable, "login", "status"),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=5,
        check=False,
    )
    if result.returncode == SIGNED_IN:
        return SIGNED_IN
    last_line = result.stderr.rstrip(b"\r\n").rsplit(b"\n", 1)[-1]
    if result.returncode == SIGNED_OUT and last_line == b"Not logged in":
        return SIGNED_OUT
    return UNAVAILABLE


def probe(home: Path) -> int:
    status = native_status()
    if status != SIGNED_OUT:
        return status
    if codex_directory(home) != home or home.is_symlink():
        return NATIVE_CONFIGURATION
    config, requirements = configuration(home)
    if has_native_configuration(config, requirements):
        return NATIVE_CONFIGURATION
    if not accepts_file(config, requirements):
        return PROTECTED
    return UNAVAILABLE if exists(home / "auth.json") else SIGNED_OUT


def install(source: Path, home: Path) -> int:
    if (status := probe(home)) != SIGNED_OUT:
        return status
    content = chatgpt_file(source)
    home.mkdir(mode=0o700, exist_ok=True)
    metadata = home.lstat()
    if (
        not stat.S_ISDIR(metadata.st_mode)
        or metadata.st_uid != os.geteuid()
        or stat.S_IMODE(metadata.st_mode) & 0o022
    ):
        return UNAVAILABLE
    with NamedTemporaryFile(dir=home, prefix=".qoqpit-auth-") as candidate:
        os.fchmod(candidate.fileno(), 0o600)
        candidate.write(content)
        candidate.flush()
        os.fsync(candidate.fileno())
        if (status := probe(home)) != SIGNED_OUT:
            return status
        with suppress(FileExistsError):
            os.link(candidate.name, home / "auth.json", follow_symlinks=False)
    return SIGNED_IN if native_status() == SIGNED_IN else UNAVAILABLE


def main() -> int:
    try:
        if len(sys.argv) == 1:
            return probe(DEFAULT_CODEX_DIRECTORY)
        return install(Path(sys.argv[1]), DEFAULT_CODEX_DIRECTORY)
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return UNAVAILABLE


if __name__ == "__main__":
    sys.exit(main())
