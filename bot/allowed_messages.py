"""Approvals shared by downloads and quote stickers."""

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)
_PATH = Path("tmp/allowed_messages.json")


def _read():
    try:
        raw = _PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"messages": []}
    data = json.loads(raw) if raw.strip() else {}
    if not isinstance(data, dict) or not isinstance(data.setdefault("messages", []), list):
        raise ValueError(f"Invalid message list in {_PATH}")
    return data


def is_message_allowed(message_id):
    try:
        return message_id in _read()["messages"]
    except (OSError, ValueError):
        logger.exception("Could not read message approvals, requiring approval")
        return False


def allow_message(message_id):
    """Create the list on first approval, keeping previous approvals on write failure."""
    try:
        data = _read()
        if message_id not in data["messages"]:
            data["messages"].append(message_id)
            _PATH.parent.mkdir(exist_ok=True)
            temp = _PATH.with_suffix(".json.tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False, indent=4), encoding="utf-8")
            temp.replace(_PATH)
        return True
    except (OSError, ValueError):
        logger.exception("Could not save message approval")
        return False
