# Wai High-Speed Divine Words · User Guide

This guide is for **Windows 10 / 11 (x64)** animators using **Wai High-Speed Divine Words** to preview `.clip` animation projects locally at high speed in read-only mode.

> **Privacy & Source-File Safety**: All parsing, rendering, and caching happen 100% offline on your machine. **Your `.clip` source files are never modified and never uploaded.** Rendered frame caches are stored strictly inside the tool's own `out/` folder.

---

## 1. Download & Launch

Grab either package from the repository [Releases](https://github.com/wsmswjy/wai-high-speed-divine-words/releases) (both bundle the Python runtime and renderer—**no separate Python installation needed**):

1. **Portable ZIP (`...-portable.zip`)**
   - Extract to any folder (non-ASCII / CJK paths supported).
   - Double-click **`run_windows.bat`** to open the standalone preview window.
2. **Installer (`...-setup.exe`)**
   - Double-click to install for the current user (**no administrator privileges required**). Creates Desktop and Start Menu shortcuts plus a standard Windows uninstall entry.
   - To uninstall, open Windows **Settings → Apps → Installed apps**.

> **Windows SmartScreen Notice**: This is a free, open-source personal tool without a commercial code-signing certificate. If Windows Defender SmartScreen displays *"Windows protected your PC"* on first launch, verify the file against `SHA256SUMS.txt` on Releases, then click **More info → Run anyway**. Always download only from the official Releases page.

---

## 2. Quick Start (6 Steps)

### 1. Open a `.clip` Project (Read-Only)
- Click **Open .clip** in the top-left bar (or the center button on the empty screen) to pick your `.clip` file.
- Or paste the `.clip` path into the top input box and press `Enter`.
- Previously opened projects are saved in the **Recent files…** dropdown for one-click switching.

### 2. Choose Timeline, Frame Range & 2D Camera
- **Multiple Timelines**: If a `.clip` contains multiple timelines, a selector appears automatically in the top bar.
- **Range Preview (Long-Shot Speedup)**: Enter start and end frames (1-based, matching CSP) in the bottom **Range** boxes and click **Apply** to render and loop only that segment.
- **2D Camera**: Toggle **2D Camera: ON / OFF** to preview with or without camera motion. Output is cropped strictly to CSP's camera/reference frame.
- While rendering, the top-right status pill and bottom progress bar display live frame progress.

### 3. Playback Controls & Loop Replay
- Click **▶ Play** or press `Space` to play/pause (`Space` keeps working even after clicking the timeline scrubber).
- Supports `0.25x`, `0.5x`, `1.0x`, `1.5x`, `2.0x` playback speeds and **Onion Skin** overlays.
- **Loop / Replay from Frame 1**: With **Loop** enabled, playback wraps automatically. With **Loop** turned off, playback pauses on the final frame; pressing Play or `Space` again automatically restarts from frame 1.

### 4. Pan & Zoom the Canvas
- **Pan**: Simply **left-click and drag** directly on the canvas (no `Space` key required, works even during playback).
- **Zoom**: Scroll the **mouse wheel** to zoom centered on the cursor.
- **Reset**: **Double-click** the canvas to reset to 100% centered view.

### 5. Adjust Clarity (True Backend Render Resolution)
The clarity dropdown on the bottom right controls the actual backend render scale. Switching presets cancels any active render immediately and isolates disk caches by exact scale so frames never mix:

| Preset | Best For | Standard Canvas (513–4095px, e.g. 1872×1322) | Giant Canvas (≥4096px, e.g. 7546×11786) |
|---|---|---|---|
| **Auto Fast (Default)** | Everyday timing, motion & camera checks (fastest) | `1/4` scale (up to 6 workers) | `1/8` scale (up to 6 workers) |
| **Clear (2×)** | Closer checks on line art, expressions & borders | `1/2` scale (up to 4 workers) | `1/4` scale (up to 4 workers) |
| **High (Heavy)** | Detailed spot checks (slower, higher RAM) | `Native 1.0` (single-worker exact render) | **Safety cap `1/2`** (up to 2 workers, prevents OOM) |

> **Recommendations & Safety Caps**:
> - Keep **Auto Fast** for day-to-day animation work—it gives the best speed and memory efficiency.
> - The top-left HUD shows the active preset, actual scale, and true rendered pixel size (e.g. `Clear(1/4 · 512×288)`).
> - On giant `≥4096px` canvases, **High** automatically enforces a `1/2` safety cap and reduces worker concurrency to `2` to avoid accidental out-of-memory crashes.
> - Changing clarity before opening a `.clip` is remembered and applied automatically when you open a file.

### 6. Live Sync with CSP: `Ctrl+S` Auto-Watch
- Keep **Watch Save: ON** (enabled by default).
- Whenever you press **`Ctrl+S`** in Clip Studio Paint, the previewer waits for the file write to settle and automatically reloads while preserving your timeline, range, camera, and clarity settings.
- Click **Reload** anytime to force a fresh read.

---

## 3. Keyboard & Mouse Shortcuts

| Action | Shortcut / Mouse |
|---|---|
| Play / Pause | `Space` (works even when scrubber is focused) |
| Previous / Next Frame | `←` / `→` or `,` / `.` |
| First / Last Frame | `Home` / `End` |
| Pan Canvas | Left-click drag |
| Zoom Canvas | Mouse wheel (cursor-centered) |
| Reset View to 100% | Double-click canvas |
| Close Guide / Support Dialog | `Esc` or click outside the dialog |

> Global playback shortcuts are automatically blocked while the Guide or Support dialog is open.

---

## 4. Requirements & FAQ

- **System Requirements**: Windows 10 / 11 (x64) with **Chrome** or **Edge** installed. The previewer runs as a dedicated local app window and shuts down its local background server automatically when you close the window.
- **Why does it only show the camera frame?** The preview crops to CSP's camera/reference frame so you see the final shot framing without surrounding production margins or guides.
- **How can I speed up very long shots?** Stay on **Auto Fast** and use the bottom **Range** inputs to render only the section you are actively revising.
- **Minor visual differences vs. CSP?** Proxy rendering trades tiny details for speed; very thin borders, tiny text, or unsupported layer effects may differ slightly from CSP. Switch temporarily to **Clear (2×)** or **High** when inspecting fine line art.
- **In-app guide**: Click **? Guide** in the top bar anytime (never pops up automatically).
