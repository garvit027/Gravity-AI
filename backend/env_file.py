"""Small, dependency-free ``.env`` loader for Gravity AI.

The native app is launched by Finder, so it inherits almost no environment.
Credentials therefore live in a ``.env`` file in the app data directory:

    ~/Library/Application Support/Gravity AI/.env

A project-root ``.env`` is also read when Gravity runs from a checkout. Values
already present in the real process environment always win, which keeps shells,
CI and the smoke tests in control.
"""

from __future__ import annotations

import os
import re
from typing import Iterable

_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def parse_env_file(path: str) -> dict[str, str]:
    """Return key/value pairs from one file. Missing files return ``{}``."""
    values: dict[str, str] = {}
    try:
        with open(os.path.expanduser(path), "r", encoding="utf-8") as fh:
            lines = fh.readlines()
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError):
        return values

    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not _KEY.match(key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            quote = value[0]
            value = value[1:-1]
            if quote == '"':
                value = value.replace("\\n", "\n").replace('\\"', '"').replace("\\\\", "\\")
        else:
            # Drop an unquoted trailing comment: KEY=value  # explanation
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        values[key] = value
    return values


def load_env_files(
    paths: Iterable[str],
    protected: Iterable[str] | None = None,
    override_existing: bool = True,
) -> list[str]:
    """Load files in increasing precedence order.

    ``protected`` keys (normally the environment that existed before any file
    was read) are never changed. Files later in ``paths`` override earlier
    files, which lets the app data directory beat a checkout's ``.env``.
    Returns the paths that actually contained values.
    """
    protected_keys = set(protected or ())
    merged: dict[str, str] = {}
    loaded: list[str] = []
    for path in paths:
        values = parse_env_file(path)
        if values:
            merged.update(values)
            loaded.append(os.path.expanduser(path))
    for key, value in merged.items():
        if key in protected_keys:
            continue
        if override_existing or key not in os.environ:
            os.environ[key] = value
    return loaded
