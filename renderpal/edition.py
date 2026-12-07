"""RenderPal Free vs Pro edition gating."""

from __future__ import annotations

EDITION = "FREE"  # "PRO" or "FREE"
PRO_STORE_URL = "https://pkrisppy.gumroad.com/l/hewdy"


def is_pro() -> bool:
    """Return True when running the Pro edition."""
    return EDITION.upper() == "PRO"


def display_name() -> str:
    """Return edition-aware display name."""
    return "RenderPal Pro" if is_pro() else "RenderPal"
