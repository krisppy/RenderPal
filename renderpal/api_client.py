"""Multi-provider AI image-editing & prompt-enhancement client for RenderPal.

Zero external pip dependencies — uses Python's standard library (urllib, json,
base64, subprocess, tempfile) and supports:
  - Google Gemini (native :generateContent with inlineData)
  - OpenRouter (/chat/completions with modalities=['image', 'text'])
  - OpenAI (multipart /images/edits)
  - Antigravity CLI (agy --input-format stream-json image-generator)
  - OpenAI Codex CLI (codex exec --enable image_generation)
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

CLI_PROVIDERS = ("ANTIGRAVITY_CLI", "CODEX_CLI", "CLAUDE_CLI")

ANTHROPIC_VERSION = "2023-06-01"

PROVIDER_DEFAULTS = {
    "GEMINI": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "image_model": "gemini-3.1-flash-lite-image",
        "enhancer_model": "gemini-2.5-flash",
        "vision_model": "gemini-2.5-flash",
    },
    "OPENROUTER": {
        "base_url": "https://openrouter.ai/api/v1",
        "image_model": "google/gemini-3.1-flash-lite-image",
        "enhancer_model": "google/gemini-2.5-flash-lite",
        "vision_model": "google/gemini-2.5-flash-lite",
    },
    "OPENAI": {
        "base_url": "https://api.openai.com/v1",
        "image_model": "gpt-image-1",
        "enhancer_model": "gpt-4.1-mini",
        "vision_model": "gpt-4.1-mini",
    },
    "ANTHROPIC": {
        "base_url": "https://api.anthropic.com/v1",
        "image_model": "",
        "enhancer_model": "claude-haiku-5-5",
        "vision_model": "claude-sonnet-5-5",
    },
    "ANTIGRAVITY_CLI": {
        "base_url": "",
        "image_model": "antigravity-image-generator",
        "enhancer_model": "gemini-3.8-flash-medium",
        "vision_model": "gemini-3.8-flash-medium",
    },
    "CODEX_CLI": {
        "base_url": "",
        "image_model": "codex-image-generator",
        "enhancer_model": "",
        "vision_model": "",
    },
    "CLAUDE_CLI": {
        "base_url": "",
        "image_model": "",
        "enhancer_model": "claude-sonnet-5-5",
        "vision_model": "claude-sonnet-5-5",
    },
}


def is_cli_provider(provider: str) -> bool:
    return (provider or "").upper() in CLI_PROVIDERS


def resolve_cli_binary(provider: str, custom_path: str = "") -> str:
    """Resolve the executable path for a subscription CLI provider."""
    custom = (custom_path or "").strip().strip('"').strip("'")
    if custom:
        if os.path.isfile(custom):
            return custom
        found_custom = shutil.which(custom)
        if found_custom:
            return found_custom

    prov = (provider or "").upper()
    exe_names = {
        "CLAUDE_CLI": ("claude",),
        "CODEX_CLI": ("codex",),
        "ANTIGRAVITY_CLI": ("agy",),
    }.get(prov, ())

    for name in exe_names:
        found = shutil.which(name)
        if found:
            return found

    home = os.path.expanduser("~")
    appdata = os.environ.get("APPDATA", "")
    localappdata = os.environ.get("LOCALAPPDATA", "")
    candidates = []
    if prov == "CLAUDE_CLI":
        candidates = [
            os.path.join(home, ".local", "bin", "claude.exe"),
            os.path.join(home, ".local", "bin", "claude"),
            os.path.join(appdata, "npm", "claude.cmd") if appdata else "",
            os.path.join(home, ".claude", "local", "claude.exe"),
            "/usr/local/bin/claude",
            "/opt/homebrew/bin/claude",
        ]
    elif prov == "CODEX_CLI":
        candidates = [
            os.path.join(localappdata, "Programs", "OpenAI", "Codex", "bin", "codex.exe") if localappdata else "",
            os.path.join(appdata, "npm", "codex.cmd") if appdata else "",
            os.path.join(home, ".local", "bin", "codex.exe"),
            os.path.join(home, ".local", "bin", "codex"),
            "/usr/local/bin/codex",
            "/opt/homebrew/bin/codex",
        ]
    elif prov == "ANTIGRAVITY_CLI":
        candidates = [
            os.path.join(localappdata, "agy", "bin", "agy.exe") if localappdata else "",
            os.path.join(home, ".local", "bin", "agy.exe"),
            os.path.join(home, ".local", "bin", "agy"),
            os.path.join(home, ".agy", "bin", "agy"),
            "/usr/local/bin/agy",
            "/opt/homebrew/bin/agy",
        ]

    for cand in candidates:
        if cand and os.path.isfile(cand):
            return cand
    return ""


def _subprocess_creationflags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _friendly_cli_error(provider: str, raw_err: str) -> str:
    msg = (raw_err or "").strip()
    low = msg.lower()
    cli_cmd = {"ANTIGRAVITY_CLI": "agy", "CODEX_CLI": "codex", "CLAUDE_CLI": "claude"}.get(provider, "the CLI")
    if any(
        k in low
        for k in (
            "authentication required",
            "not authenticated",
            "not logged in",
            "please login",
            "run login",
            "unauthorized",
            "invalid api key",
        )
    ):
        return f"Sign-in required: run '{cli_cmd}' in a terminal once to log in, then retry in RenderPal."
    if any(
        k in low
        for k in ("credit balance is too low", "insufficient", "quota", "rate limit", "limit reached", "too many requests")
    ):
        return f"Subscription quota or rate limit reached ({msg[:110]}). Try again shortly or switch providers."
    return msg


def _extract_http_error(err) -> str:
    try:
        raw = err.read().decode("utf-8", errors="replace")
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            e = parsed.get("error")
            if isinstance(e, dict):
                return f"HTTP {err.code}: {e.get('message') or raw[:200]}"
            if isinstance(e, str):
                return f"HTTP {err.code}: {e}"
        return f"HTTP {err.code}: {raw[:200]}"
    except Exception:
        return f"HTTP {err.code}: {getattr(err, 'reason', 'Request failed')}"


def _build_headers(provider: str, api_key: str) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if provider == "ANTHROPIC":
        if api_key:
            headers["x-api-key"] = api_key.strip()
        headers["anthropic-version"] = ANTHROPIC_VERSION
        return headers
    if api_key:
        headers["Authorization"] = f"Bearer {api_key.strip()}"
    if provider == "OPENROUTER":
        headers["HTTP-Referer"] = "https://blender.org"
        headers["X-Title"] = "RenderPal"
    return headers


def _sniff_image_ext(raw_bytes: bytes, fallback: str = "png") -> str:
    if not raw_bytes or len(raw_bytes) < 12:
        return fallback
    if raw_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if raw_bytes[:3] == b"\xff\xd8\xff":
        return "jpg"
    if raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "webp"
    return fallback


def _decode_base64_image_bytes(val):
    if not isinstance(val, str):
        return None, None
    s = val.strip()
    if len(s) < 64:
        return None, None
    ext_hint = "png"
    if s.startswith("data:image/"):
        header, _, payload = s.partition(",")
        if not payload:
            return None, None
        hlow = header.lower()
        if "jpeg" in hlow or "jpg" in hlow:
            ext_hint = "jpg"
        elif "webp" in hlow:
            ext_hint = "webp"
        s = payload.strip()
    try:
        raw = base64.b64decode(s, validate=False)
    except Exception:
        return None, None
    ext = _sniff_image_ext(raw, fallback="")
    if not ext:
        return None, None
    return raw, ext or ext_hint


def _load_image_for_edit(image_path: str = "", image_data_url: str = ""):
    """Normalize local path or data URL into (raw_bytes, mime_type, ext, temp_path_to_cleanup, disk_path)."""
    temp_path = ""
    if image_path and os.path.isfile(image_path):
        with open(image_path, "rb") as f:
            raw = f.read()
        ext = os.path.splitext(image_path)[1].lstrip(".").lower() or _sniff_image_ext(raw)
        if ext == "jpeg":
            ext = "jpg"
        mime = "image/jpeg" if ext == "jpg" else ("image/webp" if ext == "webp" else "image/png")
        return raw, mime, ext, "", image_path

    if image_data_url and image_data_url.startswith("data:image/") and "," in image_data_url:
        hdr, b64 = image_data_url.split(",", 1)
        mime = hdr.split(";")[0].replace("data:", "").strip() or "image/png"
        ext = "jpg" if ("jpeg" in mime or "jpg" in mime) else ("webp" if "webp" in mime else "png")
        raw = base64.b64decode(b64)
        fd, temp_path = tempfile.mkstemp(prefix="renderpal_edit_in_", suffix=f".{ext}")
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        return raw, mime, ext, temp_path, temp_path

    raise RuntimeError("No valid guide image provided.")


def _download_url_bytes(url: str, timeout: int = 60):
    req = urllib.request.Request(url, headers={"User-Agent": "RenderPal/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        ct = resp.headers.get("Content-Type", "").lower()
    ext = "jpg" if ("jpeg" in ct or "jpg" in ct) else ("webp" if "webp" in ct else _sniff_image_ext(raw))
    return raw, ext


def _decode_data_or_http_url(url: str):
    if url.startswith("data:image/"):
        header, b64_data = url.split(",", 1)
        ext = "png"
        if "jpeg" in header or "jpg" in header:
            ext = "jpg"
        elif "webp" in header:
            ext = "webp"
        return base64.b64decode(b64_data), ext
    return _download_url_bytes(url)


def _extract_image_from_chat_response(data: dict):
    choices = data.get("choices") or []
    if not choices:
        return None, None
    msg = choices[0].get("message") or {}
    for img_item in msg.get("images") or []:
        url = None
        if isinstance(img_item, dict):
            iu = img_item.get("image_url")
            if isinstance(iu, dict):
                url = iu.get("url")
            elif isinstance(iu, str):
                url = iu
            elif isinstance(img_item.get("url"), str):
                url = img_item["url"]
        if url:
            return _decode_data_or_http_url(url)

    content = msg.get("content")
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") == "image_url":
                iu = part.get("image_url")
                url = iu.get("url") if isinstance(iu, dict) else iu
                if url:
                    return _decode_data_or_http_url(url)
    if isinstance(content, str):
        m = re.search(r"(data:image/[a-zA-Z0-9+.-]+;base64,[A-Za-z0-9+/=]+)", content)
        if m:
            return _decode_data_or_http_url(m.group(1))
    return None, None


# =============================================================================
# CLI & API IMAGE EDITING
# =============================================================================


def _edit_image_antigravity(
    custom_path: str,
    image_path: str,
    prompt: str,
    aspect_ratio: str = "AUTO",
    image_size: str = "1K",
    timeout: int = 180,
    cancel_event=None,
    reference_paths: list[str] | None = None,
):
    exe = resolve_cli_binary("ANTIGRAVITY_CLI", custom_path)
    if not exe:
        raise RuntimeError("Antigravity CLI (agy) not found. Install it or set its path in RenderPal Preferences.")

    ar_note = (
        f" Preserve exact aspect ratio ({aspect_ratio})."
        if (aspect_ratio and aspect_ratio != "AUTO")
        else " Preserve the exact aspect ratio and framing of the input image."
    )
    res_note = f" Target resolution: {image_size}." if image_size in ("2K", "4K", "8K") else ""
    ref_list = [p for p in (reference_paths or []) if p and os.path.isfile(p)]
    ref_note = ""
    if ref_list:
        ref_joined = ", ".join(f"`{p}`" for p in ref_list)
        ref_note = f" Additional reference image files (Image 2..{len(ref_list) + 1}): {ref_joined}."
    full_prompt = (
        f"Edit the existing image file at `{image_path}` (Image 1){ref_note} using your built-in image-generator subagent with this brief: {prompt}.{ar_note}{res_note} "
        "Do NOT run any shell commands or MCP tools (such as Canva or Flow). "
        "Launch invoke_subagent with TypeName='image-generator', pass the exact input image path(s) and instructions in its Prompt, "
        "stop calling tools and wait for it to finish, then reply with the exact absolute file path to the saved edited image."
    )
    cmd = [
        exe,
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--disable-slash-commands",
        "--model",
        "gemini-3.8-flash-medium",
    ]
    stdin_payload = json.dumps({"event": "user", "message": {"content": full_prompt}}) + "\n"
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_subprocess_creationflags(),
    )
    try:
        try:
            proc.stdin.write(stdin_payload)
            proc.stdin.close()
        except Exception:
            pass

        conv_id = ""
        response_txt = ""
        for raw_line in proc.stdout:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                raise RuntimeError("Render cancelled.")
            line = raw_line.strip()
            if not line.startswith("{"):
                continue
            try:
                evt = json.loads(line)
            except Exception:
                continue
            if not isinstance(evt, dict):
                continue
            ev_name = evt.get("event", "")
            if ev_name == "init" and evt.get("conversation_id"):
                conv_id = str(evt.get("conversation_id"))
            elif ev_name == "result":
                res = evt.get("result") or {}
                if isinstance(res, dict):
                    if res.get("conversation_id"):
                        conv_id = str(res.get("conversation_id"))
                    status = str(res.get("status") or "")
                    if status and status != "SUCCESS":
                        raise RuntimeError(
                            _friendly_cli_error(
                                "ANTIGRAVITY_CLI",
                                str(res.get("error") or f"Antigravity image generation failed ({status})"),
                            )
                        )
                    response_txt = str(res.get("response") or "")

        stderr_txt = ""
        try:
            proc.wait(timeout=15)
            stderr_txt = (proc.stderr.read() or "").strip()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    finally:
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass

    norm_in = os.path.normcase(os.path.abspath(image_path))
    found_path = ""
    for m in re.finditer(
        r"([A-Za-z]:[\\/][^\s`\"'<>|()]+?\.(?:png|jpe?g|webp)|/[^\s`\"'<>|()]+?\.(?:png|jpe?g|webp))",
        response_txt,
        re.IGNORECASE,
    ):
        cand = m.group(1).strip()
        if os.path.isfile(cand) and os.path.normcase(os.path.abspath(cand)) != norm_in:
            found_path = cand
            break

    if not found_path and conv_id:
        brain_dir = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "brain", conv_id)
        if os.path.isdir(brain_dir):
            best = []
            for fn in os.listdir(brain_dir):
                if fn.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                    fp = os.path.join(brain_dir, fn)
                    if os.path.isfile(fp) and os.path.normcase(os.path.abspath(fp)) != norm_in:
                        best.append((os.path.getmtime(fp), fp))
            if best:
                best.sort(reverse=True)
                found_path = best[0][1]

    if not found_path:
        err_hint = (stderr_txt or response_txt or "").strip()[:220]
        raise RuntimeError(
            _friendly_cli_error(
                "ANTIGRAVITY_CLI",
                f"Antigravity CLI did not produce an image file — check quota or switch provider in Preferences. {err_hint}",
            )
        )

    with open(found_path, "rb") as f:
        img_bytes = f.read()
    ext = os.path.splitext(found_path)[1].lstrip(".").lower() or _sniff_image_ext(img_bytes)
    if ext == "jpeg":
        ext = "jpg"
    return img_bytes, ext


def _extract_codex_image_from_obj(obj):
    if not isinstance(obj, dict):
        return None, None, ""
    itype = str(obj.get("type") or "").lower()
    if "image" in itype or any(k in obj for k in ("image_base64", "b64_json", "saved_path")):
        for key in ("result", "image_base64", "b64_json", "data", "image"):
            val = obj.get(key)
            if isinstance(val, str):
                raw, ext = _decode_base64_image_bytes(val)
                if raw:
                    return raw, ext, ""
        for pkey in ("saved_path", "file_path", "output_path", "path"):
            pval = obj.get(pkey)
            if isinstance(pval, str) and pval.strip().lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                return None, None, pval.strip()
    return None, None, ""


def _edit_image_codex(
    custom_path: str,
    image_path: str,
    prompt: str,
    aspect_ratio: str = "AUTO",
    image_size: str = "1K",
    timeout: int = 180,
    cancel_event=None,
    reference_paths: list[str] | None = None,
):
    exe = resolve_cli_binary("CODEX_CLI", custom_path)
    if not exe:
        raise RuntimeError("OpenAI Codex CLI (codex) not found. Install it or set its path in RenderPal Preferences.")

    ar_note = f" Aspect ratio: {aspect_ratio}." if (aspect_ratio and aspect_ratio != "AUTO") else ""
    res_note = f" Target resolution: {image_size}." if image_size in ("2K", "4K", "8K") else ""
    full_prompt = (
        f"Use your built-in image_generation tool to edit/transform the attached reference image(s) according to this brief: {prompt}.{ar_note}{res_note} "
        "Do NOT run shell commands, do NOT write Python/SVG/HTML code to draw an image, and do NOT modify any files. "
        "Call the built-in image_generation tool once and reply with the saved image path."
    )

    tmp_dir = tempfile.mkdtemp(prefix="renderpal_codex_img_")
    start_ts = time.time() - 1.5
    cmd = [
        exe,
        "exec",
        "--json",
        "--ephemeral",
        "--skip-git-repo-check",
        "--enable",
        "image_generation",
        "--sandbox",
        "workspace-write",
        "-C",
        tmp_dir,
        "-i",
        os.path.abspath(image_path),
    ]
    for rp in (reference_paths or []):
        if rp and os.path.isfile(rp):
            cmd.extend(["-i", os.path.abspath(rp)])
    cmd.append("-")
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_subprocess_creationflags(),
    )

    inline_bytes = None
    inline_ext = "png"
    candidate_paths = []
    thread_id = ""
    response_parts = []
    stderr_txt = ""

    try:
        try:
            proc.stdin.write(full_prompt)
            proc.stdin.close()
        except Exception:
            pass

        for raw_line in proc.stdout:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                raise RuntimeError("Render cancelled.")
            line = raw_line.strip()
            if not line.startswith("{"):
                continue
            try:
                evt = json.loads(line)
            except Exception:
                continue
            if not isinstance(evt, dict):
                continue

            etype = str(evt.get("type") or "")
            if evt.get("thread_id") and not thread_id:
                thread_id = str(evt.get("thread_id"))
            if etype == "error":
                raise RuntimeError(_friendly_cli_error("CODEX_CLI", str(evt.get("message") or evt)))

            for obj in (evt, evt.get("item")):
                raw_b, ext_b, spath = _extract_codex_image_from_obj(obj)
                if raw_b:
                    inline_bytes, inline_ext = raw_b, ext_b
                if spath:
                    candidate_paths.append(spath)

            item = evt.get("item")
            if isinstance(item, dict) and item.get("type") in ("agent_message", "message"):
                txt = item.get("text") or ""
                if not txt and isinstance(item.get("content"), list):
                    txt = "".join(c.get("text", "") for c in item["content"] if isinstance(c, dict))
                if txt:
                    response_parts.append(txt)

        try:
            proc.wait(timeout=15)
            stderr_txt = (proc.stderr.read() or "").strip()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    finally:
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass

    try:
        if inline_bytes:
            return inline_bytes, inline_ext

        response_txt = "\n".join(response_parts)
        found_path = ""
        for m in re.finditer(
            r"([A-Za-z]:[\\/][^\s`\"'<>|()]+?\.(?:png|jpe?g|webp)|/[^\s`\"'<>|()]+?\.(?:png|jpe?g|webp))",
            response_txt,
            re.IGNORECASE,
        ):
            candidate_paths.append(m.group(1).strip())
        for cand in candidate_paths:
            if os.path.isfile(cand):
                found_path = cand
                break

        if not found_path:
            codex_home = os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")
            search_roots = [tmp_dir]
            gen_root = os.path.join(codex_home, "generated_images")
            if thread_id:
                search_roots.append(os.path.join(gen_root, thread_id))
            search_roots.append(gen_root)

            best = []
            for sroot in search_roots:
                if not os.path.isdir(sroot):
                    continue
                for rdir, _dirs, files in os.walk(sroot):
                    for fn in files:
                        if fn.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                            fp = os.path.join(rdir, fn)
                            try:
                                mt = os.path.getmtime(fp)
                            except OSError:
                                continue
                            if mt >= start_ts:
                                best.append((mt, fp))
                if best:
                    break
            if best:
                best.sort(reverse=True)
                found_path = best[0][1]

        if not found_path:
            err_hint = (stderr_txt or response_txt or "").strip()[:220]
            raise RuntimeError(
                _friendly_cli_error(
                    "CODEX_CLI",
                    f"Codex CLI did not produce an image. Ensure Codex CLI is signed in or switch provider in Preferences. {err_hint}",
                )
            )

        with open(found_path, "rb") as f:
            img_bytes = f.read()
        ext = os.path.splitext(found_path)[1].lstrip(".").lower() or _sniff_image_ext(img_bytes)
        if ext == "jpeg":
            ext = "jpg"
        return img_bytes, ext
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _gemini_native_edit_image(
    api_key: str,
    model: str,
    raw_bytes: bytes,
    mime: str,
    prompt: str,
    aspect_ratio: str = "AUTO",
    image_size: str = "1K",
    timeout: int = 180,
    extra_images: list[tuple[bytes, str]] | None = None,
):
    if not (api_key or "").strip():
        raise RuntimeError("Gemini API Key is empty. Enter it in RenderPal Preferences.")
    mid = (model or PROVIDER_DEFAULTS["GEMINI"]["image_model"]).strip()
    if mid.startswith("models/"):
        mid = mid[len("models/"):]
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{mid}:generateContent?key={api_key.strip()}"
    gen_cfg = {"responseModalities": ["IMAGE", "TEXT"]}
    img_cfg = {}
    if aspect_ratio and aspect_ratio != "AUTO":
        img_cfg["aspectRatio"] = aspect_ratio
    if image_size in ("1K", "2K", "4K", "8K"):
        img_cfg["imageSize"] = image_size
    if img_cfg:
        gen_cfg["imageConfig"] = img_cfg
    parts = [{"inlineData": {"mimeType": mime, "data": base64.b64encode(raw_bytes).decode("ascii")}}]
    for r_bytes, r_mime in (extra_images or []):
        parts.append({"inlineData": {"mimeType": r_mime, "data": base64.b64encode(r_bytes).decode("ascii")}})
    parts.append({"text": prompt})
    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": gen_cfg,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as err:
        raise RuntimeError(_extract_http_error(err))

    for cand in data.get("candidates") or []:
        parts = ((cand.get("content") or {}).get("parts") or []) if isinstance(cand, dict) else []
        for part in parts:
            if not isinstance(part, dict):
                continue
            inline = part.get("inlineData") or part.get("inline_data")
            if isinstance(inline, dict) and inline.get("data"):
                out_mime = str(inline.get("mimeType") or inline.get("mime_type") or "image/png").lower()
                ext = "jpg" if ("jpeg" in out_mime or "jpg" in out_mime) else ("webp" if "webp" in out_mime else "png")
                return base64.b64decode(inline["data"]), ext
    raise RuntimeError(
        "No image returned by Gemini model. Use an image-output Gemini model (e.g. gemini-3.1-flash-lite-image)."
    )


def _openai_images_edit_endpoint(
    base_url: str,
    headers: dict[str, str],
    model: str,
    raw_bytes: bytes,
    mime: str,
    ext: str,
    prompt: str,
    timeout: int = 180,
    extra_images: list[tuple[bytes, str, str]] | None = None,
    transparent_bg: bool = False,
):
    boundary = "----RenderPalMultipartBoundary7MA4YWxkTrZu0gW"
    parts = []

    def _add_field(name: str, value: str):
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{value}\r\n".encode("utf-8")
        )

    _add_field("model", (model or "gpt-image-1").strip())
    _add_field("prompt", prompt)
    _add_field("n", "1")
    if transparent_bg:
        _add_field("background", "transparent")
        _add_field("output_format", "png")

    all_imgs = [(raw_bytes, mime, ext, f"guide.{ext}")]
    for i, (r_bytes, r_mime, r_ext) in enumerate(extra_images or [], start=2):
        all_imgs.append((r_bytes, r_mime, r_ext, f"ref_{i}.{r_ext}"))
    field_name = "image[]" if len(all_imgs) > 1 else "image"
    for ibytes, imime, _iext, fname in all_imgs:
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{field_name}"; filename="{fname}"\r\n'
                f"Content-Type: {imime}\r\n\r\n"
            ).encode("utf-8")
            + ibytes
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)

    req_headers = dict(headers)
    req_headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    url = base_url.rstrip("/") + "/images/edits"
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as err:
        raise RuntimeError(_extract_http_error(err))

    items = data.get("data") or []
    if not items:
        raise RuntimeError("No edited image data returned.")
    first = items[0]
    if first.get("b64_json"):
        raw = base64.b64decode(first["b64_json"])
        return raw, _sniff_image_ext(raw)
    if first.get("url"):
        return _download_url_bytes(first["url"], timeout=timeout)
    raise RuntimeError("Image edit response contained neither b64_json nor url.")


def edit_image(
    provider: str,
    base_url: str,
    api_key: str,
    model: str,
    prompt: str,
    image_path: str = "",
    image_data_url: str = "",
    aspect_ratio: str = "AUTO",
    image_size: str = "1K",
    timeout: int = 180,
    cancel_event=None,
    reference_paths: list[str] | None = None,
    transparent_bg: bool = False,
):
    """Transform a 3D guide image (+ optional reference images) into a finished AI render."""
    prov = (provider or "GEMINI").upper()
    if prov in ("ANTHROPIC", "CLAUDE_CLI"):
        raise RuntimeError(
            f"{prov} does not support image generation. Pick a dedicated Image Provider (OpenRouter, Gemini API, or OpenAI) in RenderPal Preferences."
        )
    raw_bytes, mime, ext, temp_path, disk_path = _load_image_for_edit(
        image_path=image_path,
        image_data_url=image_data_url,
    )
    valid_refs: list[tuple[str, bytes, str, str]] = []
    for rp in (reference_paths or [])[:4]:
        if rp and os.path.isfile(rp):
            rb, rm, rext, _, _ = _load_image_for_edit(image_path=rp)
            valid_refs.append((rp, rb, rm, rext))
    ref_disk_paths = [r[0] for r in valid_refs]

    try:
        if prov == "ANTIGRAVITY_CLI":
            return _edit_image_antigravity(
                custom_path=base_url,
                image_path=disk_path,
                prompt=prompt,
                aspect_ratio=aspect_ratio,
                image_size=image_size,
                timeout=max(180, timeout),
                cancel_event=cancel_event,
                reference_paths=ref_disk_paths,
            )

        if prov == "CODEX_CLI":
            return _edit_image_codex(
                custom_path=base_url,
                image_path=disk_path,
                prompt=prompt,
                aspect_ratio=aspect_ratio,
                image_size=image_size,
                timeout=max(180, timeout),
                cancel_event=cancel_event,
                reference_paths=ref_disk_paths,
            )
        if prov == "GEMINI":
            return _gemini_native_edit_image(
                api_key=api_key,
                model=model,
                raw_bytes=raw_bytes,
                mime=mime,
                prompt=prompt,
                aspect_ratio=aspect_ratio,
                image_size=image_size,
                timeout=timeout,
                extra_images=[(r[1], r[2]) for r in valid_refs],
            )
        headers = _build_headers(prov, api_key)
        if prov == "OPENROUTER":
            if not (api_key or "").strip():
                raise RuntimeError("OpenRouter API Key is empty. Enter it in RenderPal Preferences.")
            data_url = f"data:{mime};base64,{base64.b64encode(raw_bytes).decode('ascii')}"
            content_parts = [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": data_url}},
            ]
            for _, r_bytes, r_mime, _ in valid_refs:
                r_url = f"data:{r_mime};base64,{base64.b64encode(r_bytes).decode('ascii')}"
                content_parts.append({"type": "image_url", "image_url": {"url": r_url}})
            url = (base_url or PROVIDER_DEFAULTS["OPENROUTER"]["base_url"]).rstrip("/") + "/chat/completions"
            payload = {
                "model": (model or PROVIDER_DEFAULTS["OPENROUTER"]["image_model"]).strip(),
                "modalities": ["image", "text"],
                "messages": [{"role": "user", "content": content_parts}],
            }
            img_cfg = {}
            if aspect_ratio and aspect_ratio != "AUTO":
                img_cfg["aspect_ratio"] = aspect_ratio
            if image_size in ("1K", "2K", "4K", "8K"):
                img_cfg["image_size"] = image_size
            if img_cfg:
                payload["image_config"] = img_cfg
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8", errors="replace"))
            except urllib.error.HTTPError as err:
                raise RuntimeError(_extract_http_error(err))
            img_bytes, out_ext = _extract_image_from_chat_response(data)
            if img_bytes:
                return img_bytes, out_ext
            raise RuntimeError(
                "No image returned by OpenRouter model. Use a multimodal image model like google/gemini-3.1-flash-lite-image."
            )

        if not (api_key or "").strip():
            raise RuntimeError("OpenAI API Key is empty. Enter it in RenderPal Preferences.")
        return _openai_images_edit_endpoint(
            base_url=base_url or PROVIDER_DEFAULTS["OPENAI"]["base_url"],
            headers=headers,
            model=model,
            raw_bytes=raw_bytes,
            mime=mime,
            ext=ext,
            prompt=prompt,
            timeout=timeout,
            extra_images=[(r[1], r[2], r[3]) for r in valid_refs],
            transparent_bg=transparent_bg,
        )
    finally:
        if temp_path:
            try:
                os.remove(temp_path)
            except OSError:
                pass


# =============================================================================
# AI PROMPT ENHANCER & CONNECTION CHECK
# =============================================================================


def _anthropic_completion(
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    img_bytes: bytes | None = None,
    img_mime: str = "image/png",
    timeout: int = 90,
) -> str:
    if not (api_key or "").strip():
        raise RuntimeError("Anthropic API Key is empty.")
    mid = (model or "").strip() or PROVIDER_DEFAULTS["ANTHROPIC"]["enhancer_model"]
    content: list[dict] = []
    if img_bytes:
        content.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": img_mime,
                    "data": base64.b64encode(img_bytes).decode("ascii"),
                },
            }
        )
    content.append({"type": "text", "text": user_prompt})
    payload = {
        "model": mid,
        "max_tokens": 4096,
        "system": system_prompt,
        "messages": [{"role": "user", "content": content}],
    }
    url = (base_url or PROVIDER_DEFAULTS["ANTHROPIC"]["base_url"]).rstrip("/") + "/messages"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=_build_headers("ANTHROPIC", api_key),
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as err:
        raise RuntimeError(_extract_http_error(err))
    blocks = data.get("content") or []
    txt = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text").strip()
    if txt:
        return txt
    raise RuntimeError("Anthropic returned an empty response.")


def _claude_cli_completion(
    custom_path: str,
    model: str,
    prompt_text: str,
    timeout: int = 90,
    cancel_event=None,
) -> str:
    exe = resolve_cli_binary("CLAUDE_CLI", custom_path)
    if not exe:
        raise RuntimeError("Claude Code CLI (claude) not found. Install it or set its path in Preferences.")
    mid = (model or "").strip() or PROVIDER_DEFAULTS["CLAUDE_CLI"]["enhancer_model"]
    cmd = [exe, "-p", "--output-format", "json", "--model", mid]
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_subprocess_creationflags(),
    )
    try:
        proc.stdin.write(prompt_text)
        proc.stdin.close()
        out_raw = ""
        for raw_line in proc.stdout:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                raise RuntimeError("Cancelled.")
            out_raw += raw_line
        proc.wait(timeout=15)
        txt = out_raw.strip()
        if txt.startswith("{"):
            try:
                parsed = json.loads(txt)
                res = str(parsed.get("result") or "").strip()
                if res:
                    return res
            except Exception:
                pass
        if txt:
            return txt
    finally:
        if proc.poll() is None:
            proc.terminate()
    raise RuntimeError("Claude CLI returned an empty response.")


def enhance_prompt(
    provider: str,
    base_url: str,
    api_key: str,
    model: str,
    user_prompt: str,
    preset_name: str = "",
    guide_pass: str = "CURRENT",
    image_path: str = "",
    env_summary: str = "",
    film_look_text: str = "",
    protect_hero_material: bool = False,
    timeout: int = 60,
    cancel_event=None,
) -> str:
    """Expand a brief scene description into a photography-grade prompt preserving the 3D subject."""
    prov = (provider or "GEMINI").upper()
    brief = (user_prompt or "").strip() or "place this 3D subject in a realistic environment with natural lighting"
    preset_note = f" Target visual style: {preset_name}." if preset_name else ""
    env_note = (
        f" Required environment conditions (incorporate naturally): {env_summary}."
        if (env_summary or "").strip()
        else ""
    )
    film_note = (
        f" Target film look & color grade (incorporate naturally): {film_look_text}."
        if (film_look_text or "").strip()
        else ""
    )
    protect_note = (
        " CRITICAL: Keep the hero 3D object's original base colors, paint hues, and markings intact — "
        "only add realistic scene lighting, reflections, and subtle surface wear (scratches, dust, or wetness)."
        if protect_hero_material
        else ""
    )
    pass_note = (
        " The reference image is a grey clay/solid pass, so specify rich, physically plausible surface materials for the subject."
        if guide_pass == "CLAY"
        else ""
    )
    sys_msg = (
        "You are an expert 3D Look-Dev & Photography Prompt Writer. "
        "Rewrite the user's short scene description into one concise, vivid paragraph (50-95 words) suitable for an AI image-editing model. "
        "Keep the exact 3D subject, camera angle, silhouette, and proportions from the guide image intact while enriching environment, lighting direction, "
        "sky/atmosphere, ground contact shadows, and surface realism. "
        "Return ONLY the rewritten prompt text with no quotes, markdown, or commentary."
    )
    user_msg = f"User scene description: {brief}.{preset_note}{env_note}{film_note}{protect_note}{pass_note}"

    img_bytes = None
    img_mime = "image/png"
    if image_path and os.path.isfile(image_path):
        try:
            img_bytes, img_mime, _, _, _ = _load_image_for_edit(image_path=image_path)
        except Exception:
            img_bytes = None

    if prov == "GEMINI":
        if not (api_key or "").strip():
            raise RuntimeError("Gemini API Key is empty.")
        mid = (model or "").strip() or PROVIDER_DEFAULTS["GEMINI"]["enhancer_model"]
        if "image" in mid.lower() or "imagen" in mid.lower():
            mid = PROVIDER_DEFAULTS["GEMINI"]["enhancer_model"]
        if mid.startswith("models/"):
            mid = mid[len("models/"):]
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{mid}:generateContent?key={api_key.strip()}"
        parts = [{"text": f"{sys_msg}\n\n{user_msg}"}]
        if img_bytes:
            parts.insert(0, {"inlineData": {"mimeType": img_mime, "data": base64.b64encode(img_bytes).decode("ascii")}})
        payload = {"contents": [{"parts": parts}]}
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as err:
            raise RuntimeError(_extract_http_error(err))
        for cand in data.get("candidates") or []:
            cparts = ((cand.get("content") or {}).get("parts") or []) if isinstance(cand, dict) else []
            texts = [p.get("text", "") for p in cparts if isinstance(p, dict) and p.get("text")]
            if texts:
                return " ".join(texts).strip().strip('"')
        raise RuntimeError("Gemini prompt enhancer returned an empty response.")

    if prov in ("OPENROUTER", "OPENAI"):
        if not (api_key or "").strip():
            raise RuntimeError(f"{prov} API Key is empty.")
        mid = (model or "").strip() or PROVIDER_DEFAULTS[prov]["enhancer_model"]
        if prov == "OPENAI" and "image" in mid.lower():
            mid = PROVIDER_DEFAULTS["OPENAI"]["enhancer_model"]
        if prov == "OPENROUTER" and "image" in mid.lower():
            mid = PROVIDER_DEFAULTS["OPENROUTER"]["enhancer_model"]
        url = (base_url or PROVIDER_DEFAULTS[prov]["base_url"]).rstrip("/") + "/chat/completions"
        content = [{"type": "text", "text": user_msg}]
        if img_bytes:
            data_url = f"data:{img_mime};base64,{base64.b64encode(img_bytes).decode('ascii')}"
            content.append({"type": "image_url", "image_url": {"url": data_url}})
        payload = {
            "model": mid,
            "messages": [
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": content},
            ],
            "stream": False,
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=_build_headers(prov, api_key),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as err:
            raise RuntimeError(_extract_http_error(err))
        choices = data.get("choices") or []
        if choices:
            txt = (choices[0].get("message") or {}).get("content") or ""
            if isinstance(txt, str) and txt.strip():
                return txt.strip().strip('"')
        raise RuntimeError("Prompt enhancer returned an empty response.")

    if prov == "ANTIGRAVITY_CLI":
        exe = resolve_cli_binary("ANTIGRAVITY_CLI", base_url)
        if not exe:
            raise RuntimeError("Antigravity CLI (agy) not found.")
        mid = (model or "").strip() or PROVIDER_DEFAULTS["ANTIGRAVITY_CLI"]["enhancer_model"]
        cmd = [exe, "--input-format", "stream-json", "--output-format", "stream-json", "--disable-slash-commands", "--model", mid]
        prompt_text = f"{sys_msg}\n\n{user_msg}"
        if image_path and os.path.isfile(image_path):
            prompt_text += f"\n\nReference guide image path: {image_path}"
        stdin_payload = json.dumps({"event": "user", "message": {"content": prompt_text}}) + "\n"
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_subprocess_creationflags(),
        )
        try:
            proc.stdin.write(stdin_payload)
            proc.stdin.close()
            out_txt = ""
            for raw_line in proc.stdout:
                if cancel_event is not None and cancel_event.is_set():
                    proc.terminate()
                    raise RuntimeError("Cancelled.")
                line = raw_line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    evt = json.loads(line)
                except Exception:
                    continue
                if evt.get("event") == "result":
                    res = evt.get("result") or {}
                    out_txt = str(res.get("response") or "").strip()
            proc.wait(timeout=15)
            if out_txt:
                return out_txt.strip('"')
        finally:
            if proc.poll() is None:
                proc.terminate()
        raise RuntimeError("Antigravity CLI prompt enhancer returned an empty response.")

    if prov == "CLAUDE_CLI":
        candidates = [
            os.path.join(home, ".local", "bin", "claude.exe"),
            os.path.join(home, ".local", "bin", "claude"),
            os.path.join(appdata, "npm", "claude.cmd") if appdata else "",
            os.path.join(home, ".claude", "local", "claude.exe"),
            "/usr/local/bin/claude",
            "/opt/homebrew/bin/claude",
        ]
    elif prov == "CODEX_CLI":
        exe = resolve_cli_binary("CODEX_CLI", base_url)
        if not exe:
            raise RuntimeError("OpenAI Codex CLI (codex) not found.")
        cmd = [exe, "exec", "--json", "--ephemeral", "--skip-git-repo-check"]
        if image_path and os.path.isfile(image_path):
            cmd.extend(["-i", os.path.abspath(image_path)])
        cmd.append("-")
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_subprocess_creationflags(),
        )
        parts = []
        try:
            proc.stdin.write(f"{sys_msg}\n\n{user_msg}")
            proc.stdin.close()
            for raw_line in proc.stdout:
                if cancel_event is not None and cancel_event.is_set():
                    proc.terminate()
                    raise RuntimeError("Cancelled.")
                line = raw_line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    evt = json.loads(line)
                except Exception:
                    continue
                item = evt.get("item")
                if isinstance(item, dict) and item.get("type") in ("agent_message", "message"):
                    txt = item.get("text") or ""
                    if txt:
                        parts.append(txt)
            proc.wait(timeout=15)
            out_txt = "\n".join(parts).strip()
            if out_txt:
                return out_txt.strip('"')
        finally:
            if proc.poll() is None:
                proc.terminate()
        raise RuntimeError("Codex CLI prompt enhancer returned an empty response.")

    if prov == "ANTHROPIC":
        return _anthropic_completion(
            base_url=base_url,
            api_key=api_key,
            model=model or PROVIDER_DEFAULTS["ANTHROPIC"]["enhancer_model"],
            system_prompt=sys_msg,
            user_prompt=user_msg,
            img_bytes=img_bytes,
            img_mime=img_mime,
            timeout=timeout,
        ).strip('"')

    if prov == "CLAUDE_CLI":
        pt = f"{sys_msg}\n\n{user_msg}"
        if image_path and os.path.isfile(image_path):
            pt += f"\n\nReference guide image path: {image_path}"
        return _claude_cli_completion(base_url, model, pt, timeout=timeout, cancel_event=cancel_event).strip('"')

    raise RuntimeError(f"Unsupported provider: {prov}")


def _dedupe_sorted(items: list[str]) -> list[str]:
    seen = set()
    out = []
    for x in items:
        s = str(x or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    out.sort(key=str.lower)
    return out


def _categorize_gemini_models(models_list: list[dict]) -> dict[str, list[str]]:
    image_models: list[str] = []
    enhancer_models: list[str] = []
    for item in models_list or []:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("name") or "").strip()
        if mid.startswith("models/"):
            mid = mid[len("models/"):]
        if not mid:
            continue
        low = mid.lower()
        methods = [str(m) for m in (item.get("supportedGenerationMethods") or [])]
        if "image" in low or "imagen" in low:
            image_models.append(mid)
        if "generateContent" in methods and not any(
            bad in low for bad in ("imagen", "embedding", "aqa", "tts", "veo", "lyria")
        ):
            enhancer_models.append(mid)
    return {
        "image": _dedupe_sorted(image_models),
        "enhancer": _dedupe_sorted(enhancer_models),
        "vision": _dedupe_sorted(enhancer_models),
    }


def _categorize_openrouter_models(models_list: list[dict]) -> dict[str, list[str]]:
    image_models: list[str] = []
    enhancer_models: list[str] = []
    vision_models: list[str] = []
    for item in models_list or []:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or "").strip()
        if not mid:
            continue
        low = mid.lower()
        arch = item.get("architecture") if isinstance(item.get("architecture"), dict) else {}
        in_mods = [str(m).lower() for m in (arch.get("input_modalities") or [])]
        out_mods = [str(m).lower() for m in (arch.get("output_modalities") or [])]
        if "image" in out_mods or (not out_mods and any(k in low for k in ("-image", "/flux", "dall-e", "gpt-image"))):
            image_models.append(mid)
        if "text" in out_mods or not out_mods:
            if not any(bad in low for bad in ("flux", "dall-e", "sdxl", "stable-diffusion")):
                enhancer_models.append(mid)
                if "image" in in_mods or any(k in low for k in ("gemini", "gpt-4", "gpt-5", "claude", "qwen", "vl")):
                    vision_models.append(mid)
    return {
        "image": _dedupe_sorted(image_models),
        "enhancer": _dedupe_sorted(enhancer_models),
        "vision": _dedupe_sorted(vision_models or enhancer_models),
    }


def _categorize_openai_models(models_list: list[dict]) -> dict[str, list[str]]:
    image_models: list[str] = []
    enhancer_models: list[str] = []
    for item in models_list or []:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or "").strip()
        if not mid:
            continue
        low = mid.lower()
        if low.startswith(("gpt-image", "dall-e")):
            image_models.append(mid)
        elif low.startswith(("gpt-", "o1", "o3", "o4")) and not any(
            bad in low for bad in ("audio", "realtime", "transcribe", "tts", "image", "search", "instruct")
        ):
            enhancer_models.append(mid)
    return {
        "image": _dedupe_sorted(image_models),
        "enhancer": _dedupe_sorted(enhancer_models),
        "vision": _dedupe_sorted(enhancer_models),
    }


def fetch_models(provider: str, base_url: str, api_key: str, timeout: int = 20) -> tuple[bool, str, dict[str, list[str]]]:
    """Fetch and categorize available image, enhancer, and vision models for the configured provider."""
    prov = (provider or "GEMINI").upper()
    empty = {"image": [], "enhancer": [], "vision": []}

    if is_cli_provider(prov):
        exe = resolve_cli_binary(prov, base_url)
        if not exe:
            label = "Antigravity (agy)" if prov == "ANTIGRAVITY_CLI" else "OpenAI Codex (codex)"
            return False, f"{label} CLI not found. Install it or set its path.", empty
        try:
            proc = subprocess.run(
                [exe, "--version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=min(timeout, 12),
                creationflags=_subprocess_creationflags(),
            )
            lines = (proc.stdout or proc.stderr or "").strip().splitlines()
            ver = lines[0].strip() if lines else os.path.basename(exe)
            if proc.returncode != 0 and not ver:
                return False, f"CLI exited with code {proc.returncode}", empty
            if prov == "ANTIGRAVITY_CLI":
                cli_text = [
                    "gemini-3.8-flash-medium",
                    "gemini-3.8-flash-low",
                    "gemini-4-hydrogen-medium",
                    "gemini-4-neon-medium",
                ]
                models = {
                    "image": ["antigravity-image-generator"],
                    "enhancer": cli_text,
                    "vision": cli_text,
                }
            elif prov == "CLAUDE_CLI":
                cli_text = [
                    "claude-sonnet-5-5",
                    "claude-haiku-5-5",
                    "claude-opus-5-5",
                ]
                models = {
                    "image": [],
                    "enhancer": cli_text,
                    "vision": cli_text,
                }
            else:
                cli_text = ["gpt-5.4", "gpt-5.3-codex", "o4-mini"]
                models = {
                    "image": ["codex-image-generator"],
                    "enhancer": cli_text,
                    "vision": cli_text,
                }
            return True, f"Connected ({ver})", models
        except Exception as exc:
            return False, f"CLI check failed: {exc}", empty

    if not (api_key or "").strip():
        return False, "API Key is empty.", empty

    if prov == "ANTHROPIC":
        url = (base_url or PROVIDER_DEFAULTS["ANTHROPIC"]["base_url"]).rstrip("/") + "/models"
        req = urllib.request.Request(url, headers=_build_headers("ANTHROPIC", api_key), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            ids = _dedupe_sorted([str(m.get("id") or "") for m in (data.get("data") or []) if isinstance(m, dict)])
            return True, f"Connected — {len(ids)} Claude models", {"image": [], "enhancer": ids, "vision": ids}
        except urllib.error.HTTPError as err:
            return False, _extract_http_error(err), empty
        except Exception as exc:
            return False, str(exc), empty

    if prov == "GEMINI":
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key.strip()}"
        req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            raw_list = data.get("models") or []
            cats = _categorize_gemini_models(raw_list)
            return True, f"Connected — {len(raw_list)} Gemini models", cats
        except urllib.error.HTTPError as err:
            return False, _extract_http_error(err), empty
        except Exception as exc:
            return False, str(exc), empty

    url = (base_url or PROVIDER_DEFAULTS.get(prov, {}).get("base_url", "")).rstrip("/") + "/models"
    req = urllib.request.Request(url, headers=_build_headers(prov, api_key), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        raw_list = data.get("data") or []
        if prov == "OPENROUTER":
            cats = _categorize_openrouter_models(raw_list)
        else:
            cats = _categorize_openai_models(raw_list)
        return True, f"Connected — {len(raw_list)} models", cats
    except urllib.error.HTTPError as err:
        return False, _extract_http_error(err), empty
    except Exception as exc:
        return False, str(exc), empty


def vision_json_completion(
    provider: str,
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    image_path: str,
    timeout: int = 90,
    cancel_event=None,
) -> str:
    """Analyze an image with a Vision AI model and return its text/JSON response."""
    prov = (provider or "GEMINI").upper()
    raw_bytes, img_mime, _, temp_path, disk_path = _load_image_for_edit(image_path=image_path)
    try:
        if prov == "GEMINI":
            if not (api_key or "").strip():
                raise RuntimeError("Gemini API Key is empty.")
            mid = (model or "").strip() or PROVIDER_DEFAULTS["GEMINI"]["vision_model"]
            if "image" in mid.lower() or "imagen" in mid.lower():
                mid = PROVIDER_DEFAULTS["GEMINI"]["vision_model"]
            if mid.startswith("models/"):
                mid = mid[len("models/"):]
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{mid}:generateContent?key={api_key.strip()}"
            payload = {
                "contents": [
                    {
                        "parts": [
                            {"inlineData": {"mimeType": img_mime, "data": base64.b64encode(raw_bytes).decode("ascii")}},
                            {"text": f"{system_prompt}\n\n{user_prompt}"},
                        ]
                    }
                ]
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8", errors="replace"))
            except urllib.error.HTTPError as err:
                raise RuntimeError(_extract_http_error(err))
            for cand in data.get("candidates") or []:
                cparts = ((cand.get("content") or {}).get("parts") or []) if isinstance(cand, dict) else []
                texts = [p.get("text", "") for p in cparts if isinstance(p, dict) and p.get("text")]
                if texts:
                    return " ".join(texts).strip()
            raise RuntimeError("Gemini Vision model returned an empty response.")

        if prov in ("OPENROUTER", "OPENAI"):
            if not (api_key or "").strip():
                raise RuntimeError(f"{prov} API Key is empty.")
            mid = (model or "").strip() or PROVIDER_DEFAULTS[prov]["vision_model"]
            if "image" in mid.lower():
                mid = PROVIDER_DEFAULTS[prov]["vision_model"]
            url = (base_url or PROVIDER_DEFAULTS[prov]["base_url"]).rstrip("/") + "/chat/completions"
            data_url = f"data:{img_mime};base64,{base64.b64encode(raw_bytes).decode('ascii')}"
            payload = {
                "model": mid,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": user_prompt},
                            {"type": "image_url", "image_url": {"url": data_url}},
                        ],
                    },
                ],
                "stream": False,
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers=_build_headers(prov, api_key),
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8", errors="replace"))
            except urllib.error.HTTPError as err:
                raise RuntimeError(_extract_http_error(err))
            choices = data.get("choices") or []
            if choices:
                txt = (choices[0].get("message") or {}).get("content") or ""
                if isinstance(txt, str) and txt.strip():
                    return txt.strip()
            raise RuntimeError("Vision model returned an empty response.")

        if prov == "ANTIGRAVITY_CLI":
            exe = resolve_cli_binary("ANTIGRAVITY_CLI", base_url)
            if not exe:
                raise RuntimeError("Antigravity CLI (agy) not found.")
            mid = (model or "").strip() or PROVIDER_DEFAULTS["ANTIGRAVITY_CLI"]["vision_model"]
            cmd = [exe, "--input-format", "stream-json", "--output-format", "stream-json", "--disable-slash-commands", "--model", mid]
            prompt_text = f"{system_prompt}\n\n{user_prompt}\n\nInspect the image file at: {disk_path}"
            stdin_payload = json.dumps({"event": "user", "message": {"content": prompt_text}}) + "\n"
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_subprocess_creationflags(),
            )
            try:
                proc.stdin.write(stdin_payload)
                proc.stdin.close()
                out_txt = ""
                for raw_line in proc.stdout:
                    if cancel_event is not None and cancel_event.is_set():
                        proc.terminate()
                        raise RuntimeError("Cancelled.")
                    line = raw_line.strip()
                    if not line.startswith("{"):
                        continue
                    try:
                        evt = json.loads(line)
                    except Exception:
                        continue
                    if evt.get("event") == "result":
                        res = evt.get("result") or {}
                        out_txt = str(res.get("response") or "").strip()
                proc.wait(timeout=15)
                if out_txt:
                    return out_txt
            finally:
                if proc.poll() is None:
                    proc.terminate()
            raise RuntimeError("Antigravity CLI Vision returned an empty response.")

        if prov == "ANTHROPIC":
            return _anthropic_completion(
                base_url=base_url,
                api_key=api_key,
                model=model or PROVIDER_DEFAULTS["ANTHROPIC"]["vision_model"],
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                img_bytes=raw_bytes,
                img_mime=img_mime,
                timeout=timeout,
            )

        if prov == "CLAUDE_CLI":
            pt = f"{system_prompt}\n\n{user_prompt}\n\nInspect the image file at: {disk_path}"
            return _claude_cli_completion(base_url, model, pt, timeout=timeout, cancel_event=cancel_event)

        if prov == "CODEX_CLI":
            exe = resolve_cli_binary("CODEX_CLI", base_url)
            if not exe:
                raise RuntimeError("OpenAI Codex CLI (codex) not found.")
            cmd = [exe, "exec", "--json", "--ephemeral", "--skip-git-repo-check", "-i", os.path.abspath(disk_path), "-"]
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_subprocess_creationflags(),
            )
            parts = []
            try:
                proc.stdin.write(f"{system_prompt}\n\n{user_prompt}")
                proc.stdin.close()
                for raw_line in proc.stdout:
                    if cancel_event is not None and cancel_event.is_set():
                        proc.terminate()
                        raise RuntimeError("Cancelled.")
                    line = raw_line.strip()
                    if not line.startswith("{"):
                        continue
                    try:
                        evt = json.loads(line)
                    except Exception:
                        continue
                    item = evt.get("item")
                    if isinstance(item, dict) and item.get("type") in ("agent_message", "message"):
                        txt = item.get("text") or ""
                        if txt:
                            parts.append(txt)
                proc.wait(timeout=15)
                out_txt = "\n".join(parts).strip()
                if out_txt:
                    return out_txt
            finally:
                if proc.poll() is None:
                    proc.terminate()
            raise RuntimeError("Codex CLI Vision returned an empty response.")

        raise RuntimeError(f"Unsupported provider: {prov}")
    finally:
        if temp_path:
            try:
                os.remove(temp_path)
            except OSError:
                pass


def text_json_completion(
    provider: str,
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout: int = 90,
    cancel_event=None,
) -> str:
    """Text-only structured JSON completion across all 5 providers (used for 3D Blockout generation)."""
    prov = (provider or "GEMINI").upper()

    if prov == "GEMINI":
        if not (api_key or "").strip():
            raise RuntimeError("Gemini API Key is empty.")
        mid = (model or "").strip() or PROVIDER_DEFAULTS["GEMINI"]["enhancer_model"]
        if "image" in mid.lower() or "imagen" in mid.lower():
            mid = PROVIDER_DEFAULTS["GEMINI"]["enhancer_model"]
        if mid.startswith("models/"):
            mid = mid[len("models/"):]
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{mid}:generateContent?key={api_key.strip()}"
        payload = {"contents": [{"parts": [{"text": f"{system_prompt}\n\n{user_prompt}"}]}]}
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as err:
            raise RuntimeError(_extract_http_error(err))
        for cand in data.get("candidates") or []:
            cparts = ((cand.get("content") or {}).get("parts") or []) if isinstance(cand, dict) else []
            texts = [p.get("text", "") for p in cparts if isinstance(p, dict) and p.get("text")]
            if texts:
                return " ".join(texts).strip()
        raise RuntimeError("Gemini returned an empty response.")

    if prov in ("OPENROUTER", "OPENAI"):
        if not (api_key or "").strip():
            raise RuntimeError(f"{prov} API Key is empty.")
        mid = (model or "").strip() or PROVIDER_DEFAULTS[prov]["enhancer_model"]
        if "image" in mid.lower():
            mid = PROVIDER_DEFAULTS[prov]["enhancer_model"]
        url = (base_url or PROVIDER_DEFAULTS[prov]["base_url"]).rstrip("/") + "/chat/completions"
        payload = {
            "model": mid,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=_build_headers(prov, api_key),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as err:
            raise RuntimeError(_extract_http_error(err))
        choices = data.get("choices") or []
        if choices:
            txt = (choices[0].get("message") or {}).get("content") or ""
            if isinstance(txt, str) and txt.strip():
                return txt.strip()
        raise RuntimeError("Model returned an empty response.")

    if prov == "ANTIGRAVITY_CLI":
        exe = resolve_cli_binary("ANTIGRAVITY_CLI", base_url)
        if not exe:
            raise RuntimeError("Antigravity CLI (agy) not found.")
        mid = (model or "").strip() or PROVIDER_DEFAULTS["ANTIGRAVITY_CLI"]["enhancer_model"]
        cmd = [exe, "--input-format", "stream-json", "--output-format", "stream-json", "--disable-slash-commands", "--model", mid]
        stdin_payload = json.dumps({"event": "user", "message": {"content": f"{system_prompt}\n\n{user_prompt}"}}) + "\n"
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_subprocess_creationflags(),
        )
        try:
            proc.stdin.write(stdin_payload)
            proc.stdin.close()
            out_txt = ""
            for raw_line in proc.stdout:
                if cancel_event is not None and cancel_event.is_set():
                    proc.terminate()
                    raise RuntimeError("Cancelled.")
                line = raw_line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    evt = json.loads(line)
                except Exception:
                    continue
                if evt.get("event") == "result":
                    res = evt.get("result") or {}
                    out_txt = str(res.get("response") or "").strip()
            proc.wait(timeout=15)
            if out_txt:
                return out_txt
        finally:
            if proc.poll() is None:
                proc.terminate()
        raise RuntimeError("Antigravity CLI returned an empty response.")

    if prov == "CLAUDE_CLI":
        candidates = [
            os.path.join(home, ".local", "bin", "claude.exe"),
            os.path.join(home, ".local", "bin", "claude"),
            os.path.join(appdata, "npm", "claude.cmd") if appdata else "",
            os.path.join(home, ".claude", "local", "claude.exe"),
            "/usr/local/bin/claude",
            "/opt/homebrew/bin/claude",
        ]
    elif prov == "CODEX_CLI":
        exe = resolve_cli_binary("CODEX_CLI", base_url)
        if not exe:
            raise RuntimeError("OpenAI Codex CLI (codex) not found.")
        cmd = [exe, "exec", "--json", "--ephemeral", "--skip-git-repo-check", "-"]
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_subprocess_creationflags(),
        )
        parts = []
        try:
            proc.stdin.write(f"{system_prompt}\n\n{user_prompt}")
            proc.stdin.close()
            for raw_line in proc.stdout:
                if cancel_event is not None and cancel_event.is_set():
                    proc.terminate()
                    raise RuntimeError("Cancelled.")
                line = raw_line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    evt = json.loads(line)
                except Exception:
                    continue
                item = evt.get("item")
                if isinstance(item, dict) and item.get("type") in ("agent_message", "message"):
                    txt = item.get("text") or ""
                    if txt:
                        parts.append(txt)
            proc.wait(timeout=15)
            out_txt = "\n".join(parts).strip()
            if out_txt:
                return out_txt
        finally:
            if proc.poll() is None:
                proc.terminate()
        raise RuntimeError("Codex CLI returned an empty response.")

    if prov == "ANTHROPIC":
        return _anthropic_completion(
            base_url=base_url,
            api_key=api_key,
            model=model or PROVIDER_DEFAULTS["ANTHROPIC"]["enhancer_model"],
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            timeout=timeout,
        )

    if prov == "CLAUDE_CLI":
        return _claude_cli_completion(
            base_url,
            model,
            f"{system_prompt}\n\n{user_prompt}",
            timeout=timeout,
            cancel_event=cancel_event,
        )

    raise RuntimeError(f"Unsupported provider: {prov}")


def test_connection(provider: str, base_url: str, api_key: str, timeout: int = 15) -> tuple[bool, str]:
    """Verify connectivity or CLI availability for the configured provider."""
    ok, msg, _ = fetch_models(provider, base_url, api_key, timeout=timeout)
    return ok, msg
