"""Addon preferences and provider configuration for RenderPal."""

from __future__ import annotations

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, IntProperty, StringProperty

from . import api_client, updater

PROVIDER_ITEMS = (
    ("GEMINI", "Google Gemini API", "Direct Google AI Studio API"),
    ("OPENROUTER", "OpenRouter", "Access Gemini, Claude, GPT, and Flux models via OpenRouter"),
    ("OPENAI", "OpenAI", "OpenAI API"),
    ("ANTHROPIC", "Anthropic (Claude API)", "Direct Anthropic Claude API (pair with a dedicated Image Provider below)"),
    ("ANTIGRAVITY_CLI", "Antigravity CLI (agy)", "Use your Antigravity subscription CLI (zero API cost)"),
    ("CODEX_CLI", "OpenAI Codex CLI (codex)", "Use your ChatGPT/Codex subscription CLI (zero API cost)"),
    ("CLAUDE_CLI", "Claude Code CLI (claude)", "Use your Claude subscription CLI (pair with a dedicated Image Provider below)"),
)

IMAGE_PROVIDER_ITEMS = (
    ("SAME", "Same as AI Provider", "Use the main AI Provider for image generation (when supported)"),
    ("OPENROUTER", "OpenRouter", "Use OpenRouter for image generation (Nano Banana 2.1, Gemini 3.1 Flash, Flux)"),
    ("GEMINI", "Google Gemini API", "Use Google AI Studio directly for image generation"),
    ("OPENAI", "OpenAI", "Use OpenAI /images/edits (gpt-image-1)"),
    ("ANTIGRAVITY_CLI", "Antigravity CLI (agy)", "Use Antigravity CLI image-generator"),
    ("CODEX_CLI", "OpenAI Codex CLI (codex)", "Use Codex CLI image_generation"),
)

IMAGE_CAPABLE_PROVIDERS = ("GEMINI", "OPENROUTER", "OPENAI", "ANTIGRAVITY_CLI", "CODEX_CLI")

_KEY_ATTR_MAP = {
    "GEMINI": "api_key_gemini",
    "OPENROUTER": "api_key_openrouter",
    "OPENAI": "api_key_openai",
    "ANTHROPIC": "api_key_anthropic",
}

_MODEL_ATTR_MAP = {
    "GEMINI": "model_gemini",
    "OPENROUTER": "model_openrouter",
    "OPENAI": "model_openai",
    "ANTIGRAVITY_CLI": "model_antigravity",
    "CODEX_CLI": "model_codex",
}

_ENHANCER_ATTR_MAP = {
    "GEMINI": "enhancer_gemini",
    "OPENROUTER": "enhancer_openrouter",
    "OPENAI": "enhancer_openai",
    "ANTHROPIC": "enhancer_anthropic",
    "ANTIGRAVITY_CLI": "enhancer_antigravity",
    "CODEX_CLI": "enhancer_codex",
    "CLAUDE_CLI": "enhancer_claude",
}

_VISION_ATTR_MAP = {
    "GEMINI": "vision_gemini",
    "OPENROUTER": "vision_openrouter",
    "OPENAI": "vision_openai",
    "ANTHROPIC": "vision_anthropic",
    "ANTIGRAVITY_CLI": "vision_antigravity",
    "CODEX_CLI": "vision_codex",
    "CLAUDE_CLI": "vision_claude",
}

_RECOMMENDED_MODELS = {
    "GEMINI": (
        ("gemini-nano-banana-2.1", "Nano Banana 2.1"),
        ("gemini-3.1-flash-lite-image", "3.1 Flash Lite"),
        ("gemini-3.1-flash-image", "3.1 Flash (NB 2)"),
    ),
    "OPENROUTER": (
        ("google/gemini-nano-banana-2.1", "Nano Banana 2.1"),
        ("google/gemini-3.1-flash-lite-image", "3.1 Flash Lite"),
        ("google/gemini-3.1-flash-image", "3.1 Flash (NB 2)"),
        ("black-forest-labs/flux-3-image", "Flux 3"),
    ),
    "OPENAI": (
        ("gpt-image-1", "gpt-image-1"),
    ),
    "ANTIGRAVITY_CLI": (
        ("antigravity-image-generator", "Antigravity Image Gen"),
    ),
    "CODEX_CLI": (
        ("codex-image-generator", "Codex Image Gen"),
    ),
}

_RECOMMENDED_ENHANCER_MODELS = {
    "GEMINI": ("gemini-2.5-flash", "gemini-3.8-flash", "gemini-2.5-flash-lite"),
    "OPENROUTER": ("google/gemini-2.5-flash-lite", "google/gemini-3.8-flash", "openai/gpt-4.1-mini", "anthropic/claude-haiku-5.5"),
    "OPENAI": ("gpt-4.1-mini", "gpt-4.1", "o4-mini"),
    "ANTHROPIC": ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"),
    "ANTIGRAVITY_CLI": ("gemini-3.8-flash-medium", "gemini-3.8-flash-low", "gemini-4-hydrogen-medium", "gemini-4-neon-medium"),
    "CODEX_CLI": ("gpt-5.4", "gpt-5.3-codex", "o4-mini"),
    "CLAUDE_CLI": ("claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-5-5"),
}

_RECOMMENDED_VISION_MODELS = {
    "GEMINI": ("gemini-2.5-flash", "gemini-3.8-flash", "gemini-2.5-flash-lite"),
    "OPENROUTER": ("google/gemini-2.5-flash-lite", "google/gemini-3.8-flash", "openai/gpt-4.1-mini", "anthropic/claude-haiku-5.5"),
    "OPENAI": ("gpt-4.1-mini", "gpt-4.1"),
    "ANTHROPIC": ("claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-5-5"),
    "ANTIGRAVITY_CLI": ("gemini-3.8-flash-medium", "gemini-4-hydrogen-medium"),
    "CODEX_CLI": ("gpt-5.4", "o4-mini"),
    "CLAUDE_CLI": ("claude-sonnet-5-5", "claude-haiku-5-5"),
}

_sync_guard = False


def get_effective_image_provider(prefs) -> str:
    if prefs is None:
        return "GEMINI"
    ip = (getattr(prefs, "image_provider", "SAME") or "SAME").upper()
    if ip == "SAME":
        return (getattr(prefs, "provider", "GEMINI") or "GEMINI").upper()
    return ip


def _fill_collection(coll, curated: list[str], fetched: list[str]) -> None:
    seen: set[str] = set()
    coll.clear()
    for mid in curated + fetched:
        s = str(mid or "").strip()
        if s and s not in seen:
            seen.add(s)
            item = coll.add()
            item.name = s


def populate_model_lists(
    prefs,
    categorized: dict[str, list[str]] | None = None,
    image_categorized: dict[str, list[str]] | None = None,
) -> None:
    """Populate enhancer, vision, and image model collections for their respective active providers."""
    if prefs is None:
        return
    prov = (getattr(prefs, "provider", "GEMINI") or "GEMINI").upper()
    img_prov = get_effective_image_provider(prefs)

    if categorized is not None or len(prefs.available_enhancer_models) == 0:
        cats = categorized or {}
        _fill_collection(
            prefs.available_enhancer_models,
            list(_RECOMMENDED_ENHANCER_MODELS.get(prov, ())),
            list(cats.get("enhancer") or []),
        )
        _fill_collection(
            prefs.available_vision_models,
            list(_RECOMMENDED_VISION_MODELS.get(prov, ())),
            list(cats.get("vision") or cats.get("enhancer") or []),
        )

    img_source = image_categorized if image_categorized is not None else (categorized if img_prov == prov else {})
    if image_categorized is not None or img_prov == prov or len(prefs.available_image_models) == 0:
        _fill_collection(
            prefs.available_image_models,
            [mid for mid, _ in _RECOMMENDED_MODELS.get(img_prov, ())],
            list((img_source or {}).get("image") or []),
        )


def _sync_image_model_for_provider(prefs) -> None:
    img_prov = get_effective_image_provider(prefs)
    mattr = _MODEL_ATTR_MAP.get(img_prov, "")
    stored_m = getattr(prefs, mattr, "") if mattr else ""
    default_m = api_client.PROVIDER_DEFAULTS.get(img_prov, {}).get("image_model", "")
    prefs.image_model = stored_m or default_m
    _fill_collection(
        prefs.available_image_models,
        [mid for mid, _ in _RECOMMENDED_MODELS.get(img_prov, ())],
        [],
    )


def _on_provider_change(self, _context):
    global _sync_guard
    if _sync_guard:
        return
    _sync_guard = True
    try:
        prov = (self.provider or "GEMINI").upper()
        kattr = _KEY_ATTR_MAP.get(prov, "")
        self.api_key = getattr(self, kattr, "") if kattr else ""

        eattr = _ENHANCER_ATTR_MAP.get(prov, "")
        stored_e = getattr(self, eattr, "") if eattr else ""
        default_e = api_client.PROVIDER_DEFAULTS.get(prov, {}).get("enhancer_model", "")
        self.enhancer_model = stored_e or default_e

        vattr = _VISION_ATTR_MAP.get(prov, "")
        stored_v = getattr(self, vattr, "") if vattr else ""
        default_v = api_client.PROVIDER_DEFAULTS.get(prov, {}).get("vision_model", "")
        self.vision_model = stored_v or default_v

        _fill_collection(
            self.available_enhancer_models,
            list(_RECOMMENDED_ENHANCER_MODELS.get(prov, ())),
            [],
        )
        _fill_collection(
            self.available_vision_models,
            list(_RECOMMENDED_VISION_MODELS.get(prov, ())),
            [],
        )

        if (getattr(self, "image_provider", "SAME") or "SAME").upper() == "SAME":
            _sync_image_model_for_provider(self)
    finally:
        _sync_guard = False


def _on_image_provider_change(self, _context):
    global _sync_guard
    if _sync_guard:
        return
    _sync_guard = True
    try:
        _sync_image_model_for_provider(self)
    finally:
        _sync_guard = False


def _on_api_key_change(self, _context):
    global _sync_guard
    if _sync_guard:
        return
    _sync_guard = True
    try:
        prov = (self.provider or "GEMINI").upper()
        kattr = _KEY_ATTR_MAP.get(prov, "")
        if kattr and hasattr(self, kattr):
            setattr(self, kattr, self.api_key)
    finally:
        _sync_guard = False


def _on_image_model_change(self, _context):
    global _sync_guard
    if _sync_guard:
        return
    _sync_guard = True
    try:
        img_prov = get_effective_image_provider(self)
        mattr = _MODEL_ATTR_MAP.get(img_prov, "")
        if mattr and hasattr(self, mattr):
            setattr(self, mattr, self.image_model)
    finally:
        _sync_guard = False


def _on_enhancer_model_change(self, _context):
    global _sync_guard
    if _sync_guard:
        return
    _sync_guard = True
    try:
        prov = (self.provider or "GEMINI").upper()
        eattr = _ENHANCER_ATTR_MAP.get(prov, "")
        if eattr and hasattr(self, eattr):
            setattr(self, eattr, self.enhancer_model)
    finally:
        _sync_guard = False


def _on_vision_model_change(self, _context):
    global _sync_guard
    if _sync_guard:
        return
    _sync_guard = True
    try:
        prov = (self.provider or "GEMINI").upper()
        vattr = _VISION_ATTR_MAP.get(prov, "")
        if vattr and hasattr(self, vattr):
            setattr(self, vattr, self.vision_model)
    finally:
        _sync_guard = False


def get_prefs(context=None):
    ctx = context or getattr(bpy, "context", None)
    if ctx is None or getattr(ctx, "preferences", None) is None:
        return None
    addon = ctx.preferences.addons.get(__package__)
    return addon.preferences if addon else None


def sync_provider_model_defaults(prefs) -> None:
    """Fix any stale/unprefixed model IDs on upgrade (e.g. OpenRouter missing 'provider/')."""
    global _sync_guard
    if prefs is None or _sync_guard:
        return
    prov = (getattr(prefs, "provider", "GEMINI") or "GEMINI").upper()
    img_prov = get_effective_image_provider(prefs)
    _sync_guard = True
    try:
        if prov == "OPENROUTER":
            defaults = api_client.PROVIDER_DEFAULTS["OPENROUTER"]
            for prop_name, key in (("enhancer_model", "enhancer_model"), ("vision_model", "vision_model")):
                val = (getattr(prefs, prop_name, "") or "").strip()
                if not val or "/" not in val:
                    setattr(prefs, prop_name, defaults[key])
                    if prop_name == "vision_model":
                        prefs.vision_openrouter = defaults[key]
                    else:
                        prefs.enhancer_openrouter = defaults[key]
        if img_prov == "OPENROUTER":
            defaults = api_client.PROVIDER_DEFAULTS["OPENROUTER"]
            val = (getattr(prefs, "image_model", "") or "").strip()
            if not val or "/" not in val:
                prefs.image_model = defaults["image_model"]
                prefs.model_openrouter = defaults["image_model"]
    finally:
        _sync_guard = False


def _resolve_provider_creds(prefs, prov: str) -> tuple[str, str, bool, str]:
    defaults = api_client.PROVIDER_DEFAULTS.get(prov, api_client.PROVIDER_DEFAULTS["GEMINI"])
    if prov == "ANTIGRAVITY_CLI":
        cli_path = (getattr(prefs, "cli_path_antigravity", "") or "").strip()
        exe = api_client.resolve_cli_binary(prov, cli_path)
        return cli_path, "", bool(exe), ("Ready (agy)" if exe else "agy CLI not found")
    if prov == "CODEX_CLI":
        cli_path = (getattr(prefs, "cli_path_codex", "") or "").strip()
        exe = api_client.resolve_cli_binary(prov, cli_path)
        return cli_path, "", bool(exe), ("Ready (codex)" if exe else "codex CLI not found")
    if prov == "CLAUDE_CLI":
        cli_path = (getattr(prefs, "cli_path_claude", "") or "").strip()
        exe = api_client.resolve_cli_binary(prov, cli_path)
        return cli_path, "", bool(exe), ("Ready (claude)" if exe else "claude CLI not found")

    kattr = _KEY_ATTR_MAP.get(prov, "")
    key = (getattr(prefs, kattr, "") if kattr else "") or ""
    if not key.strip() and prov == (getattr(prefs, "provider", "") or "").upper():
        key = getattr(prefs, "api_key", "") or ""
    key = key.strip()
    return defaults["base_url"], key, bool(key), ("API Key set" if key else f"Set {prov} API Key")


def resolve_active_config(prefs) -> dict:
    """Resolve the main AI Provider (Enhance, 3D Blockout, Vision)."""
    if not prefs:
        d = api_client.PROVIDER_DEFAULTS["GEMINI"]
        return {
            "provider": "GEMINI",
            "base_url": d["base_url"],
            "api_key": "",
            "image_model": d["image_model"],
            "enhancer_model": d["enhancer_model"],
            "vision_model": d["vision_model"],
            "configured": False,
            "status_hint": "Preferences unavailable",
        }

    prov = (prefs.provider or "GEMINI").upper()
    defaults = api_client.PROVIDER_DEFAULTS.get(prov, api_client.PROVIDER_DEFAULTS["GEMINI"])
    enhancer_model = (prefs.enhancer_model or "").strip() or defaults["enhancer_model"]
    vision_model = (getattr(prefs, "vision_model", "") or "").strip() or defaults["vision_model"]
    if prov == "OPENROUTER":
        if "/" not in enhancer_model:
            enhancer_model = defaults["enhancer_model"]
        if "/" not in vision_model:
            vision_model = defaults["vision_model"]

    base_url, api_key, configured, status_hint = _resolve_provider_creds(prefs, prov)
    img_cfg = resolve_image_config(prefs)
    return {
        "provider": prov,
        "base_url": base_url,
        "api_key": api_key,
        "image_model": img_cfg["image_model"],
        "enhancer_model": enhancer_model,
        "vision_model": vision_model,
        "configured": configured,
        "status_hint": status_hint,
    }


def resolve_image_config(prefs) -> dict:
    """Resolve the dedicated Image Generator Provider (Render with RenderPal)."""
    if not prefs:
        d = api_client.PROVIDER_DEFAULTS["GEMINI"]
        return {
            "provider": "GEMINI",
            "base_url": d["base_url"],
            "api_key": "",
            "image_model": d["image_model"],
            "configured": False,
            "status_hint": "Preferences unavailable",
        }

    img_prov = get_effective_image_provider(prefs)
    if img_prov not in IMAGE_CAPABLE_PROVIDERS:
        return {
            "provider": img_prov,
            "base_url": "",
            "api_key": "",
            "image_model": "",
            "configured": False,
            "status_hint": "Pick Image Provider in Settings",
        }

    defaults = api_client.PROVIDER_DEFAULTS.get(img_prov, api_client.PROVIDER_DEFAULTS["GEMINI"])
    image_model = (getattr(prefs, "image_model", "") or "").strip() or defaults["image_model"]
    if img_prov == "OPENROUTER" and "/" not in image_model:
        image_model = defaults["image_model"]

    base_url, api_key, configured, status_hint = _resolve_provider_creds(prefs, img_prov)
    return {
        "provider": img_prov,
        "base_url": base_url,
        "api_key": api_key,
        "image_model": image_model,
        "configured": configured,
        "status_hint": status_hint,
    }


class RenderPalModelItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Model ID", default="")


class RenderPalPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    provider: EnumProperty(
        name="AI Provider",
        description="Main AI backend used for Enhance Prompt, 3D Scene Blockout, and Vision Match Scene",
        items=PROVIDER_ITEMS,
        default="GEMINI",
        update=_on_provider_change,
    )
    image_provider: EnumProperty(
        name="Image Provider",
        description="Dedicated AI backend used for image generation (separate from AI Provider when needed)",
        items=IMAGE_PROVIDER_ITEMS,
        default="SAME",
        update=_on_image_provider_change,
    )
    api_key: StringProperty(
        name="API Key",
        description="API key for the active AI Provider",
        subtype="PASSWORD",
        default="",
        update=_on_api_key_change,
    )
    api_key_gemini: StringProperty(name="Gemini API Key", subtype="PASSWORD", default="")
    api_key_openrouter: StringProperty(name="OpenRouter API Key", subtype="PASSWORD", default="")
    api_key_openai: StringProperty(name="OpenAI API Key", subtype="PASSWORD", default="")
    api_key_anthropic: StringProperty(name="Anthropic API Key", subtype="PASSWORD", default="")

    image_model: StringProperty(
        name="Image Model",
        description="Model ID used to transform your 3D guide image into a finished scene",
        default="gemini-3.1-flash-lite-image",
        update=_on_image_model_change,
    )
    model_gemini: StringProperty(default="gemini-3.1-flash-lite-image")
    model_openrouter: StringProperty(default="google/gemini-3.1-flash-lite-image")
    model_openai: StringProperty(default="gpt-image-1")
    model_antigravity: StringProperty(default="antigravity-image-generator")
    model_codex: StringProperty(default="codex-image-generator")

    enhancer_model: StringProperty(
        name="Enhancer Model",
        description="Model ID used for Enhance Prompt and 3D Scene Blockout",
        default="gemini-2.5-flash",
        update=_on_enhancer_model_change,
    )
    enhancer_gemini: StringProperty(default="gemini-2.5-flash")
    enhancer_openrouter: StringProperty(default="google/gemini-2.5-flash-lite")
    enhancer_openai: StringProperty(default="gpt-4.1-mini")
    enhancer_anthropic: StringProperty(default="claude-haiku-5-5")
    enhancer_antigravity: StringProperty(default="gemini-3.8-flash-medium")
    enhancer_codex: StringProperty(default="")
    enhancer_claude: StringProperty(default="claude-sonnet-5-5")

    vision_model: StringProperty(
        name="Vision Model",
        description="Multimodal Vision model used for 1-Click Match Scene to Render (Pro)",
        default="gemini-2.5-flash",
        update=_on_vision_model_change,
    )
    vision_gemini: StringProperty(default="gemini-2.5-flash")
    vision_openrouter: StringProperty(default="google/gemini-2.5-flash-lite")
    vision_openai: StringProperty(default="gpt-4.1-mini")
    vision_anthropic: StringProperty(default="claude-sonnet-5-5")
    vision_antigravity: StringProperty(default="gemini-3.8-flash-medium")
    vision_codex: StringProperty(default="")
    vision_claude: StringProperty(default="claude-sonnet-5-5")

    available_image_models: CollectionProperty(type=RenderPalModelItem)
    available_enhancer_models: CollectionProperty(type=RenderPalModelItem)
    available_vision_models: CollectionProperty(type=RenderPalModelItem)

    cli_path_antigravity: StringProperty(
        name="Antigravity CLI Path",
        description="Optional custom path to agy executable (leave blank to auto-detect)",
        subtype="FILE_PATH",
        default="",
    )
    cli_path_codex: StringProperty(
        name="Codex CLI Path",
        description="Optional custom path to codex executable (leave blank to auto-detect)",
        subtype="FILE_PATH",
        default="",
    )
    cli_path_claude: StringProperty(
        name="Claude CLI Path",
        description="Optional custom path to claude executable (leave blank to auto-detect)",
        subtype="FILE_PATH",
        default="",
    )

    output_dir: StringProperty(
        name="Render Output Folder",
        description="Folder where generated AI renders are saved (leave blank for Blender extension user folder)",
        subtype="DIR_PATH",
        default="",
    )
    save_guide_copy: BoolProperty(
        name="Save Guide Image Copy",
        description="Also save the captured 3D guide PNG alongside each generated render",
        default=False,
    )
    max_capture_dim: IntProperty(
        name="Max Guide Resolution",
        description="Maximum width or height (pixels) of the captured 3D guide image sent to AI",
        default=1280,
        min=512,
        max=2048,
    )
    auto_image_viewer: EnumProperty(
        name="Image Viewer",
        description="Automatically import generated renders into Blender's Image Editor",
        items=(
            ("AUTO_OPEN", "Auto Import & Open Viewer", "Import render into Blender and show in Image Editor (reuses open Image Editor or opens a new window)"),
            ("REUSE_OPEN", "Update Open Viewer Only", "Import render into Blender and update any already-open Image Editor without opening a new window"),
            ("IMPORT_ONLY", "Import to Data Only", "Import render into bpy.data.images without opening an Image Editor"),
            ("OFF", "Off", "Keep in sidebar Preview only"),
        ),
        default="AUTO_OPEN",
    )

    def draw(self, context):
        layout = self.layout
        prov = (self.provider or "GEMINI").upper()
        img_prov = get_effective_image_provider(self)

        # 1. Main AI Provider (Enhance, 3D Blockout & Vision)
        box = layout.box()
        box.label(text="AI Provider (Enhance, 3D Blockout & Vision)", icon="SETTINGS")
        box.prop(self, "provider")

        if prov == "ANTIGRAVITY_CLI":
            box.prop(self, "cli_path_antigravity")
        elif prov == "CODEX_CLI":
            box.prop(self, "cli_path_codex")
        elif prov == "CLAUDE_CLI":
            box.prop(self, "cli_path_claude")
        else:
            box.prop(self, "api_key")

        enh_row = box.row(align=True)
        if len(self.available_enhancer_models) > 0:
            enh_row.prop_search(self, "enhancer_model", self, "available_enhancer_models", text="Enhancer Model")
        else:
            enh_row.prop(self, "enhancer_model")
        enh_row.operator("renderpal.fetch_models", text="", icon="FILE_REFRESH")

        vis_row = box.row(align=True)
        if len(self.available_vision_models) > 0:
            vis_row.prop_search(self, "vision_model", self, "available_vision_models", text="Vision Model")
        else:
            vis_row.prop(self, "vision_model")
        vis_row.operator("renderpal.fetch_models", text="", icon="FILE_REFRESH")

        act_row = box.row(align=True)
        act_row.operator("renderpal.test_connection", text="Test Connection", icon="CHECKMARK")
        act_row.operator("renderpal.import_blendpal_prefs", text="Import Keys from BlendPal", icon="IMPORT")

        wm = getattr(context, "window_manager", None)
        rp = getattr(wm, "renderpal", None) if wm else None
        if rp and rp.connection_message:
            icon = "CHECKMARK" if rp.connection_state == "CONNECTED" else "ERROR"
            box.label(text=rp.connection_message, icon=icon)

        # 2. Dedicated Image Generator Provider
        ibox = layout.box()
        ibox.label(text="Image Generator (AI Rendering)", icon="IMAGE_DATA")
        ibox.prop(self, "image_provider")

        if img_prov not in IMAGE_CAPABLE_PROVIDERS:
            ibox.label(text="Selected AI Provider cannot generate images — choose OpenRouter, Gemini, or OpenAI above.", icon="ERROR")
        else:
            if (self.image_provider or "SAME").upper() != "SAME" and img_prov != prov:
                if img_prov == "ANTIGRAVITY_CLI":
                    ibox.prop(self, "cli_path_antigravity")
                elif img_prov == "CODEX_CLI":
                    ibox.prop(self, "cli_path_codex")
                else:
                    kattr = _KEY_ATTR_MAP.get(img_prov, "")
                    if kattr:
                        ibox.prop(self, kattr, text=f"{img_prov.title()} API Key")

            img_row = ibox.row(align=True)
            if len(self.available_image_models) > 0:
                img_row.prop_search(self, "image_model", self, "available_image_models", text="Image Model")
            else:
                img_row.prop(self, "image_model")
            img_row.operator("renderpal.fetch_image_models", text="", icon="FILE_REFRESH")

            recs = _RECOMMENDED_MODELS.get(img_prov)
            if recs:
                row = ibox.row(align=True)
                row.label(text="Quick Pick:")
                for mid, label in recs:
                    op = row.operator("renderpal.set_model", text=label, depress=(self.image_model.strip() == mid))
                    op.model_id = mid

        # 3. Capture & Output
        out_box = layout.box()
        out_box.label(text="Capture & Output", icon="OUTPUT")
        out_box.prop(self, "output_dir")
        out_box.prop(self, "auto_image_viewer")
        row2 = out_box.row(align=True)
        row2.prop(self, "max_capture_dim")
        row2.prop(self, "save_guide_copy")

        # 4. Updates
        upd_box = layout.box()
        upd_hdr = upd_box.row(align=True)
        upd_hdr.label(text=f"Updates (v{updater.get_current_version_str()})", icon="WORLD")
        upd_hdr.operator("renderpal.check_updates", text="Check for Updates", icon="FILE_REFRESH")

        ust = updater.get_state()
        if ust.get("checking"):
            upd_box.label(text="Checking GitHub Releases...", icon="SORTTIME")
        elif ust.get("error"):
            upd_box.label(text=f"Check failed: {ust['error']}", icon="ERROR")
        elif ust.get("update_available"):
            urow = upd_box.row(align=True)
            urow.label(text=f"Update available: v{ust['latest_version']}", icon="INFO")
            op = urow.operator("wm.url_open", text="Download Update", icon="URL")
            op.url = ust.get("latest_url") or updater.RELEASES_URL
        elif ust.get("checked"):
            msg = ust.get("note") or f"You are up to date (v{updater.get_current_version_str()})."
            upd_box.label(text=msg, icon="CHECKMARK")
