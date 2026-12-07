"""Render output storage, history cleanup, and bpy.utils.previews thumbnail cache."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import time

try:
    import bpy
    import bpy.utils.previews  # type: ignore
except ImportError:
    bpy = None

_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
_preview_pcoll = None
_preview_key_map: dict[str, str] = {}
_MAX_CACHE_ITEMS = 64


def get_output_dir(prefs=None) -> str:
    custom = (getattr(prefs, "output_dir", "") or "").strip() if prefs else ""
    if custom:
        if bpy is not None:
            try:
                custom = bpy.path.abspath(custom)
            except Exception:
                pass
        os.makedirs(custom, exist_ok=True)
        return custom
    if bpy is not None:
        try:
            return bpy.utils.extension_path_user(__package__, path="renders", create=True)
        except Exception:
            pass
    fallback = os.path.join(tempfile.gettempdir(), "renderpal_renders")
    os.makedirs(fallback, exist_ok=True)
    return fallback


def _slugify(text: str, max_len: int = 28) -> str:
    clean = re.sub(r"[^a-zA-Z0-9]+", "_", (text or "").strip().lower()).strip("_")
    if not clean:
        return "scene"
    return clean[:max_len].strip("_") or "scene"


def save_render_bytes(
    raw_bytes: bytes,
    ext: str,
    output_dir: str,
    prompt_hint: str = "",
    guide_src_path: str = "",
    save_guide_copy: bool = False,
) -> str:
    os.makedirs(output_dir, exist_ok=True)
    ts = int(time.time())
    slug = _slugify(prompt_hint)
    clean_ext = (ext or "png").lstrip(".").lower()
    if clean_ext == "jpeg":
        clean_ext = "jpg"

    base_name = f"renderpal_{ts}_{slug}"
    out_path = os.path.join(output_dir, f"{base_name}.{clean_ext}")
    suffix_idx = 2
    while os.path.exists(out_path):
        out_path = os.path.join(output_dir, f"{base_name}_{suffix_idx}.{clean_ext}")
        suffix_idx += 1

    with open(out_path, "wb") as f:
        f.write(raw_bytes)

    if save_guide_copy and guide_src_path and os.path.isfile(guide_src_path):
        stem = os.path.splitext(out_path)[0]
        guide_out = f"{stem}_guide.png"
        try:
            shutil.copy2(guide_src_path, guide_out)
        except Exception:
            pass

    return out_path


def list_renders(output_dir: str) -> list[str]:
    if not output_dir or not os.path.isdir(output_dir):
        return []
    entries = []
    for fn in os.listdir(output_dir):
        low = fn.lower()
        if not low.endswith(_IMAGE_EXTS):
            continue
        stem = os.path.splitext(low)[0]
        if stem.endswith("_guide"):
            continue
        fp = os.path.join(output_dir, fn)
        if os.path.isfile(fp):
            try:
                mt = os.path.getmtime(fp)
            except OSError:
                mt = 0.0
            entries.append((mt, fp))
    entries.sort(key=lambda x: x[0], reverse=True)
    return [fp for _, fp in entries]


def cleanup_renders(output_dir: str, mode: str) -> int:
    if not output_dir or not os.path.isdir(output_dir):
        return 0
    mode_u = (mode or "ALL").upper()
    now = time.time()
    cutoff = 0.0
    if mode_u == "1H":
        cutoff = now - 3600.0
    elif mode_u == "24H":
        cutoff = now - 86400.0

    deleted = 0
    for fp in list_renders(output_dir):
        try:
            mt = os.path.getmtime(fp)
        except OSError:
            mt = 0.0
        if mode_u == "ALL" or mt < cutoff:
            try:
                os.remove(fp)
                deleted += 1
            except OSError:
                continue
            stem = os.path.splitext(fp)[0]
            for gext in _IMAGE_EXTS:
                gpath = f"{stem}_guide{gext}"
                if os.path.isfile(gpath):
                    try:
                        os.remove(gpath)
                    except OSError:
                        pass
    clear_preview_cache()
    return deleted


def register() -> None:
    global _preview_pcoll
    unregister()
    if bpy is not None:
        _preview_pcoll = bpy.utils.previews.new()


def unregister() -> None:
    global _preview_pcoll
    _preview_key_map.clear()
    if _preview_pcoll is not None and bpy is not None:
        try:
            bpy.utils.previews.remove(_preview_pcoll)
        except Exception:
            pass
    _preview_pcoll = None


def clear_preview_cache() -> None:
    global _preview_pcoll
    _preview_key_map.clear()
    if _preview_pcoll is not None:
        try:
            _preview_pcoll.clear()
        except Exception:
            pass


def get_preview_icon_id(filepath: str) -> int:
    if bpy is None or _preview_pcoll is None or not filepath or not os.path.isfile(filepath):
        return 0
    try:
        mtime = os.path.getmtime(filepath)
    except OSError:
        return 0
    norm = os.path.normcase(os.path.abspath(filepath))
    cache_key = f"{norm}::{mtime:.6f}"
    prev_key = _preview_key_map.get(norm)
    if prev_key == cache_key and cache_key in _preview_pcoll:
        return int(_preview_pcoll[cache_key].icon_id)

    if len(_preview_pcoll) >= _MAX_CACHE_ITEMS:
        clear_preview_cache()

    if prev_key and prev_key in _preview_pcoll:
        try:
            del _preview_pcoll[prev_key]
        except Exception:
            pass

    try:
        item = _preview_pcoll.load(cache_key, filepath, "IMAGE")
        _preview_key_map[norm] = cache_key
        return int(item.icon_id)
    except Exception:
        return 0
