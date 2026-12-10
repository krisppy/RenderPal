"""WindowManager properties, thread-safe runtime state, and activity log for RenderPal."""

from __future__ import annotations

import threading
import time

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)

from . import blockout, edition, presets


class RenderPalLogItem(bpy.types.PropertyGroup):
    timestamp: StringProperty(default="")
    level: StringProperty(default="INFO")
    message: StringProperty(default="")


REF_ROLE_ITEMS = (
    ("HERO_PRODUCT", "Hero Product", "Place this exact product onto the 3D blockout hero placeholder"),
    ("HERO_CHARACTER", "Hero Character", "Place this exact character onto the 3D blockout hero placeholder"),
    ("STYLE_LIGHTING", "Style / Lighting", "Match the color palette, mood, and lighting of this reference"),
    ("PROP_MATERIAL", "Prop / Material", "Use this reference for secondary props, surface textures, or materials"),
)


REF_FACING_ITEMS = (
    ("AUTO", "Auto", "Let the AI infer subject orientation from the 3D blockout and prompt"),
    ("TOWARD_CAMERA", "Toward Camera (Front)", "Orient the hero subject facing toward the camera (front / front 3/4 view)"),
    ("AWAY_CAMERA", "Away from Camera (Rear)", "Orient the hero subject facing away from the camera (rear / rear 3/4 view)"),
    ("LEFT", "Facing Left", "Orient the hero subject facing toward the left side of the frame"),
    ("RIGHT", "Facing Right", "Orient the hero subject facing toward the right side of the frame"),
)


class RenderPalReferenceItem(bpy.types.PropertyGroup):
    filepath: StringProperty(
        name="Image",
        description="Local path to the reference image (PNG, JPG, or WebP)",
        subtype="FILE_PATH",
        default="",
    )
    role: EnumProperty(
        name="Role",
        description="How the AI should use this reference image",
        items=REF_ROLE_ITEMS,
        default="HERO_PRODUCT",
    )
    facing: EnumProperty(
        name="Facing",
        description="Direction the hero subject should face relative to the camera",
        items=REF_FACING_ITEMS,
        default="AUTO",
    )
    hero_object: PointerProperty(
        name="Target Object",
        description="Optional 3D blockout placeholder object in your scene where this hero should be placed",
        type=bpy.types.Object,
    )


class RenderPalState(bpy.types.PropertyGroup):
    preset: EnumProperty(
        name="Presets",
        description="Visual style preset applied on top of your scene description",
        items=presets.get_preset_enum_items,
    )
    prompt: StringProperty(
        name="Prompt",
        description="Describe the environment, lighting, weather, materials, and mood around your 3D model",
        default="",
    )
    capture_source: EnumProperty(
        name="Source",
        description="Capture from active scene Camera or current 3D Viewport perspective",
        items=(
            ("CAMERA", "Camera", "Frame using the active scene camera (falls back to viewport if no camera)"),
            ("VIEWPORT", "Viewport", "Frame using the current 3D Viewport perspective"),
        ),
        default="CAMERA",
    )
    guide_pass: EnumProperty(
        name="Guide Pass",
        description="Shading pass captured from your 3D model as the AI guide",
        items=(
            ("CURRENT", "Current", "Use the current 3D Viewport shading mode"),
            ("CLAY", "Clay", "Neutral grey studio clay pass for re-texturing geometry"),
            ("SOLID", "Solid", "Blender Solid shading pass"),
            ("MATERIAL", "Material", "Material Preview pass"),
            ("RENDERED", "Rendered", "Live Rendered viewport pass"),
        ),
        default="CURRENT",
    )
    aspect_ratio: EnumProperty(
        name="Aspect",
        description="Target output aspect ratio",
        items=(
            ("AUTO", "Auto", "Match the captured Camera/Viewport aspect ratio"),
            ("16:9", "16:9", "Widescreen 16:9"),
            ("21:9", "21:9", "Ultrawide Cinema 21:9"),
            ("1:1", "1:1", "Square 1:1"),
            ("4:3", "4:3", "Classic 4:3"),
            ("3:2", "3:2", "Photography 3:2"),
            ("4:5", "4:5", "Portrait Social 4:5"),
            ("9:16", "9:16", "Vertical 9:16"),
        ),
        default="AUTO",
    )
    image_size: EnumProperty(
        name="Resolution",
        description="Target AI output resolution (2K, 4K, and 8K require RenderPal Pro; 8K requires Nano Banana 3)",
        items=(
            ("1K", "1K", "Standard 1K resolution"),
            ("2K", "2K" if edition.is_pro() else "2K (Pro)", "High-definition 2K resolution"),
            ("4K", "4K" if edition.is_pro() else "4K (Pro)", "Ultra-HD 4K resolution"),
            ("8K", "8K" if edition.is_pro() else "8K (Pro)", "Ultra-8K resolution (Nano Banana 3 only)"),
        ),
        default="1K",
    )
    fidelity: EnumProperty(
        name="Fidelity",
        description="How strictly the AI preserves your 3D model's colors and details",
        items=(
            ("STRICT", "Strict", "Lock geometry, colors, decals, and camera framing tightly"),
            ("BALANCED", "Balanced", "Lock geometry and framing while upgrading materials and lighting"),
            ("CREATIVE", "Creative", "Use 3D model as a compositional guide with freer reinterpretation"),
        ),
        default="BALANCED",
    )
    show_guide_options: BoolProperty(
        name="Guide & Format",
        description="Show or hide capture source, guide pass, aspect ratio, and fidelity controls",
        default=False,
    )
    protect_hero_material: BoolProperty(
        name="Protect Hero Material",
        description="Keep the hero object's base colors and decals intact; AI applies lighting, reflections, and surface wear only (Pro)",
        default=False,
    )
    use_accent_hex: BoolProperty(
        name="Exact Hex Color",
        description="Enforce an exact brand or accent hex color swatch in the render",
        default=False,
    )
    accent_color: FloatVectorProperty(
        name="Accent Color",
        description="Exact sRGB accent/brand color swatch translated to a hex code in the prompt",
        subtype="COLOR_GAMMA",
        size=3,
        min=0.0,
        max=1.0,
        default=(1.0, 0.157, 0.0),
    )
    show_references: BoolProperty(
        name="Reference Images",
        description="Attach up to 4 reference images (Hero Product, Character, Style, Material) for multi-image rendering (Pro)",
        default=False,
    )
    references: CollectionProperty(type=RenderPalReferenceItem)
    blockout_idea: StringProperty(
        name="Scene Idea",
        description="Describe a scene or diorama to block out in low-poly 3D geometry",
        default="",
    )
    blockout_style: EnumProperty(
        name="Layout",
        description="3D blockout composition and camera framing style",
        items=blockout.BLOCKOUT_STYLE_ITEMS,
        default="DIORAMA",
    )
    blockout_custom_layout: StringProperty(
        name="Custom Layout",
        description="Describe your own layout, cutaway style, or camera rules when Layout is Custom",
        default="",
    )
    show_blockout: BoolProperty(
        name="3D Scene Blockout",
        description="Generate an editable low-poly 3D blockout from a text idea before rendering",
        default=False,
    )
    env_time_of_day: EnumProperty(
        name="Time",
        description="Time of day and lighting mood for the generated scene",
        items=presets.TIME_OF_DAY_ITEMS,
        default="AUTO",
    )
    env_weather: EnumProperty(
        name="Weather",
        description="Weather conditions for the generated scene",
        items=presets.WEATHER_ITEMS,
        default="AUTO",
    )
    env_atmosphere: EnumProperty(
        name="Atmosphere",
        description="Atmospheric density, mist, or volumetric lighting effect",
        items=presets.ATMOSPHERE_ITEMS,
        default="AUTO",
    )
    env_film_look: EnumProperty(
        name="Film Look",
        description="Film stock and color grading look applied to the generated image",
        items=presets.FILM_LOOK_ITEMS,
        default="AUTO",
    )
    show_env_options: BoolProperty(
        name="Environment",
        description="Show or hide environment presets (time of day, weather, atmosphere)",
        default=True,
    )
    show_preview: BoolProperty(
        name="Preview",
        description="Show or hide the generated render preview",
        default=True,
    )
    show_log: BoolProperty(
        name="Log",
        description="Show or hide recent activity log",
        default=False,
    )
    history_index: IntProperty(
        name="Preview Index",
        default=0,
        min=0,
    )
    is_busy: BoolProperty(default=False)
    busy_label: StringProperty(default="")
    connection_state: EnumProperty(
        items=(
            ("UNKNOWN", "Unknown", ""),
            ("CONNECTED", "Connected", ""),
            ("ERROR", "Error", ""),
        ),
        default="UNKNOWN",
    )
    connection_message: StringProperty(default="")
    last_elapsed: FloatProperty(default=0.0)
    last_scene_summary: StringProperty(default="")
    logs: CollectionProperty(type=RenderPalLogItem)


class _RuntimeState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.cancel_event = threading.Event()
        self.worker_thread: threading.Thread | None = None
        self.start_time: float = 0.0
        self.pending_callbacks: list = []
        self._timer_registered = False

    def reset_cancel(self) -> threading.Event:
        self.cancel_event.clear()
        return self.cancel_event

    def enqueue_main_thread(self, fn) -> None:
        with self.lock:
            self.pending_callbacks.append(fn)
            if not self._timer_registered:
                self._timer_registered = True
                try:
                    bpy.app.timers.register(_drain_callbacks, first_interval=0.02)
                except Exception:
                    self._timer_registered = False


runtime = _RuntimeState()


def _drain_callbacks():
    with runtime.lock:
        callbacks = list(runtime.pending_callbacks)
        runtime.pending_callbacks.clear()
        runtime._timer_registered = False
    for fn in callbacks:
        try:
            fn()
        except Exception:
            pass
    return None


def append_log(wm, level: str, message: str) -> None:
    if wm is None or not hasattr(wm, "renderpal"):
        return
    rp = wm.renderpal
    item = rp.logs.add()
    item.timestamp = time.strftime("%H:%M:%S")
    item.level = (level or "INFO").upper()
    item.message = str(message or "").strip()[:240]
    while len(rp.logs) > 50:
        rp.logs.remove(0)


def tag_redraw_view3d() -> None:
    wm = getattr(bpy.context, "window_manager", None)
    if wm is None:
        return
    for win in wm.windows:
        scr = getattr(win, "screen", None)
        if scr is None:
            continue
        for area in scr.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def register() -> None:
    bpy.utils.register_class(RenderPalLogItem)
    bpy.utils.register_class(RenderPalReferenceItem)
    bpy.utils.register_class(RenderPalState)
    bpy.types.WindowManager.renderpal = bpy.props.PointerProperty(type=RenderPalState)


def unregister() -> None:
    runtime.cancel_event.set()
    with runtime.lock:
        runtime.pending_callbacks.clear()
        runtime._timer_registered = False
    if hasattr(bpy.types.WindowManager, "renderpal"):
        del bpy.types.WindowManager.renderpal
    bpy.utils.unregister_class(RenderPalState)
    bpy.utils.unregister_class(RenderPalReferenceItem)
    bpy.utils.unregister_class(RenderPalLogItem)
