"""Made-up credentials for testing the Codex login transfer."""

import json
from pathlib import Path

LOCAL_TOKENS = ("fixture-access-token-38", "fixture-id-token-38", "fixture-refresh-token-38")
REMOTE_TOKENS = (
    "fixture-owned-access-token",
    "fixture-owned-id-token",
    "fixture-owned-refresh-token",
)


def auth(tokens: tuple[str, str, str]) -> bytes:
    access, identity, refresh = tokens
    return (
        json.dumps(
            {
                "auth_mode": "chatgpt",
                "OPENAI_API_KEY": None,
                "tokens": {"access_token": access, "id_token": identity, "refresh_token": refresh},
                "last_refresh": "2026-01-01T00:00:00Z",
            },
            indent=2,
        )
        + "\n"
    ).encode()


def write_auth(home: Path, data: bytes) -> Path:
    path = home / ".codex" / "auth.json"
    path.parent.mkdir(mode=0o700, exist_ok=True)
    path.write_bytes(data)
    path.chmod(0o600)
    return path
