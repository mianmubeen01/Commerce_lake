"""Keep secrets out of logs and stored error messages."""

import os
import re

# Environment variables whose VALUES must never appear in text we store or log.
SECRET_NAME = re.compile(r"(KEY|PASSWORD|SECRET|TOKEN)", re.IGNORECASE)
MAX_MESSAGE = 500


def redact(text: str) -> str:
    """Replace any secret env var value found in `text` with '***'.

    A second line of defence: connectors already avoid putting secrets in
    messages, but errors from other libraries (e.g. a DB driver) might not.
    """
    for name, value in os.environ.items():
        if value and len(value) >= 4 and SECRET_NAME.search(name):
            text = text.replace(value, "***")
    return text


def safe_error_message(exc: BaseException) -> str:
    """One short, secret-free line describing an error, safe to store and show."""
    first_line = (str(exc).strip().splitlines() or [""])[0]
    return redact(first_line)[:MAX_MESSAGE] or type(exc).__name__
