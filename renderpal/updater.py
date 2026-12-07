"""Zero-dependency GitHub Releases update checker for RenderPal."""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

GITHUB_REPO = "krisppy/RenderPal"
RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases/latest"
API_LATEST_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
_CHECK_TTL_SEC = 24 * 3600

_state = {
    "checking": False,
    "checked": False,
    "last_check": 0.0,
    "latest_version": "",
    "latest_url": RELEASES_URL,
    "update_available": False,
    "note": "",
    "error": "",
}


def _parse_ver(ver_str: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", str(ver_str or ""))
    return tuple(int(n) for n in nums[:3]) if nums else (0, 0, 0)


def get_current_version_tuple() -> tuple[int, ...]:
    """Read version from blender_manifest.toml (fallback (1, 0, 0))."""
    manifest = os.path.join(os.path.dirname(__file__), "blender_manifest.toml")
    try:
        with open(manifest, "r", encoding="utf-8") as fh:
            for line in fh:
                m = re.match(r'^\s*version\s*=\s*"([^"]+)"', line)
                if m:
                    return _parse_ver(m.group(1))
    except Exception:
        pass
    return (1, 0, 0)


def get_current_version_str() -> str:
    return ".".join(str(x) for x in get_current_version_tuple())


def get_state() -> dict:
    return dict(_state)


def _redraw_prefs_and_view3d() -> None:
    try:
        import bpy  # type: ignore

        wm = getattr(bpy.context, "window_manager", None)
        if wm is None:
            return
        for win in wm.windows:
            scr = getattr(win, "screen", None)
            if scr is None:
                continue
            for area in scr.areas:
                if area.type in ("PREFERENCES", "VIEW_3D"):
                    area.tag_redraw()
    except Exception:
        pass


def check_for_updates_async(force: bool = False, on_done=None) -> bool:
    """Check GitHub Releases in a background thread (respects bpy.app.online_access)."""
    try:
        import bpy  # type: ignore

        if hasattr(bpy.app, "online_access") and not bpy.app.online_access:
            _state["error"] = "Blender online access is disabled."
            _state["note"] = ""
            return False
    except Exception:
        pass

    now = time.monotonic()
    if _state["checking"]:
        return False
    if not force and _state["checked"] and (now - _state["last_check"]) < _CHECK_TTL_SEC:
        return False

    _state["checking"] = True
    _state["error"] = ""
    _state["note"] = ""

    def _notify_main():
        _redraw_prefs_and_view3d()
        if callable(on_done):
            try:
                on_done(get_state())
            except Exception:
                pass
        return None

    def _worker():
        try:
            req = urllib.request.Request(
                API_LATEST_URL,
                headers={"User-Agent": "RenderPal-Updater/1.0", "Accept": "application/vnd.github+json"},
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            tag = str(data.get("tag_name") or "").lstrip("vV").strip()
            html_url = str(data.get("html_url") or RELEASES_URL)
            cur = get_current_version_tuple()
            lat = _parse_ver(tag)
            _state["latest_version"] = tag
            _state["latest_url"] = html_url
            _state["update_available"] = bool(tag and lat > cur)
            _state["note"] = ""
            _state["checked"] = True
            _state["last_check"] = time.monotonic()
        except urllib.error.HTTPError as err:
            if err.code == 404:
                _state["latest_version"] = ""
                _state["latest_url"] = RELEASES_URL
                _state["update_available"] = False
                _state["note"] = "No GitHub release published yet."
                _state["error"] = ""
                _state["checked"] = True
                _state["last_check"] = time.monotonic()
            else:
                _state["error"] = f"HTTP {err.code}: {getattr(err, 'reason', 'Request failed')}"[:120]
        except Exception as exc:
            _state["error"] = str(exc)[:120]
        finally:
            _state["checking"] = False
            try:
                import bpy  # type: ignore

                bpy.app.timers.register(_notify_main, first_interval=0.02)
            except Exception:
                pass

    threading.Thread(target=_worker, daemon=True, name="RenderPalUpdater").start()
    return True
