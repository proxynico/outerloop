"""Settings for email capture: built-in defaults, overridden by an optional JSON file.

The file is named by --settings or the EMAIL_CAPTURE_SETTINGS environment variable.
settings.example.json lists every key.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

ENV_VAR = "EMAIL_CAPTURE_SETTINGS"

DEFAULTS = {
    # One Markdown file per message lands here, under <year>/<month>/.
    "out_dir": "~/brain/sources/email",
    # The state database and the noise ledger; keep it outside the indexed sources.
    "state_dir": "~/brain/state/email",
    # The notes vault whose company pages list their email domains.
    "pages_dir": "~/brain/vault",
    "page_folders": ["companies"],
    # How a page is written on the Companies line: {title}, {path} or {slug}.
    "link_format": "[[{title}]]",
    "max_body_chars": 10000,
    # Subject patterns (regular expressions, case-insensitive) for mail nobody reads.
    "noise_patterns": [
        {
            "name": "calendar-receipt",
            "subject": r"^(Accepted|Declined|Tentative|Canceled|Cancelled):"
                       r"|^Accettato:|^(已接受|已拒绝|已謝絕|暂定|取消)",
        },
        {
            "name": "auto-reply",
            "subject": r"^(Automatic reply|Auto ?Reply|自动回复|自動回覆)",
        },
    ],
}


def load(path: str | os.PathLike | None = None) -> dict:
    """Return the defaults updated from the settings file, if one is named."""
    path = path or os.environ.get(ENV_VAR)
    settings = dict(DEFAULTS)
    if path:
        overrides = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
        unknown = sorted(set(overrides) - set(DEFAULTS))
        if unknown:
            raise ValueError(f"unknown email settings in {path}: {', '.join(unknown)}")
        settings.update(overrides)
    return settings


def folder(settings: dict, key: str) -> Path:
    return Path(settings[key]).expanduser()
