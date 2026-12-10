"""Style presets and model-guided prompt construction for RenderPal."""

from __future__ import annotations

import json
import os
import re
import tempfile

try:
    import bpy
except ImportError:
    bpy = None


BUILTIN_PRESETS = [
    {
        "id": "vray_prod",
        "name": "Production Ready (V-Ray Style)",
        "description": "Photorealistic global illumination, physically accurate PBR materials, crisp contact shadows",
        "style_prompt": (
            "Photorealistic V-Ray style production render, physically accurate global illumination, "
            "natural bounce light, grounded contact shadows, rich micro-surface detail, clean full-frame photography."
        ),
    },
    {
        "id": "cinematic_film",
        "name": "Cinematic Film Still",
        "description": "35mm anamorphic cinema look with dramatic key/fill contrast and atmospheric depth",
        "style_prompt": (
            "35mm cinema still, dramatic motivated key light and cool atmospheric fill, "
            "subtle depth of field, rich filmic contrast, natural lens character, cinematic color grading."
        ),
    },
    {
        "id": "product_studio",
        "name": "Product Studio (Clean)",
        "description": "Softbox studio lighting, clean cyclorama backdrop, crisp specular highlights",
        "style_prompt": (
            "Commercial studio product photography, large diffused softbox key light, clean rim separation, "
            "subtle gradient cyclorama studio backdrop, crisp specular highlights, tactile material finish."
        ),
    },
    {
        "id": "golden_hour",
        "name": "Golden Hour Outdoor",
        "description": "Low warm sunlight, long natural shadows, atmospheric golden haze",
        "style_prompt": (
            "Outdoor golden hour photography, low warm late-afternoon sunlight, long soft shadows, "
            "warm rim highlights, natural atmospheric haze, realistic sky reflections."
        ),
    },
    {
        "id": "overcast_editorial",
        "name": "Overcast Editorial",
        "description": "Soft diffused sky light, neutral color accuracy, calm editorial mood",
        "style_prompt": (
            "Editorial photography under soft overcast sky, even diffused wrap-around lighting, "
            "subtle ambient occlusion, realistic weathered surfaces, natural neutral color palette."
        ),
    },
    {
        "id": "cyberpunk_night",
        "name": "Cyberpunk / Night Neon",
        "description": "Wet asphalt reflections, neon rim lights, moody night atmosphere",
        "style_prompt": (
            "Moody night scene with wet reflective ground surfaces, vibrant cyan and magenta neon rim lighting, "
            "volumetric mist, deep shadows, high-contrast nocturnal atmosphere."
        ),
    },
    {
        "id": "archviz_daylight",
        "name": "Architectural Daylight",
        "description": "Crisp daylight architectural visualization, balanced exposure, natural sky",
        "style_prompt": (
            "High-end architectural visualization, crisp natural daylight, balanced interior/exterior exposure, "
            "clean vertical lines, realistic glass reflections, warm natural materials."
        ),
    },
    {
        "id": "concept_matte",
        "name": "Concept Art / Matte Painting",
        "description": "Painterly cinematic concept art with grand scale and atmospheric perspective",
        "style_prompt": (
            "High-detail digital concept art and matte painting, atmospheric perspective, dramatic lighting, "
            "rich environmental storytelling, painterly brushwork fused with realistic scale."
        ),
    },
    {
        "id": "clay_maquette",
        "name": "Clay / Maquette Studio",
        "description": "Matte sculptural clay presentation with soft museum lighting",
        "style_prompt": (
            "Physical sculptural clay maquette photographed in a quiet gallery studio, matte warm grey clay finish, "
            "soft overhead diffused lighting, crisp form readability and subtle plinth shadow."
        ),
    },
    {
        "id": "isometric_cozy",
        "name": "Isometric Cozy 3D (Pastel)",
        "description": "Stylized cozy isometric 3D illustration with soft pastel colors, rounded toy-like forms, warm lamp glow, and clean gradient backdrop",
        "style_prompt": (
            "Stylized cozy isometric 3D diorama illustration in Blender/C4D pastel aesthetic, chunky softly rounded bevelled forms, "
            "tactile matte clay, warm light wood and soft fabric materials, gentle global illumination, warm practical desk lamp and fairy-light glow, "
            "clean pastel gradient studio background."
        ),
    },
    {
        "id": "anime_gouache",
        "name": "2D Anime / Gouache",
        "description": "Hand-drawn Japanese anime film still with gouache backgrounds and clean cel linework",
        "style_prompt": (
            "2D hand-drawn Japanese anime film still, hand-painted gouache and watercolor background art, "
            "soft cel-shaded characters with clean thin ink linework, simplified painterly foliage clusters, "
            "puffy sunlit cumulus clouds, flat 2D animation aesthetic, not 3D, no photorealism."
        ),
    },
    {
        "id": "none",
        "name": "None (Raw Prompt Only)",
        "description": "Use only your scene description without extra style directives",
        "style_prompt": "",
    },
]

_BUILTIN_IDS = {p["id"] for p in BUILTIN_PRESETS}
_ENUM_CACHE = []


def _custom_presets_path() -> str:
    if bpy is not None:
        try:
            base = bpy.utils.extension_path_user(__package__, path="", create=True)
            target = os.path.join(base, "presets.json")
            # Recover from v1.0.0/v1.0.1 where path="presets.json", create=True created a directory.
            if os.path.isdir(target):
                try:
                    os.rmdir(target)
                except OSError:
                    pass
            return target
        except Exception:
            pass
    base = os.path.join(tempfile.gettempdir(), "renderpal_user")
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, "presets.json")


def load_custom_presets() -> list[dict]:
    path = _custom_presets_path()
    if not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            return []
        out = []
        for item in data:
            if not isinstance(item, dict):
                continue
            pid = str(item.get("id") or "").strip()
            name = str(item.get("name") or "").strip()
            sp = str(item.get("style_prompt") or "").strip()
            if pid and name and pid not in _BUILTIN_IDS:
                out.append(
                    {
                        "id": pid,
                        "name": name,
                        "description": str(item.get("description") or "Custom user preset"),
                        "style_prompt": sp,
                        "custom": True,
                    }
                )
        return out
    except Exception:
        return []


def _write_custom_presets(items: list[dict]) -> None:
    path = _custom_presets_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    serializable = [
        {
            "id": p["id"],
            "name": p["name"],
            "description": p.get("description", "Custom user preset"),
            "style_prompt": p.get("style_prompt", ""),
        }
        for p in items
    ]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(serializable, f, indent=2, ensure_ascii=False)


def save_custom_preset(name: str, style_prompt: str) -> dict:
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Preset name cannot be empty.")
    slug = re.sub(r"[^a-z0-9_]+", "_", clean_name.lower()).strip("_") or "preset"
    pid = f"custom_{slug}"

    existing = load_custom_presets()
    existing_ids = {p["id"] for p in existing}
    if pid in existing_ids:
        idx = 2
        while f"{pid}_{idx}" in existing_ids:
            idx += 1
        pid = f"{pid}_{idx}"

    entry = {
        "id": pid,
        "name": clean_name,
        "description": "Custom user preset",
        "style_prompt": (style_prompt or "").strip(),
        "custom": True,
    }
    existing.append(entry)
    _write_custom_presets(existing)
    return entry


def delete_custom_preset(preset_id: str) -> bool:
    if not is_custom_preset(preset_id):
        return False
    existing = load_custom_presets()
    kept = [p for p in existing if p["id"] != preset_id]
    if len(kept) == len(existing):
        return False
    _write_custom_presets(kept)
    return True


def is_custom_preset(preset_id: str) -> bool:
    return bool(preset_id) and preset_id not in _BUILTIN_IDS


def get_all_presets() -> list[dict]:
    return list(BUILTIN_PRESETS) + load_custom_presets()


def get_preset_by_id(preset_id: str) -> dict | None:
    for p in get_all_presets():
        if p["id"] == preset_id:
            return p
    return BUILTIN_PRESETS[0]


def get_preset_enum_items(_self, _context):
    global _ENUM_CACHE
    items = []
    for p in get_all_presets():
        label = f"{p['name']} *" if p.get("custom") else p["name"]
        items.append((p["id"], label, p.get("description", "")))
    _ENUM_CACHE = items
    return _ENUM_CACHE


TIME_OF_DAY_ITEMS = (
    ("AUTO", "Auto", "Let the prompt or style preset decide the time of day"),
    ("DAWN", "Dawn", "Pre-sunrise cool blue-violet twilight with soft horizon glow"),
    ("SUNRISE", "Sunrise", "Low warm early-morning sun with long soft shadows"),
    ("MIDDAY", "Midday", "Bright high overhead daylight with crisp shadows"),
    ("GOLDEN_HOUR", "Golden Hour", "Warm late-afternoon sunlight and rich golden rim highlights"),
    ("BLUE_HOUR", "Blue Hour", "Deep twilight blue sky balanced with warm practical lights"),
    ("NIGHT", "Night", "Nocturnal moonlight and artificial/practical light sources"),
    ("STUDIO", "Studio", "Controlled indoor studio lighting with softboxes and rim lights"),
)

WEATHER_ITEMS = (
    ("AUTO", "Auto", "Let the prompt or style preset decide the weather"),
    ("CLEAR", "Clear", "Clear sky with clean direct light"),
    ("PARTLY_CLOUDY", "Partly Cloudy", "Broken clouds casting soft dappled light"),
    ("OVERCAST", "Overcast", "Evenly diffused overcast sky with soft wrap-around shadows"),
    ("RAIN", "Rain", "Active rainfall, wet reflective surfaces, and puddles"),
    ("STORM", "Storm", "Dramatic dark storm clouds, wet ground, and moody wind"),
    ("SNOW", "Snow", "Falling snow, frosted surfaces, and crisp winter light"),
    ("SANDSTORM", "Dust / Sandstorm", "Windblown desert dust and hazy amber sky"),
)

ATMOSPHERE_ITEMS = (
    ("AUTO", "Auto", "Let the prompt or style preset decide the atmosphere"),
    ("CRISP", "Crisp / Clean", "Crystal-clear air with sharp distant visibility"),
    ("MISTY", "Misty", "Soft low-lying morning mist and gentle depth separation"),
    ("FOGGY", "Dense Fog", "Thick atmospheric fog with softened silhouettes in the distance"),
    ("GOD_RAYS", "Volumetric / God Rays", "Visible volumetric light shafts cutting through the air"),
    ("HUMID", "Humid / Tropical", "Thick humid air with lush damp surfaces"),
    ("SMOKY", "Smoky / Dusty", "Atmospheric smoke, dust motes, and cinematic backlight scatter"),
    ("NEON_HAZE", "Neon Haze", "Moody nocturnal haze catching colorful neon reflections"),
)

_TIME_OF_DAY_TEXT = {
    "DAWN": "early dawn pre-sunrise twilight with cool blue ambient light and a warm horizon glow",
    "SUNRISE": "sunrise with low warm golden-orange morning sunlight and long soft shadows",
    "MIDDAY": "bright midday sun high overhead with crisp natural daylight and clear shadows",
    "GOLDEN_HOUR": "golden hour late-afternoon sunlight with warm amber rim lighting",
    "BLUE_HOUR": "blue hour twilight with deep cobalt sky and warm practical lights",
    "NIGHT": "nighttime lighting with cool moonlight and motivated artificial light sources",
    "STUDIO": "controlled indoor studio lighting with diffused softbox key light and clean rim separation",
}

_WEATHER_TEXT = {
    "CLEAR": "clear sky",
    "PARTLY_CLOUDY": "partly cloudy sky with soft dappled sunlight",
    "OVERCAST": "overcast sky with soft diffused wrap-around lighting",
    "RAIN": "steady rain with wet reflective surfaces, rain streaks, and puddles",
    "STORM": "dramatic stormy sky with dark clouds and wet windswept surfaces",
    "SNOW": "light snowfall with cold winter air and snow/frost accumulation",
    "SANDSTORM": "windblown desert dust and hazy amber sky",
}

_ATMOSPHERE_TEXT = {
    "CRISP": "crisp, crystal-clear air",
    "MISTY": "soft morning mist for natural depth separation",
    "FOGGY": "dense atmospheric fog softening distant background elements",
    "GOD_RAYS": "dramatic volumetric light shafts (god rays) cutting through the scene",
    "HUMID": "thick humid air with damp realistic surface sheen",
    "SMOKY": "cinematic atmospheric smoke and suspended dust motes catching the light",
    "NEON_HAZE": "moody nocturnal haze reflecting vibrant neon glow",
}

FILM_LOOK_ITEMS = (
    ("AUTO", "Auto", "Let the prompt or style preset decide the film look and color grade"),
    ("KODAK_500T", "Kodak Vision3 500T", "Rich cinema dynamic range, warm highlights, cool tungsten shadows, subtle halation"),
    ("PORTRA_400", "Kodak Portra 400", "Soft pastel highlight roll-off, warm natural earth tones, clean editorial film look"),
    ("CINESTILL_800T", "CineStill 800T", "Glowing red-amber halation around bright lights, cool cyan shadows, moody night stock"),
    ("VELVIA_50", "Fujifilm Velvia 50", "Deep punchy contrast, lush vivid greens and blues, crisp slide-film saturation"),
    ("TEAL_ORANGE", "Teal & Orange Blockbuster", "Modern cinema color separation with warm key highlights and deep teal shadows"),
    ("BLEACH_BYPASS", "Bleach Bypass", "Gritty high-contrast silver-retention look, desaturated colors, deep crushed blacks"),
    ("VINTAGE_70S", "Vintage 70s Warm", "Faded lifted blacks, warm amber cast, soft vintage lens bloom and organic grain"),
    ("NOIR_BW", "Noir B&W (Tri-X 400)", "High-contrast black-and-white film photography with rich midtones and silver grain"),
    ("CLEAN_DIGITAL", "Clean Digital / Neutral", "Sharp modern full-frame digital sensor look, neutral color science, zero grain"),
)

_FILM_LOOK_TEXT = {
    "KODAK_500T": "shot on Kodak Vision3 500T 35mm cinema film, rich dynamic range, warm highlight roll-off, cool shadow tones, subtle halation and fine organic film grain",
    "PORTRA_400": "shot on Kodak Portra 400 medium-format film, soft pastel highlight roll-off, warm natural earth tones, gentle editorial contrast",
    "CINESTILL_800T": "shot on CineStill 800T tungsten film, glowing red-amber halation around bright lights, cool cyan shadows, moody cinematic grain",
    "VELVIA_50": "shot on Fujifilm Velvia 50 slide film, deep punchy contrast, lush vivid greens and deep blues, crisp rich saturation",
    "TEAL_ORANGE": "modern theatrical blockbuster color grade, warm golden key highlights balanced against deep teal shadows",
    "BLEACH_BYPASS": "gritty bleach-bypass silver-retention film look, high contrast, desaturated muted colors, deep crushed blacks",
    "VINTAGE_70S": "vintage 1970s 35mm film aesthetic, gently lifted faded blacks, warm amber color cast, soft vintage lens bloom and organic grain",
    "NOIR_BW": "high-contrast monochrome film noir photography on Kodak Tri-X 400, deep blacks, luminous silver midtones, crisp classic film grain",
    "CLEAN_DIGITAL": "sharp modern full-frame digital cinema sensor, neutral accurate color science, ultra-clean image with zero film grain",
}


def get_film_look_text(film_look: str = "AUTO") -> str:
    return _FILM_LOOK_TEXT.get((film_look or "AUTO").upper(), "")


def build_environment_summary(
    time_of_day: str = "AUTO",
    weather: str = "AUTO",
    atmosphere: str = "AUTO",
) -> str:
    """Build a natural-language clause from the selected environment preset dropdowns."""
    clauses = []
    t_txt = _TIME_OF_DAY_TEXT.get((time_of_day or "AUTO").upper(), "")
    w_txt = _WEATHER_TEXT.get((weather or "AUTO").upper(), "")
    a_txt = _ATMOSPHERE_TEXT.get((atmosphere or "AUTO").upper(), "")
    if t_txt:
        clauses.append(t_txt)
    if w_txt:
        clauses.append(w_txt)
    if a_txt:
        clauses.append(a_txt)
    return ", ".join(clauses)


def format_environment_badge(
    time_of_day: str = "AUTO",
    weather: str = "AUTO",
    atmosphere: str = "AUTO",
    film_look: str = "AUTO",
) -> str:
    """Short summary for the collapsible Environment & Look header."""
    labels = []
    for val, items in (
        (time_of_day, TIME_OF_DAY_ITEMS),
        (weather, WEATHER_ITEMS),
        (atmosphere, ATMOSPHERE_ITEMS),
        (film_look, FILM_LOOK_ITEMS),
    ):
        v = (val or "AUTO").upper()
        if v != "AUTO":
            for k, name, _ in items:
                if k == v:
                    labels.append(name)
                    break
    return " · ".join(labels) if labels else "Auto"


def rgb_to_hex(rgb) -> str:
    """Convert a 3-float (0..1) RGB sequence into an uppercase #RRGGBB hex string."""
    try:
        r = max(0, min(255, int(round(float(rgb[0]) * 255.0))))
        g = max(0, min(255, int(round(float(rgb[1]) * 255.0))))
        b = max(0, min(255, int(round(float(rgb[2]) * 255.0))))
        return f"#{r:02X}{g:02X}{b:02X}"
    except Exception:
        return ""


def build_guided_prompt(
    user_prompt: str,
    preset_id: str,
    guide_pass: str = "CURRENT",
    fidelity: str = "BALANCED",
    time_of_day: str = "AUTO",
    weather: str = "AUTO",
    atmosphere: str = "AUTO",
    film_look: str = "AUTO",
    protect_hero_material: bool = False,
    accent_hex: str = "",
    reference_specs: list[dict] | None = None,
) -> str:
    """Build the final model-guided editing prompt combining subject lock, scene description, and style."""
    scene_desc = (user_prompt or "").strip()
    if not scene_desc:
        scene_desc = "Place the 3D subject into a realistic, cohesive environment with natural lighting and ground contact."

    fid = (fidelity or "BALANCED").upper()
    if fid == "STRICT":
        guide_rule = (
            "Use the attached 3D viewport/camera image as a STRICT structural and visual reference. "
            "Preserve the exact camera angle, silhouette, proportions, mechanical/surface details, colors, decals, and placement of the 3D subject."
        )
    elif fid == "CREATIVE":
        guide_rule = (
            "Use the attached 3D viewport/camera image as a compositional and structural guide. "
            "Keep the primary subject's pose, framing, and overall silhouette while freely reimagining surface detailing, atmosphere, and surroundings."
        )
    else:
        guide_rule = (
            "Use the attached 3D viewport/camera image as the exact geometry, camera framing, and composition guide. "
            "Preserve the subject's silhouette, proportions, and angle while upgrading materials, reflections, lighting, and surrounding environment."
        )

    gpass = (guide_pass or "CURRENT").upper()
    if gpass == "CLAY":
        pass_rule = (
            "Note: the guide image is an untextured grey clay/solid render; synthesize realistic, physically plausible materials, "
            "textures, and surface wear onto the 3D geometry."
        )
    elif gpass == "SOLID":
        pass_rule = (
            "Note: the guide image is a Blender solid viewport pass; replace flat viewport shading with realistic materials, "
            "reflections, and global illumination."
        )
    else:
        pass_rule = ""

    preset = get_preset_by_id(preset_id)
    style_text = (preset.get("style_prompt") or "").strip() if preset else ""
    env_summary = build_environment_summary(time_of_day=time_of_day, weather=weather, atmosphere=atmosphere)
    film_text = get_film_look_text(film_look)

    clean_rule = (
        "Remove any 3D viewport grid lines, wireframe artifacts, axis lines, or empty grey background, "
        "replacing them seamlessly with the described environment and natural ground contact shadows. No text or watermarks."
    )

    parts = [guide_rule]
    if pass_rule:
        parts.append(pass_rule)
    if reference_specs:
        ref_lines = [
            "MULTI-IMAGE REFERENCE BINDING: Image 1 is the 3D spatial blockout and camera framing guide."
        ]
        for spec in reference_specs:
            idx = int(spec.get("index", 2))
            role = str(spec.get("role") or "HERO_PRODUCT").upper()
            obj_name = str(spec.get("obj_name") or "").strip()
            frame_hint = str(spec.get("frame_hint") or "").strip()
            if role in ("HERO_PRODUCT", "HERO_CHARACTER"):
                kind = "HERO CHARACTER" if role == "HERO_CHARACTER" else "HERO PRODUCT"
                loc_clause = ""
                if obj_name and frame_hint:
                    loc_clause = f" onto the 3D placeholder '{obj_name}' located at {frame_hint} in Image 1"
                elif obj_name:
                    loc_clause = f" onto the 3D placeholder '{obj_name}' in Image 1"
                elif frame_hint:
                    loc_clause = f" at {frame_hint} in Image 1"
                else:
                    loc_clause = " onto the primary hero placeholder in Image 1"
                facing = str(spec.get("facing") or "AUTO").upper()
                facing_map = {
                    "TOWARD_CAMERA": ", oriented facing TOWARD the camera (front / front 3/4 view)",
                    "AWAY_CAMERA": ", oriented facing AWAY from the camera (rear / rear 3/4 view)",
                    "LEFT": ", oriented facing toward the LEFT side of the frame",
                    "RIGHT": ", oriented facing toward the RIGHT side of the frame",
                }
                facing_clause = facing_map.get(facing, "")
                ref_lines.append(
                    f"Image {idx} is the {kind} REFERENCE: place the exact subject from Image {idx}{loc_clause}{facing_clause}, "
                    f"matching Image 1's camera angle, perspective, scale, contact shadows, and scene lighting while "
                    f"strictly preserving Image {idx}'s identity, silhouette, colors, and details."
                )
            elif role == "STYLE_LIGHTING":
                ref_lines.append(
                    f"Image {idx} is a STYLE & LIGHTING REFERENCE: match its lighting mood, color palette, and photographic treatment while keeping Image 1's 3D layout."
                )
            else:
                ref_lines.append(
                    f"Image {idx} is a PROP / MATERIAL REFERENCE: incorporate its surface texture, material finish, or prop design naturally into the scene."
                )
        parts.append(" ".join(ref_lines))
    if protect_hero_material:
        parts.append(
            "PROTECT HERO MATERIAL: Strictly preserve the hero 3D subject's exact base colors, paint hues, textures, "
            "and markings from the guide image. Do NOT change or replace its base color; ONLY add realistic scene lighting, "
            "reflections, shadows, and subtle environmental wear (scratches, dust, wetness, grime) over its original surface."
        )
    if accent_hex:
        parts.append(
            f"EXACT COLOR CONSTRAINT: Accurately feature the exact hex color {accent_hex} for the primary brand/accent element."
        )
    parts.append(f"Scene description: {scene_desc}.")
    if env_summary:
        parts.append(f"Environment & lighting: {env_summary}.")
    if film_text:
        parts.append(f"Film look & color grade: {film_text}.")
    if style_text:
        parts.append(f"Visual style: {style_text}")
    parts.append(clean_rule)
    return " ".join(parts)
