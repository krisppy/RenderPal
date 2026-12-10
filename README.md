# RenderPal — Model-Guided AI Scene Renderer for Blender

![RenderPal Banner](assets/renderpal-banner.jpg)

**RenderPal** is a model-guided AI scene renderer for **Blender 4.2 LTS – 5.3+**. Turn any Camera or 3D Viewport composition into a photoreal or stylized AI concept render in one click—using your own API keys or `$0` CLI subscriptions, with zero external Python dependencies.

> **Support Development ($0+ Free / $5+ Pro on Gumroad):** RenderPal Free is open-source (`GPL-3.0-or-later`). If it saves you time in your workflow, please consider supporting it on [Gumroad ($0+ PWYW)](https://pkrisppy.gumroad.com/l/grjdpb) or upgrading to **[RenderPal Pro ($5+ PWYW)](https://pkrisppy.gumroad.com/l/hewdy)** — every purchase directly funds ongoing maintenance and new free 3D tools.

![RenderPal Showcase](assets/renderpal_screenshot.jpg)

---

## Key Features (v1.1.0)

- **Model-Guided Camera & 3D Viewport Capture:** Captures your exact Blender composition across 5 clean guide passes (`Current`, `Clay`, `Solid`, `Material`, and Cycles-safe `Rendered`) and automatically hides overlays, gizmos, and camera background images during capture.
- **3 Fidelity Modes, Aspect Ratios & Exact Hex Color:** `Strict`, `Balanced`, and `Creative` geometry lock, `Auto`, `16:9`, `21:9`, `1:1`, `4:3`, `3:2`, `4:5`, and `9:16` framing, plus an sRGB `Hex Color` swatch constraint.
- **12 Built-in Style Presets + Unlimited Custom Presets:** *Production Ready (V-Ray)*, *Cinematic Film Still*, *Product Studio*, *Golden Hour Outdoor*, *Overcast Editorial*, *Cyberpunk / Night Neon*, *Architectural Daylight*, *Concept Art / Matte Painting*, *Clay / Maquette Studio*, *Isometric Cozy 3D (Pastel)*, *2D Anime / Gouache*, and *None (Raw Prompt Only)*, plus Save/Delete custom JSON presets.
- **Environment & 9 Film Look Presets:** 1-click `Time of Day`, `Weather`, `Atmosphere`, and 9 `Film Look` grades (*Kodak Vision3 500T*, *Kodak Portra 400*, *CineStill 800T*, *Fujifilm Velvia 50*, *Teal & Orange Blockbuster*, *Bleach Bypass*, *Vintage 70s Warm*, *Noir B&W*, *Clean Digital*).
- **AI Prompt Enhancer & Auto-Sizing Multi-Line Editor:** 1-click prompt enrichment (`Enhance`), Copy & Delete buttons, and native Blender 5.2+/5.3 auto-sizing multi-line `textbox()` (with automatic 4.2–5.1 fallback).
- **7 Decoupled AI & Image Providers:** Independently choose your Text/Vision provider (Gemini, OpenRouter, OpenAI, Anthropic, Antigravity CLI, Codex CLI, Claude CLI) and Image Generator (OpenRouter, Gemini, OpenAI, Antigravity CLI, Codex CLI)—plus searchable live model dropdowns and 1-click **Import Keys from BlendPal**.
- **Auto Image Viewer, Sidebar Gallery & Cam BG:** Live `<`/`>` render gallery, `View Full Size`, toggleable Camera Background overlay, `1h / 24h / All` history cleanup, and built-in GitHub Releases updater.

| Free N-Panel | Preferences & Providers |
| :---: | :---: |
| ![RenderPal N-Panel](assets/renderpal_n_panel.png) | ![RenderPal Preferences](assets/renderpal_preference.png) |

---

## RenderPal Free vs. RenderPal Pro

![RenderPal Pro Showcase](assets/renderpal_pro_screenshot.jpg)

| Feature | RenderPal Free | RenderPal Pro |
| :--- | :---: | :---: |
| **Model-Guided Camera & 3D Viewport Rendering (5 Passes)** | ✅ Included | ✅ Included |
| **3 Fidelity Modes, Aspect Ratios (`21:9`/`4:5`), `Hex Color` & Prompt `Enhance`** | ✅ Included | ✅ Included |
| **12 Built-in Style Presets + Custom Presets + 9 Film Looks** | ✅ Included | ✅ Included |
| **7 Decoupled AI / Image Providers + `$0` CLI Subscriptions** | ✅ Included | ✅ Included |
| **Auto Image Viewer, Sidebar Gallery & Toggleable `Cam BG`** | ✅ Included | ✅ Included |
| **Output Resolution** | `1K` Max | ✅ **`1K`, `2K`, `4K` & `8K`** *(8K via Nano Banana 3)* |
| **Multi-Reference Images (up to 4) + Hero Target & `Facing`** *(Hero Product, Character, Style, Material)* | — | ✅ **Included** |
| **Retoucher 1-Click `Split Hero & BG`** *(Die-cut Hero RGBA PNG + Clean Background Plate)* | — | ✅ **Included** |
| **Gallery `Upscale` (`2K`/`4K`/`8K`)** *(Iterate fast, then refine/upscale without re-capturing)* | — | ✅ **Included** |
| **AI 3D Scene Blockout (8 Layouts · 15 Primitives)** *(incl. Cutaway Room Isometric & Custom)* | — | ✅ **All 8 Layouts** |
| **1-Click `Match Scene` & `Revert`** *(Vision AI → Lights, Sky, DoF, AgX, Shadow Catcher)* | — | ✅ **Included** |
| **Protect Hero Material** *(locks hero albedo/decals while adding scene lighting & wear)* | — | ✅ **Included** |
| **Price** | **Free** (`$0+` PWYW on [Gumroad](https://pkrisppy.gumroad.com/l/grjdpb) / GitHub) | **`$5+` PWYW** on [Gumroad](https://pkrisppy.gumroad.com/l/hewdy) |

👉 **[Get RenderPal Pro ($5+ PWYW)](https://pkrisppy.gumroad.com/l/hewdy)** · **[Get RenderPal Free ($0+ PWYW) on Gumroad](https://pkrisppy.gumroad.com/l/grjdpb)**

![RenderPal Pro N-Panel](assets/renderpal_pro_n_panel.png)

---

## Installation

1. Download **`renderpal-v1.1.0.zip`** from the [GitHub Releases](https://github.com/krisppy/RenderPal/releases) page (or via [Gumroad](https://pkrisppy.gumroad.com/l/grjdpb)).
2. In **Blender 4.2 LTS – 5.3+**, open **Edit → Preferences → Get Extensions** (or **Add-ons → Install from Disk...**) and select the `.zip` file.
3. Enable **RenderPal** and configure your AI / Image provider (or click **Import Keys from BlendPal**).

---

## Quick Start

1. Open the **3D Viewport Sidebar (`N`) → RenderPal** tab.
2. Frame your scene with a **Camera** or **3D Viewport**, pick a **Guide Pass** (`Clay`, `Solid`, `Material`, `Current`, or `Rendered`), and choose a **Style Preset** + **Environment / Film Look**.
3. Describe your render (or click **Enhance**), then click **Generate**—your result opens in Blender's Image Editor and the live sidebar gallery.

---

## License

GNU General Public License v3.0 or later (`GPL-3.0-or-later`) — see [LICENSE](LICENSE).
