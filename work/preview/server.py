"""Local HTTP server and background render manager for CSP Live GPU Previewer.

Strictly read-only on source .clip files. All rendered frame caches are written
exclusively inside <bridge_root>/out/preview-cache/ (never %TEMP%).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import datetime
import os
import platform
import shutil
from collections import deque
import subprocess
import sys
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
import re
import uuid
from urllib.parse import parse_qs, unquote, urlparse

try:
    import sqlite3
except Exception:
    sqlite3 = None  # type: ignore[assignment]

from work.cspae.adapters import ToolAdapters
from work.cspae.core import CspaeError

MAX_CACHE_DIRS = 6
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MAX_RECENT_FILES = 10
MAX_MERGED_RECENT = 20
MAX_DROP_COPIES = 6
MAX_DROP_UPLOAD_BYTES = 1024 * 1024 * 1024  # 1 GiB hard cap for local drop copy
CSP_SYNC_MIN_INTERVAL_S = 2.0
# Rendering a full canvas is well parallelizable because each worker reads
# the immutable clip and writes its own contiguous frame range.  Six workers
# measured about 33 s for the 75-frame full-canvas project (vs ~100 s single)
# while keeping aggregate working set near 6 GiB.
MAX_RENDER_WORKERS = 6
MAX_DIAG_LOGS = 400
_DIAG_LOCK = threading.Lock()
_DIAG_LOGS: deque[str] = deque(maxlen=MAX_DIAG_LOGS)


def _diag_log(category: str, message: str) -> None:
    """Append a timestamped diagnostic line to the in-memory ring buffer."""
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    clean = " | ".join(str(message).splitlines()).strip()
    if len(clean) > 1200:
        clean = clean[:1200] + "...(truncated)"
    line = f"[{ts}] [{category}] {clean}"
    with _DIAG_LOCK:
        _DIAG_LOGS.append(line)



_FILEPATH_COL_RE = re.compile(r"filepath(\d+)$", re.IGNORECASE)
_SAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def _sanitize_drop_filename(raw_name: str) -> str:
    """Extract a safe .clip basename with zero path-traversal components."""
    base = Path(str(raw_name or "").replace("\\", "/")).name.strip()
    base = _SAFE_FILENAME_RE.sub("_", base).strip(". ")
    if not base:
        base = "dropped.clip"
    if not base.lower().endswith(".clip"):
        raise ValueError("仅支持拖入 .clip 文件")
    if len(base) > 120:
        base = base[:115] + ".clip"
    return base


def _discover_csp_recent_dbs() -> list[Path]:
    """Locate Clip Studio Paint's read-only RecentFiles SQLite database(s).

    Checks optional env override ``WAI_CSP_RECENT_DB`` first (for automated
    tests), then standard Windows ``%APPDATA%\\CELSYSUserData\\CELSYS\\...``
    and legacy/locale paths.  Never creates or modifies any directory or file.
    """
    candidates: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        try:
            if p.is_file():
                key = str(p.resolve()).casefold()
                if key not in seen:
                    seen.add(key)
                    candidates.append(p.resolve())
        except OSError:
            pass

    env_override = os.environ.get("WAI_CSP_RECENT_DB", "").strip()
    if env_override:
        for part in env_override.split(os.pathsep):
            if part.strip():
                _add(Path(part.strip()))
        return candidates

    roots: list[Path] = []
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        ap = Path(appdata)
        roots.append(ap / "CELSYSUserData" / "CELSYS")
        roots.append(ap / "CELSYS")
    userprofile = os.environ.get("USERPROFILE", "").strip()
    if userprofile:
        up = Path(userprofile)
        roots.append(up / "Documents" / "CELSYS")
        roots.append(up / "AppData" / "Roaming" / "CELSYSUserData" / "CELSYS")

    for r in roots:
        if not r.is_dir():
            continue
        try:
            for ver_dir in r.glob("CLIPStudioPaint*"):
                if not ver_dir.is_dir():
                    continue
                for sub in ("RecentFiles/recentfiles", "RecentFiles/recentfiles.sqlite", "recentfiles"):
                    _add(ver_dir / sub)
        except OSError:
            continue

    candidates.sort(key=lambda p: (p.stat().st_mtime_ns if p.is_file() else 0), reverse=True)
    return candidates


def _read_csp_recent_db_readonly(db_path: Path) -> list[str]:
    """Strictly read-only query of CSP's recentfilescanvas table.

    Uses ``mode=ro&immutable=1`` first so SQLite never writes WAL/SHM files or
    takes write locks even while CSP is running.  Returns existing ``.clip``
    file paths in recency order.
    """
    if sqlite3 is None or not db_path.is_file():
        return []

    def _query(conn: Any) -> list[str]:
        cur = conn.cursor()
        tables = [
            row[0]
            for row in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            if isinstance(row[0], str)
        ]
        target_table = None
        for tname in tables:
            if tname.lower() == "recentfilescanvas":
                target_table = tname
                break
        if target_table is None:
            for tname in tables:
                if "recentfiles" in tname.lower():
                    target_table = tname
                    break
        if target_table is None:
            return []

        cols_info = cur.execute(f'PRAGMA table_info("{target_table}")').fetchall()
        fp_cols: list[tuple[int, str]] = []
        has_pw_id = False
        for col in cols_info:
            cname = str(col[1])
            if cname.lower() == "_pw_id":
                has_pw_id = True
            m = _FILEPATH_COL_RE.search(cname)
            if m:
                fp_cols.append((int(m.group(1)), cname))
        if not fp_cols:
            return []
        fp_cols.sort(key=lambda item: item[0])
        col_sql = ", ".join(f'"{c}"' for _, c in fp_cols)
        order_sql = ' ORDER BY "_PW_ID" DESC' if has_pw_id else ""
        rows = cur.execute(f'SELECT {col_sql} FROM "{target_table}"{order_sql}').fetchall()

        found: list[str] = []
        seen: set[str] = set()
        for row in rows:
            for val in row:
                if not isinstance(val, str):
                    continue
                s = val.strip()
                if not s or "\x00" in s or len(s) > 1024:
                    continue
                if not s.lower().endswith(".clip"):
                    continue
                try:
                    fp = Path(s)
                    if not fp.is_file():
                        continue
                    resolved = str(fp.resolve())
                except OSError:
                    continue
                key = resolved.casefold()
                if key not in seen:
                    seen.add(key)
                    found.append(resolved)
        return found

    # immutable=1 is the ONLY open mode we allow for CSP's database.  The
    # ordinary mode=ro may still create -wal/-shm sidecars for WAL databases.
    # A transient read failure simply returns no entries for this poll; the
    # next mtime/size change (or forced preflight refresh) will retry.
    conn = None
    try:
        uri = f"{db_path.resolve().as_uri()}?mode=ro&immutable=1"
        conn = sqlite3.connect(uri, uri=True, timeout=0.5)
        return _query(conn)
    except Exception:
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _resolve_log_export_dir(bridge_root: Path) -> Path:
    """Return a visible, predictable folder for exported diagnostic logs."""
    candidates = [
        Path.home() / "Downloads" / "WaiGodspeedLogs",
        bridge_root / "out" / "logs",
    ]
    for cand in candidates:
        try:
            cand.mkdir(parents=True, exist_ok=True)
            return cand.resolve()
        except OSError:
            continue
    return (bridge_root / "out").resolve()


def _reveal_file_in_explorer(target_path: Path) -> bool:
    """Best-effort reveal of a file (or folder) in the OS file manager.

    Never raises; returns True if the reveal command was launched cleanly.
    """
    try:
        resolved = target_path.resolve()
        if os.name == "nt":
            if resolved.is_file():
                # Windows Explorer parses /select,"<path>" verbatim.
                subprocess.Popen(f'explorer.exe /select,"{resolved}"')
                return True
            folder = resolved if resolved.is_dir() else resolved.parent
            if folder.is_dir():
                os.startfile(str(folder))  # type: ignore[attr-defined]
                return True
            return False
        if sys.platform == "darwin":
            args = ["open", "-R", str(resolved)] if resolved.is_file() else ["open", str(resolved)]
            subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        opener = shutil.which("xdg-open")
        if opener:
            folder = resolved.parent if resolved.is_file() else resolved
            subprocess.Popen([opener, str(folder)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        return False
    except Exception as exc:
        _diag_log("reveal_error", f"{type(exc).__name__}: {exc}")
        return False


def _sorted_png_names(directory: Path) -> list[str]:
    names = [p.name for p in directory.glob("*.png")]
    def _key(name: str) -> tuple[int, str]:
        stem = name[:-4] if name.lower().endswith(".png") else name
        return (int(stem), name) if stem.isdigit() else (10**9, name)
    return sorted(names, key=_key)


def _safe_stat(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _decode_bytes(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    return raw.decode("utf-8", errors="replace")


def _parse_timelines(anim_data: dict[str, Any]) -> list[dict[str, Any]]:
    raw_tls = anim_data.get("timelines") or []
    result: list[dict[str, Any]] = []
    for idx, tl in enumerate(raw_tls):
        main_id = int(tl.get("main_id", idx + 1))
        name = str(tl.get("name") or f"Timeline {main_id}")
        fps = float(tl.get("frame_rate") or 24.0)
        start_f = int(round(float(tl.get("start_frame") or 0.0)))
        end_excl = int(round(float(tl.get("end_frame") or (start_f + 1))))
        last_incl = max(start_f, end_excl - 1)
        current_f = int(round(float(tl.get("current_frame") or start_f)))
        tracks = tl.get("tracks") or []
        has_camera = any(
            str(t.get("kind") or "").lower() in ("camera", "camera_2d", "2005")
            for t in tracks
        )
        result.append(
            {
                "main_id": main_id,
                "name": name,
                "fps": fps,
                "start_frame": start_f,
                "end_frame_exclusive": end_excl,
                "last_frame": last_incl,
                "current_frame": max(start_f, min(last_incl, current_f)),
                "has_camera": has_camera,
                "track_count": len(tracks),
            }
        )
    return result


CLARITY_MODES = ("auto", "clear", "high")
CLARITY_LABELS = {
    "auto": "自动流畅",
    "clear": "清晰",
    "high": "高清",
}
_CLARITY_ALIASES = {
    "auto": "auto",
    "fast": "auto",
    "default": "auto",
    "clear": "clear",
    "standard": "clear",
    "medium": "clear",
    "high": "high",
    "hd": "high",
    "original": "high",
}


def normalize_clarity(value: str | None) -> str:
    """Validate and normalize a user-supplied clarity preset name."""
    if value is None or str(value).strip() == "":
        return "auto"
    key = str(value).strip().lower()
    mapped = _CLARITY_ALIASES.get(key)
    if mapped is None:
        raise ValueError(f"不支持的清晰度档位：{value}（可选：auto / clear / high）")
    return mapped


def _timeline_argument(timelines: list[dict[str, Any]], main_id: int) -> int:
    """Translate a timeline's CSP main_id into cspf's 1-based ``--timeline`` ordinal.

    CSP main IDs are arbitrary database IDs (e.g. 3 and 4 in a two-timeline
    file), while `cspf frames --timeline N` selects the N-th timeline in the
    animation's stored order.  Passing the main ID directly fails whenever
    it is outside 1..len(timelines), which is common in multi-timeline files.
    """
    for index, timeline in enumerate(timelines):
        if timeline.get("main_id") == main_id:
            return index + 1
    raise ValueError(f"未找到所选时间轴（main_id={main_id}）")


def _auto_render_scale(canvas: dict[str, Any]) -> float | None:
    """Keep large canvases within a safe software-render budget on this machine.

    The preview shows only CSP's camera/reference-frame crop (the user does
    not want the surrounding working canvas or production guides).  Pick a
    power-of-two proxy by canvas size for speed: >=4096px canvases at 1/8,
    >512px at 1/4; tiny canvases stay native.  Powers of two keep cspf's
    reduced layer-texture cache fast.
    """
    try:
        longest = max(float(canvas.get("width") or 0), float(canvas.get("height") or 0))
    except (TypeError, ValueError):
        return None
    if longest >= 4096.0:
        return 0.125
    if longest > 512.0:
        return 0.25
    return None


def resolve_render_clarity(
    canvas: dict[str, Any],
    clarity: str = "auto",
) -> tuple[float | None, int, bool, str]:
    """Resolve (render_scale, max_workers, capped, hint) for a canvas and clarity preset.

    - ``auto`` preserves the exact v1.1.3 power-of-two proxy and worker budget.
    - ``clear`` steps up one power-of-two level (2x linear / 4x pixels) with a
      moderate worker cap (<=4) to keep peak RAM predictable.
    - ``high`` steps up two levels, but hard-caps giant (>=4096px) canvases at
      0.5 (1/2) with <=2 workers so users cannot accidentally OOM at native 1.0.
      Medium canvases (513..4095px) can use native 1.0 (single-worker exact path).
    """
    mode = normalize_clarity(clarity)
    try:
        longest = max(float(canvas.get("width") or 0), float(canvas.get("height") or 0))
    except (TypeError, ValueError):
        longest = 0.0

    if mode == "auto":
        scale = _auto_render_scale(canvas)
        max_w = 1 if scale is None else MAX_RENDER_WORKERS
        return scale, max_w, False, ""

    if longest >= 4096.0:
        if mode == "clear":
            return 0.25, 4, False, "已切换为「清晰 (1/4)」：耗时与内存占用高于自动流畅"
        # Hard safety cap for giant canvases (>=4096px): never allow native 1.0
        return (
            0.5,
            2,
            True,
            "超大画布安全保护：高清档已限制为 1/2 清晰度（并发上限 2），避免内存溢出",
        )

    if longest > 512.0:
        if mode == "clear":
            return 0.5, 4, False, "已切换为「清晰 (1/2)」：耗时与内存占用高于自动流畅"
        # Native 1.0 exact render on medium canvases (<4096px), single worker
        return None, 1, False, "已切换为「高清 (原画 1.0)」：单进程精确渲染，耗时与内存占用较高"

    # Tiny canvases (<=512px) or unknown dimensions stay native
    return None, 1, False, ""


def _clarity_hint_code(canvas: dict[str, Any], clarity: str) -> str:
    """Return a stable machine-readable hint code for frontend i18n."""
    mode = normalize_clarity(clarity)
    if mode == "auto":
        return ""
    try:
        longest = max(float(canvas.get("width") or 0), float(canvas.get("height") or 0))
    except (TypeError, ValueError):
        longest = 0.0
    if longest >= 4096.0:
        return "clear_quarter" if mode == "clear" else "high_capped_half"
    if longest > 512.0:
        return "clear_half" if mode == "clear" else "high_native"
    return ""


def _infer_reason_code(reason: str) -> str:
    """Infer a stable i18n code from common reload reason strings."""
    r = (reason or "").strip()
    if not r:
        return ""
    if "自动刷新" in r or "Ctrl+S" in r or "保存" in r:
        return "auto_watch"
    if "强制刷新" in r:
        return "manual_reload"
    if "切换时间轴" in r:
        return "timeline"
    if "开启 2D 摄像机" in r:
        return "camera_on"
    if "关闭 2D 摄像机" in r:
        return "camera_off"
    if "切换区间" in r:
        return "range"
    if "切换清晰度" in r:
        return "clarity"
    if "启动加载" in r:
        return "startup"
    if "临时副本" in r:
        return "drop_copy"
    if "拖入打开" in r:
        return "drop_original"
    if "打开文件" in r:
        return "open"
    return "params"


class PreviewManager:
    """Manages active .clip inspection, background cspf frames rendering, and auto-watch."""

    def __init__(self, bridge_root: Path, adapters: ToolAdapters | None = None) -> None:
        self.bridge_root = bridge_root.resolve()
        self.adapters = adapters or ToolAdapters(self.bridge_root)
        self.cache_root = self.bridge_root / "out" / "preview-cache"
        self.cache_root.mkdir(parents=True, exist_ok=True)
        self.drop_root = self.bridge_root / "out" / "preview-drops"
        self.drop_root.mkdir(parents=True, exist_ok=True)
        self.recent_file = self.cache_root / "recent.json"

        self._lock = threading.RLock()
        self._active_proc: subprocess.Popen[bytes] | None = None
        self._active_procs: list[subprocess.Popen[bytes]] = []
        self._stop_event = threading.Event()
        self._job_seq = 0

        self.clip_path: Path | None = None
        self.clip_stat: tuple[int, int] | None = None
        self.canvas: dict[str, Any] = {}
        self.timelines: list[dict[str, Any]] = []
        self.selected_timeline_id: int | None = None
        self.camera_enabled: bool = True
        self.from_frame: int = 0
        self.to_frame: int = 0
        self.auto_watch: bool = True
        self.clarity: str = "auto"
        self.render_scale: float | None = None
        self.clarity_capped: bool = False
        self.clarity_hint: str = ""
        self.clarity_hint_code: str = ""

        self.status: str = "idle"  # idle | rendering | ready | error
        self.error_message: str = ""
        self.cache_key: str = ""
        self.cache_dir: Path | None = None
        self.frame_files: list[str] = []
        self.total_frames: int = 0
        self.render_started_at: float = 0.0
        self.render_elapsed_ms: int = 0
        self.revision: int = 0
        self.last_reload_reason: str = ""

        self.is_drop_copy: bool = False
        self.display_clip_name: str = ""
        self._last_exported_log: Path | None = None

        self._recent: list[str] = self._load_recent()
        self._csp_recent: list[str] = []
        self._csp_db_sig: tuple[tuple[str, int, int], ...] = ()
        self._csp_db_count: int = 0
        self._csp_last_checked: float = 0.0
        self._refresh_csp_recent_locked(force=True)
        self._watcher_thread = threading.Thread(
            target=self._watch_loop, name="clip-file-watcher", daemon=True
        )
        self._watcher_thread.start()
        _diag_log("init", f"PreviewManager started (python={sys.version.split()[0]}, exe={sys.executable})")

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            self._cancel_active_proc_locked()

    def _load_recent(self) -> list[str]:
        if not self.recent_file.is_file():
            return []
        try:
            data = json.loads(self.recent_file.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [str(x) for x in data if isinstance(x, str)][:MAX_RECENT_FILES]
        except Exception:
            pass
        return []

    def _save_recent_locked(self, path_str: str) -> None:
        # Never persist ephemeral drop-imported copies into player recent history.
        try:
            if str(Path(path_str).resolve()).casefold().startswith(str(self.drop_root.resolve()).casefold()):
                return
        except OSError:
            pass
        items = [p for p in self._recent if p.casefold() != path_str.casefold()]
        items.insert(0, path_str)
        self._recent = items[:MAX_RECENT_FILES]
        try:
            self.recent_file.write_text(
                json.dumps(self._recent, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _refresh_csp_recent_locked(self, *, force: bool = False) -> None:
        """Refresh read-only CSP recent files when DB mtime/size changes."""
        now = time.monotonic()
        if not force and (now - self._csp_last_checked) < CSP_SYNC_MIN_INTERVAL_S:
            return
        self._csp_last_checked = now
        dbs = _discover_csp_recent_dbs()
        self._csp_db_count = len(dbs)
        sig_items: list[tuple[str, int, int]] = []
        for db in dbs:
            st = _safe_stat(db)
            if st is not None:
                sig_items.append((str(db).casefold(), st[0], st[1]))
        sig = tuple(sig_items)
        if not force and sig == self._csp_db_sig:
            return
        self._csp_db_sig = sig
        merged: list[str] = []
        seen: set[str] = set()
        for db in dbs:
            for item in _read_csp_recent_db_readonly(db):
                k = item.casefold()
                if k not in seen:
                    seen.add(k)
                    merged.append(item)
        self._csp_recent = merged

    def _merged_recent_items_locked(self) -> list[dict[str, str]]:
        """Merge player-opened recent files (first) with live CSP recent files."""
        csp_keys = {p.casefold() for p in self._csp_recent}
        items: list[dict[str, str]] = []
        seen: set[str] = set()

        for p in self._recent:
            k = p.casefold()
            if k in seen:
                continue
            seen.add(k)
            src = "both" if k in csp_keys else "player"
            items.append({"path": p, "name": Path(p).name or p, "source": src})

        for p in self._csp_recent:
            k = p.casefold()
            if k in seen:
                continue
            seen.add(k)
            items.append({"path": p, "name": Path(p).name or p, "source": "csp"})

        return items[:MAX_MERGED_RECENT]

    def match_dropped_file(
        self,
        name: str,
        size: int | None,
        last_modified_ms: float | None = None,
    ) -> dict[str, Any]:
        """Try to match a browser-dropped File to an unambiguous original local path."""
        base = Path(str(name or "").replace(chr(92), "/")).name.strip()
        if not base or not base.lower().endswith(".clip"):
            return {"matched": False, "path": "", "ambiguous": False}
        try:
            req_size = int(size) if size is not None else -1
        except (TypeError, ValueError):
            req_size = -1
        if req_size < 0:
            return {"matched": False, "path": "", "ambiguous": False}
        try:
            req_mtime_ms = float(last_modified_ms) if last_modified_ms is not None else None
        except (TypeError, ValueError):
            req_mtime_ms = None

        with self._lock:
            self._refresh_csp_recent_locked(force=True)
            pool: list[str] = []
            seen: set[str] = set()
            drop_prefix = str(self.drop_root.resolve()).casefold()

            def _add_cand(p_str: str) -> None:
                if not p_str:
                    return
                k = p_str.casefold()
                if k in seen or k.startswith(drop_prefix):
                    return
                seen.add(k)
                pool.append(p_str)

            if self.clip_path and not self.is_drop_copy:
                _add_cand(str(self.clip_path))
            for item in self._merged_recent_items_locked():
                _add_cand(item["path"])

        hits: list[tuple[float, str]] = []
        target_name = base.casefold()
        for p_str in pool:
            fp = Path(p_str)
            if fp.name.casefold() != target_name:
                continue
            st = _safe_stat(fp)
            if st is None or st[1] != req_size:
                continue
            mtime_ms = st[0] / 1_000_000.0
            diff_ms = abs(mtime_ms - req_mtime_ms) if req_mtime_ms is not None else 0.0
            hits.append((diff_ms, str(fp.resolve())))

        if not hits:
            return {"matched": False, "path": "", "ambiguous": False}

        if len(hits) == 1:
            diff_ms, matched_path = hits[0]
            if req_mtime_ms is None or diff_ms <= 5000.0:
                _diag_log("drop_match", f"matched original file (name={base}, size={req_size}, diff_ms={int(diff_ms)})")
                return {"matched": True, "path": matched_path, "ambiguous": False}
            return {"matched": False, "path": "", "ambiguous": False}

        # Multiple candidates share basename & size: require a unique close mtime match
        hits.sort(key=lambda item: item[0])
        close_hits = [h for h in hits if h[0] <= 2500.0]
        if len(close_hits) == 1:
            diff_ms, matched_path = close_hits[0]
            _diag_log("drop_match", f"disambiguated original file (name={base}, size={req_size}, diff_ms={int(diff_ms)})")
            return {"matched": True, "path": matched_path, "ambiguous": False}
        _diag_log("drop_match", f"ambiguous match for name={base} size={req_size} candidates={len(hits)}")
        return {"matched": False, "path": "", "ambiguous": True}

    def prune_drop_copies(self, keep_path: Path | None = None) -> None:
        """Conservatively clean old temporary drop copies under out/preview-drops/."""
        try:
            keep_key = str(keep_path.resolve()).casefold() if keep_path else ""
            active_key = str(self.clip_path.resolve()).casefold() if (self.clip_path and self.is_drop_copy) else ""
            files = [
                f
                for f in self.drop_root.glob("*.clip")
                if f.is_file() and str(f.resolve()).casefold() not in (keep_key, active_key)
            ]
            files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for old in files[MAX_DROP_COPIES - 1 :]:
                try:
                    old.unlink()
                except OSError:
                    pass
        except OSError:
            pass

    def export_diagnostic_log(self, client_info: dict[str, Any] | None = None) -> dict[str, Any]:
        """Write diagnostic report to a visible folder and reveal it in Explorer."""
        ts_name = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        report_txt = self.build_diagnostic_report(client_info=client_info)
        candidates = [Path.home() / "Downloads" / "WaiGodspeedLogs", self.bridge_root / "out" / "logs"]
        dest: Path | None = None
        last_error: OSError | None = None
        for export_dir in candidates:
            try:
                export_dir.mkdir(parents=True, exist_ok=True)
                candidate = export_dir / f"wai-preview-log-{ts_name}.txt"
                suffix = 1
                while candidate.exists():
                    candidate = export_dir / f"wai-preview-log-{ts_name}-{suffix:02d}.txt"
                    suffix += 1
                candidate.write_text(report_txt, encoding="utf-8")
                dest = candidate.resolve()
                break
            except OSError as exc:
                last_error = exc
                continue
        if dest is None:
            raise OSError(f"无法写入诊断日志：{last_error}")
        with self._lock:
            self._last_exported_log = dest
        revealed = _reveal_file_in_explorer(dest)
        _diag_log("export_log_saved", f"saved={dest.name} revealed={revealed}")
        return {
            "path": str(dest),
            "dir": str(dest.parent),
            "filename": dest.name,
            "revealed": revealed,
        }

    def open_log_folder(self) -> dict[str, Any]:
        """Re-open the last exported log location (or default log folder) in Explorer."""
        with self._lock:
            target = self._last_exported_log
        if target is None or not target.exists():
            target = _resolve_log_export_dir(self.bridge_root)
        revealed = _reveal_file_in_explorer(target)
        return {
            "path": str(target),
            "dir": str(target.parent if target.is_file() else target),
            "revealed": revealed,
        }

    def _cancel_active_proc_locked(self) -> None:
        procs = list(self._active_procs)
        if self._active_proc is not None and self._active_proc not in procs:
            procs.append(self._active_proc)
        for proc in procs:
            if proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
        for proc in procs:
            if proc.poll() is None:
                try:
                    proc.wait(timeout=1.5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        self._active_proc = None
        self._active_procs = []

    def _prune_old_caches(self, keep_key: str) -> None:
        try:
            dirs = [
                d
                for d in self.cache_root.iterdir()
                if d.is_dir() and d.name != keep_key and d.name != "app-profile"
            ]
            dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for old in dirs[MAX_CACHE_DIRS - 1 :]:
                shutil.rmtree(old, ignore_errors=True)
        except OSError:
            pass

    def _make_cache_key(
        self,
        clip_path: Path,
        stat_pair: tuple[int, int],
        timeline_id: int,
        from_frame: int,
        to_frame: int,
        camera: bool,
        render_scale: float | None = None,
        clarity: str = "auto",
    ) -> str:
        raw = f"{str(clip_path).lower()}|{stat_pair[0]}|{stat_pair[1]}|{timeline_id}|{from_frame}|{to_frame}|{int(camera)}"
        if render_scale is not None:
            # Include renderer generation and exact proxy scale so frames from
            # different clarity presets or older pipelines never collide.
            raw += f"|fast-v10|{render_scale:.4f}"
        elif normalize_clarity(clarity) != "auto":
            # Native 1.0 requested via explicit clarity preset (e.g. high on <4096px).
            raw += "|native-v10|1.0000"
        stress_rotation = os.environ.get("CSPF_STRESS_CAMERA_ROTATION", "").strip()
        if stress_rotation:
            # Diagnostic preview mode only: never reuse normal frames when
            # the test process animates the camera rotation.
            raw += f"|stress-camera-rotation|{stress_rotation}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def open_clip(
        self,
        path_str: str,
        *,
        timeline_id: int | None = None,
        camera: bool | None = None,
        from_frame: int | None = None,
        to_frame: int | None = None,
        clarity: str | None = None,
        force: bool = False,
        reason: str = "打开文件",
        is_drop_copy: bool = False,
        display_name: str = "",
    ) -> dict[str, Any]:
        req_clarity = normalize_clarity(clarity) if clarity is not None else None
        cleaned = path_str.strip().strip('"').strip("'")
        if not cleaned:
            raise ValueError("请输入或选择一个 .clip 文件路径")
        clip = Path(cleaned)
        if not clip.is_file():
            raise FileNotFoundError(f"找不到文件：{clip}")

        stat_pair = _safe_stat(clip)
        if stat_pair is None:
            raise OSError(f"无法读取文件信息：{clip}")

        # Inspect metadata using cspf (strictly read-only)
        anim_data = self.adapters.cspf_anim(clip)
        timelines = _parse_timelines(anim_data)
        if not timelines:
            raise ValueError("这个 .clip 文件里没有动画时间轴（无法播放预览）")

        canvas_info: dict[str, Any] = {}
        try:
            # ToolAdapters.cspf_inspect returns (layers_by_id, canvas_dict).
            _, canvas_raw = self.adapters.cspf_inspect(clip)
            canvas_info = {
                "width": int(round(float(canvas_raw.get("width") or 0))),
                "height": int(round(float(canvas_raw.get("height") or 0))),
                "dpi": float(canvas_raw.get("dpi") or canvas_raw.get("resolution") or 0),
            }
        except Exception:
            canvas_info = {}

        # Choose timeline
        chosen_tl = timelines[0]
        if timeline_id is not None:
            for tl in timelines:
                if tl["main_id"] == timeline_id:
                    chosen_tl = tl
                    break

        f_start = chosen_tl["start_frame"]
        f_last = chosen_tl["last_frame"]
        req_from = f_start if from_frame is None else max(f_start, min(f_last, int(from_frame)))
        req_to = f_last if to_frame is None else max(req_from, min(f_last, int(to_frame)))

        with self._lock:
            self.clip_path = clip.resolve()
            self.clip_stat = stat_pair
            self.canvas = canvas_info
            self.timelines = timelines
            self.selected_timeline_id = chosen_tl["main_id"]
            if camera is not None:
                self.camera_enabled = bool(camera)
            else:
                self.camera_enabled = bool(chosen_tl.get("has_camera", True))
            self.from_frame = req_from
            self.to_frame = req_to
            if req_clarity is not None:
                self.clarity = req_clarity
            self.is_drop_copy = bool(is_drop_copy)
            self.display_clip_name = display_name.strip() if display_name else self.clip_path.name
            self.last_reload_reason = reason
            if not self.is_drop_copy:
                self._save_recent_locked(str(self.clip_path))
            self._start_render_locked(force=force)
            return self.get_status()

    def set_clarity(self, clarity: str, *, reason: str | None = None) -> dict[str, Any]:
        """Persist clarity preset; rerender immediately if a clip is already open."""
        norm = normalize_clarity(clarity)
        with self._lock:
            self.clarity = norm
            if self.clip_path is None:
                _, _, capped, hint = resolve_render_clarity({}, norm)
                self.render_scale = None
                self.clarity_capped = capped
                self.clarity_hint = hint
                self.clarity_hint_code = ""
                return self.get_status()
            self.last_reload_reason = reason or f"切换清晰度：{CLARITY_LABELS[norm]}"
            self._start_render_locked(force=False)
            return self.get_status()

    def rerender(
        self,
        *,
        timeline_id: int | None = None,
        camera: bool | None = None,
        from_frame: int | None = None,
        to_frame: int | None = None,
        clarity: str | None = None,
        force: bool = False,
        reason: str = "更新预览参数",
    ) -> dict[str, Any]:
        req_clarity = normalize_clarity(clarity) if clarity is not None else None
        with self._lock:
            if self.clip_path is None:
                # Allow remembering clarity preference before any clip is opened.
                if (
                    req_clarity is not None
                    and timeline_id is None
                    and camera is None
                    and from_frame is None
                    and to_frame is None
                    and not force
                ):
                    return self.set_clarity(req_clarity, reason=reason)
                raise ValueError("尚未打开任何 .clip 文件")
            clip_path = self.clip_path
            cur_tl = timeline_id if timeline_id is not None else self.selected_timeline_id
            cur_cam = self.camera_enabled if camera is None else bool(camera)
            cur_from = self.from_frame if from_frame is None else int(from_frame)
            cur_to = self.to_frame if to_frame is None else int(to_frame)
            cur_clarity = self.clarity if req_clarity is None else req_clarity

        # If timeline changed or force reload, re-inspect in case user edited fps/range in CSP
        if force or (timeline_id is not None and timeline_id != self.selected_timeline_id):
            return self.open_clip(
                str(clip_path),
                timeline_id=cur_tl,
                camera=cur_cam,
                from_frame=None if (timeline_id is not None and timeline_id != self.selected_timeline_id) else cur_from,
                to_frame=None if (timeline_id is not None and timeline_id != self.selected_timeline_id) else cur_to,
                clarity=cur_clarity,
                force=force,
                reason=reason,
                is_drop_copy=self.is_drop_copy,
                display_name=self.display_clip_name,
            )

        with self._lock:
            tl = self._get_selected_timeline_locked()
            if tl is None:
                raise ValueError("未找到选中的时间轴")
            f_start = tl["start_frame"]
            f_last = tl["last_frame"]
            self.camera_enabled = cur_cam
            self.clarity = cur_clarity
            self.from_frame = max(f_start, min(f_last, cur_from))
            self.to_frame = max(self.from_frame, min(f_last, cur_to))
            self.last_reload_reason = reason
            self._start_render_locked(force=force)
            return self.get_status()

    def set_auto_watch(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self.auto_watch = bool(enabled)
            return self.get_status()

    def _get_selected_timeline_locked(self) -> dict[str, Any] | None:
        for tl in self.timelines:
            if tl["main_id"] == self.selected_timeline_id:
                return tl
        return self.timelines[0] if self.timelines else None

    def _start_render_locked(self, *, force: bool) -> None:
        assert self.clip_path is not None and self.clip_stat is not None
        assert self.selected_timeline_id is not None

        self._cancel_active_proc_locked()
        self._job_seq += 1
        job_id = self._job_seq

        render_scale, max_workers, capped, hint = resolve_render_clarity(
            self.canvas, self.clarity
        )
        self.render_scale = render_scale
        self.clarity_capped = capped
        self.clarity_hint = hint
        self.clarity_hint_code = _clarity_hint_code(self.canvas, self.clarity)
        key = self._make_cache_key(
            self.clip_path,
            self.clip_stat,
            self.selected_timeline_id,
            self.from_frame,
            self.to_frame,
            self.camera_enabled,
            render_scale,
            clarity=self.clarity,
        )
        cdir = self.cache_root / key
        expected_total = max(1, self.to_frame - self.from_frame + 1)

        self.cache_key = key
        self.cache_dir = cdir
        self.total_frames = expected_total
        self.error_message = ""
        self.render_started_at = time.monotonic()

        # Instant cache hit!
        marker = cdir / ".complete"
        if not force and marker.is_file():
            existing = _sorted_png_names(cdir)
            if len(existing) >= expected_total:
                self.frame_files = existing
                self.status = "ready"
                self.render_elapsed_ms = 0
                self.revision += 1
                return

        if marker.exists():
            try:
                marker.unlink()
            except OSError:
                pass
        if cdir.exists():
            shutil.rmtree(cdir, ignore_errors=True)
        cdir.mkdir(parents=True, exist_ok=True)
        self.frame_files = []
        self.status = "rendering"
        self.render_elapsed_ms = 0
        _diag_log(
            "render",
            f"start job={job_id} file={self.clip_path.name} canvas={self.canvas} "
            f"tl={self.selected_timeline_id} range={self.from_frame}..{self.to_frame} "
            f"cam={self.camera_enabled} clarity={self.clarity} scale={render_scale} "
            f"max_workers={max_workers} capped={capped} reason={self.last_reload_reason}",
        )
        self._prune_old_caches(key)

        clip_path = self.clip_path
        # UI/API and cache keys use CSP's stable main_id, but the cspf CLI
        # numbers timelines by position from 1.  Never pass the main_id as
        # its ordinal: multi-timeline files commonly start at IDs 3, 4, ...
        tl_id = _timeline_argument(self.timelines, self.selected_timeline_id)
        from_f = self.from_frame
        to_f = self.to_frame
        cam_flag = "yes" if self.camera_enabled else "no"
        worker = threading.Thread(
            target=self._run_cspf_frames,
            args=(job_id, clip_path, cdir, tl_id, from_f, to_f, cam_flag, render_scale, max_workers),
            name=f"cspf-render-{job_id}",
            daemon=True,
        )
        worker.start()

    def _run_cspf_frames(
        self,
        job_id: int,
        clip_path: Path,
        cdir: Path,
        tl_id: int,
        from_f: int,
        to_f: int,
        cam_flag: str,
        render_scale: float | None = None,
        max_workers: int = MAX_RENDER_WORKERS,
    ) -> None:
        t0 = time.monotonic()
        procs: list[subprocess.Popen[bytes]] = []
        parts: list[tuple[Path, int, int]] = []
        try:
            cspf = self.adapters.find_cspf()
            total = to_f - from_f + 1
            worker_cap = max(1, min(MAX_RENDER_WORKERS, int(max_workers)))
            workers = 1 if render_scale is None or total < 4 else min(worker_cap, max(1, total // 4))
            for widx in range(workers):
                start_off = total * widx // workers
                end_off = total * (widx + 1) // workers  # exclusive
                part_dir = cdir / f".part-{widx}"
                part_dir.mkdir(parents=True, exist_ok=True)
                cmd = [
                    str(cspf),
                    "frames",
                    str(clip_path),
                    str(part_dir),
                    "--timeline",
                    str(tl_id),
                    "--from",
                    # PreviewManager ranges are zero-based; cspf CLI frames use
                    # CSP's one-based display frame numbers (first=1, last=end).
                    str(from_f + start_off + 1),
                    "--to",
                    str(from_f + end_off),
                    "--camera",
                    cam_flag,
            ]
                if render_scale is not None:
                    # Power-of-two low-quality proxy + reduced layer cache.
                    cmd.extend(["--scale", f"{render_scale:.4f}".rstrip("0").rstrip("."), "--fast", "yes"])
                procs.append(
                    subprocess.Popen(
                        cmd,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        creationflags=_NO_WINDOW,
                    )
                )
                parts.append((part_dir, start_off, end_off))
            with self._lock:
                if job_id != self._job_seq:
                    for proc in procs:
                        if proc.poll() is None:
                            proc.terminate()
                    return
                self._active_procs = list(procs)
                self._active_proc = procs[0]

            outputs: list[tuple[bytes, bytes]] = []
            for proc in procs:
                outputs.append(proc.communicate())
            failures = [(i, proc.returncode) for i, proc in enumerate(procs) if proc.returncode != 0]

            with self._lock:
                if job_id != self._job_seq:
                    return
                if failures:
                    self._active_proc = None
                    self._active_procs = []
                    widx, rc = failures[0]
                    out_b, err_b = outputs[widx]
                    err_txt = (_decode_bytes(err_b) or _decode_bytes(out_b)).strip()
                    self.status = "error"
                    self.error_message = f"cspf 渲染失败 (exit {rc})：{err_txt[:400]}"
                    _diag_log("cspf_error", f"job={job_id} worker={widx} exit={rc} msg={err_txt[:800]}")
                    self.render_elapsed_ms = int((time.monotonic() - t0) * 1000)
                    return

            # Merge each worker's sequential 0000.png names back into global
            # frame order.  Same-volume os.replace is effectively instantaneous.
            for part_dir, start_off, end_off in parts:
                names = _sorted_png_names(part_dir)
                for local_idx, name in enumerate(names):
                    if local_idx >= end_off - start_off:
                        break
                    shutil.move(str(part_dir / name), str(cdir / f"{start_off + local_idx:04d}.png"))
                shutil.rmtree(part_dir, ignore_errors=True)
            elapsed_ms = int((time.monotonic() - t0) * 1000)

            with self._lock:
                if job_id != self._job_seq:
                    return
                self._active_proc = None
                self._active_procs = []

                pngs = _sorted_png_names(cdir)
                if len(pngs) < total:
                    self.status = "error"
                    self.error_message = f"cspf 仅生成 {len(pngs)}/{total} 帧预览图片。"
                    self.render_elapsed_ms = elapsed_ms
                    return

                try:
                    (cdir / ".complete").write_text(str(len(pngs)), encoding="utf-8")
                except OSError:
                    pass

                self.frame_files = pngs
                self.total_frames = len(pngs)
                self.status = "ready"
                self.render_elapsed_ms = elapsed_ms
                self.revision += 1
                _diag_log("render_done", f"job={job_id} frames={len(pngs)} elapsed_ms={elapsed_ms}")
        except Exception as exc:
            for proc in procs:
                if proc.poll() is None:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            with self._lock:
                if job_id != self._job_seq:
                    return
                self._active_proc = None
                self._active_procs = []
                self.status = "error"
                self.error_message = f"渲染异常：{exc}"
                _diag_log("render_exc", f"job={job_id} {type(exc).__name__}: {exc}")
                self.render_elapsed_ms = int((time.monotonic() - t0) * 1000)

    def _watch_loop(self) -> None:
        pending_stat: tuple[int, int] | None = None
        pending_since: float = 0.0
        while not self._stop_event.wait(0.8):
            with self._lock:
                if not self.auto_watch or self.clip_path is None:
                    pending_stat = None
                    continue
                clip = self.clip_path
                known_stat = self.clip_stat

            cur_stat = _safe_stat(clip)
            if cur_stat is None or cur_stat == known_stat:
                pending_stat = None
                continue

            now = time.monotonic()
            if cur_stat != pending_stat:
                pending_stat = cur_stat
                pending_since = now
                continue

            # File size & mtime have stayed stable for >= 0.5s -> safe to re-read!
            if now - pending_since >= 0.5:
                pending_stat = None
                try:
                    with self._lock:
                        cur_tl = self.selected_timeline_id
                        cur_cam = self.camera_enabled
                        cur_from = self.from_frame
                        cur_to = self.to_frame
                    self.open_clip(
                        str(clip),
                        timeline_id=cur_tl,
                        camera=cur_cam,
                        from_frame=cur_from,
                        to_frame=cur_to,
                        reason="检测到 CSP 保存，已自动刷新",
                    )
                except Exception as exc:
                    with self._lock:
                        self.status = "error"
                        self.error_message = f"自动刷新失败：{exc}"

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            rendered_count = len(self.frame_files)
            if self.status == "rendering" and self.cache_dir and self.cache_dir.is_dir():
                try:
                    # Parallel workers write their contiguous chunks under
                    # .part-N/ until the final merge, so count both.
                    rendered_count = sum(1 for _ in self.cache_dir.rglob("*.png"))
                except OSError:
                    rendered_count = 0

            self._refresh_csp_recent_locked()
            merged_items = self._merged_recent_items_locked()
            tl = self._get_selected_timeline_locked()
            return {
                "status": self.status,
                "error": self.error_message,
                "revision": self.revision,
                "reload_reason": self.last_reload_reason,
                "reload_reason_code": _infer_reason_code(self.last_reload_reason),
                "clip_path": "" if self.is_drop_copy else (str(self.clip_path) if self.clip_path else ""),
                "clip_name": (self.display_clip_name or self.clip_path.name) if self.clip_path else "",
                "is_drop_copy": self.is_drop_copy,
                "canvas": self.canvas,
                "timelines": self.timelines,
                "selected_timeline": tl,
                "camera": self.camera_enabled,
                "from_frame": self.from_frame,
                "to_frame": self.to_frame,
                "auto_watch": self.auto_watch,
                "clarity": self.clarity,
                "clarity_label": CLARITY_LABELS.get(self.clarity, "自动流畅"),
                "render_scale": self.render_scale,
                "clarity_capped": self.clarity_capped,
                "clarity_hint": self.clarity_hint,
                "clarity_hint_code": self.clarity_hint_code,
                "cache_key": self.cache_key,
                "rendered_count": rendered_count,
                "total_frames": self.total_frames,
                "frames": self.frame_files if self.status == "ready" else [],
                "render_elapsed_ms": self.render_elapsed_ms,
                "recent": [item["path"] for item in merged_items],
                "recent_items": merged_items,
                "csp_recent_count": len(self._csp_recent),
            }

    def resolve_frame_path(self, cache_key: str, filename: str) -> Path | None:
        if not cache_key or "/" in cache_key or "\\" in cache_key or ".." in cache_key:
            return None
        if not filename or "/" in filename or "\\" in filename or ".." in filename or not filename.endswith(".png"):
            return None
        target = (self.cache_root / cache_key / filename).resolve()
        if not str(target).startswith(str(self.cache_root)):
            return None
        return target if target.is_file() else None

    def build_diagnostic_report(self, client_info: dict[str, Any] | None = None) -> str:
        """Build a privacy-safe plain-text diagnostic log for troubleshooting."""
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            cspf_path = self.adapters.find_cspf()
            cspf_desc = f"{cspf_path} (exists={cspf_path.is_file()})"
        except Exception as exc:
            cspf_desc = f"NOT FOUND ({exc})"

        try:
            import ctypes as _ct  # noqa: F401
            has_ctypes = True
        except Exception:
            has_ctypes = False
        try:
            import tkinter as _tk  # noqa: F401
            has_tkinter = True
        except Exception:
            has_tkinter = False

        browsers = [f"{kind}:{exe.name}" for kind, exe in _desktop_browser_candidates()]
        st = self.get_status()
        cinfo = client_info or {}

        lines = [
            "=== 歪的高速神言 · 诊断日志 (Diagnostic Report) ===",
            f"Generated At: {now_str}",
            "Privacy Note: This report contains runtime diagnostics only (no .clip artwork or layer data).",
            "",
            "[Environment]",
            f"OS / Platform : {platform.platform()} (os.name={os.name})",
            f"Python Version: {sys.version.replace(chr(10), ' ')}",
            f"Python Exe    : {sys.executable}",
            f"Stdlib Checks : ctypes={has_ctypes}, tkinter={has_tkinter}",
            f"cspf Binary   : {cspf_desc}",
            f"Browsers Found: {', '.join(browsers) if browsers else '(none detected)'}",
            "",
            "[Previewer State]",
            f"Status        : {st.get('status')}",
            f"Last Error    : {st.get('error') or '(none)'}",
            f"Clip Name     : {st.get('clip_name') or '(none)'}",
            f"Canvas        : {st.get('canvas')}",
            f"Timeline      : {st.get('selected_timeline')}",
            f"Frame Range   : {st.get('from_frame')}..{st.get('to_frame')} (total={st.get('total_frames')})",
            f"Camera / Watch: camera={st.get('camera')}, auto_watch={st.get('auto_watch')}",
            f"Clarity       : mode={st.get('clarity')}, scale={st.get('render_scale')}, capped={st.get('clarity_capped')}",
            f"Last Render ms: {st.get('render_elapsed_ms')}",
            f"Reload Reason : {st.get('reload_reason_code')} ({st.get('reload_reason')})",
            f"Drop Copy     : {st.get('is_drop_copy')}",
            f"Recent Counts : own={len(self._recent)}, csp={len(self._csp_recent)}, csp_dbs={self._csp_db_count}",
        ]

        if cinfo:
            lines.extend([
                "",
                "[Client / Browser]",
                f"UI Language   : {cinfo.get('lang', '')}",
                f"Viewport      : {cinfo.get('viewport', '')}",
                f"User-Agent    : {cinfo.get('user_agent', '')}",
            ])
            clogs = cinfo.get("client_logs") or []
            if isinstance(clogs, list) and clogs:
                lines.append("Recent Client Errors / Events:")
                for item in clogs[-60:]:
                    lines.append(f"  {item}")

        lines.extend(["", "[Server Event Log]"])
        with _DIAG_LOCK:
            if _DIAG_LOGS:
                lines.extend(_DIAG_LOGS)
            else:
                lines.append("(no server log entries yet)")
        lines.append("")
        return "\n".join(lines)


def _pick_clip_file_dialog_win32(init_str: str) -> str | None:
    """Native Windows file picker via comdlg32 GetOpenFileNameW (no tkinter needed).

    Runs in an isolated Python subprocess so it works cleanly inside Python's
    official Windows Embeddable runtime (which omits tkinter) without touching
    the HTTP server's working directory or thread UI state.
    """
    helper_code = (
        "import ctypes, sys\n"
        "from ctypes import wintypes\n"
        "init_dir = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else None\n"
        "try:\n"
        "    ctypes.windll.shcore.SetProcessDpiAwareness(2)\n"
        "except Exception:\n"
        "    try:\n"
        "        ctypes.windll.user32.SetProcessDPIAware()\n"
        "    except Exception:\n"
        "        pass\n"
        "class OPENFILENAMEW(ctypes.Structure):\n"
        "    _fields_ = [\n"
        "        ('lStructSize', wintypes.DWORD),\n"
        "        ('hwndOwner', wintypes.HWND),\n"
        "        ('hInstance', wintypes.HINSTANCE),\n"
        "        ('lpstrFilter', wintypes.LPCWSTR),\n"
        "        ('lpstrCustomFilter', wintypes.LPWSTR),\n"
        "        ('nMaxCustFilter', wintypes.DWORD),\n"
        "        ('nFilterIndex', wintypes.DWORD),\n"
        "        ('lpstrFile', wintypes.LPWSTR),\n"
        "        ('nMaxFile', wintypes.DWORD),\n"
        "        ('lpstrFileTitle', wintypes.LPWSTR),\n"
        "        ('nMaxFileTitle', wintypes.DWORD),\n"
        "        ('lpstrInitialDir', wintypes.LPCWSTR),\n"
        "        ('lpstrTitle', wintypes.LPCWSTR),\n"
        "        ('Flags', wintypes.DWORD),\n"
        "        ('nFileOffset', wintypes.WORD),\n"
        "        ('nFileExtension', wintypes.WORD),\n"
        "        ('lpstrDefExt', wintypes.LPCWSTR),\n"
        "        ('lCustData', wintypes.LPARAM),\n"
        "        ('lpfnHook', ctypes.c_void_p),\n"
        "        ('lpTemplateName', wintypes.LPCWSTR),\n"
        "        ('pvReserved', ctypes.c_void_p),\n"
        "        ('dwReserved', wintypes.DWORD),\n"
        "        ('FlagsEx', wintypes.DWORD),\n"
        "    ]\n"
        "user32 = ctypes.windll.user32\n"
        "comdlg32 = ctypes.windll.comdlg32\n"
        "comdlg32.GetOpenFileNameW.argtypes = [ctypes.POINTER(OPENFILENAMEW)]\n"
        "comdlg32.GetOpenFileNameW.restype = wintypes.BOOL\n"
        "comdlg32.CommDlgExtendedError.restype = wintypes.DWORD\n"
        "owner = user32.CreateWindowExW(0x00000008, 'STATIC', '', 0, 0, 0, 0, 0, None, None, None, None)\n"
        "try:\n"
        "    file_buf = ctypes.create_unicode_buffer(32768)\n"
        "    # Keep filter_buf alive: embedded NULs would be truncated if passed as plain LPCWSTR str.\n"
        "    filter_str = chr(0).join(['Clip Studio Paint (*.clip)', '*.clip', 'All Files (*.*)', '*.*', ''])\n"
        "    filter_buf = ctypes.create_unicode_buffer(filter_str)\n"
        "    ofn = OPENFILENAMEW()\n"
        "    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)\n"
        "    ofn.hwndOwner = owner\n"
        "    ofn.lpstrFilter = ctypes.cast(filter_buf, wintypes.LPCWSTR)\n"
        "    ofn.nFilterIndex = 1\n"
        "    ofn.lpstrFile = ctypes.cast(file_buf, wintypes.LPWSTR)\n"
        "    ofn.nMaxFile = len(file_buf)\n"
        "    if init_dir:\n"
        "        ofn.lpstrInitialDir = init_dir\n"
        "    ofn.lpstrTitle = '选择要实时预览的 CSP 文件（.clip）'\n"
        "    # OFN_EXPLORER | OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR | OFN_HIDEREADONLY\n"
        "    ofn.Flags = 0x00080000 | 0x00001000 | 0x00000800 | 0x00000008 | 0x00000004\n"
        "    if comdlg32.GetOpenFileNameW(ctypes.byref(ofn)):\n"
        "        sys.stdout.buffer.write(file_buf.value.encode('utf-8'))\n"
        "        sys.stdout.buffer.flush()\n"
        "    else:\n"
        "        err_code = comdlg32.CommDlgExtendedError()\n"
        "        if err_code:\n"
        "            print(f'CommDlgExtendedError: 0x{err_code:04x}', file=sys.stderr)\n"
        "            sys.exit(2)\n"
        "finally:\n"
        "    if owner:\n"
        "        user32.DestroyWindow(owner)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", helper_code, init_str],
        capture_output=True,
        timeout=300,
        creationflags=_NO_WINDOW,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(err or f"win32 file dialog exited with code {proc.returncode}")
    picked = proc.stdout.decode("utf-8", errors="replace").strip()
    return picked or None


def _pick_clip_file_dialog_powershell(init_str: str) -> str | None:
    """Fallback Windows file picker via PowerShell System.Windows.Forms.OpenFileDialog."""
    ps_script = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$f = New-Object System.Windows.Forms.Form; "
        "$f.TopMost = $true; $f.StartPosition = 'Manual'; $f.Location = New-Object System.Drawing.Point(-32000,-32000); "
        "$dlg = New-Object System.Windows.Forms.OpenFileDialog; "
        "$dlg.Title = '选择要实时预览的 CSP 文件（.clip）'; "
        "$dlg.Filter = 'Clip Studio Paint (*.clip)|*.clip|All Files (*.*)|*.*'; "
        "if ($env:WAI_INIT_DIR -and (Test-Path -LiteralPath $env:WAI_INIT_DIR)) { $dlg.InitialDirectory = $env:WAI_INIT_DIR }; "
        "if ($dlg.ShowDialog($f) -eq [System.Windows.Forms.DialogResult]::OK) { [Console]::Write($dlg.FileName) }; "
        "$f.Dispose()"
    )
    env = os.environ.copy()
    env["WAI_INIT_DIR"] = init_str
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-STA", "-Command", ps_script],
        capture_output=True,
        timeout=300,
        env=env,
        creationflags=_NO_WINDOW,
    )
    if proc.returncode != 0:
        err = _decode_bytes(proc.stderr).strip()
        raise RuntimeError(err or f"powershell file dialog exited with code {proc.returncode}")
    picked = proc.stdout.decode("utf-8", errors="replace").strip()
    return picked or None


def _pick_clip_file_dialog(initial_dir: Path | None = None) -> str | None:
    """Open a native OS file dialog in an isolated subprocess (safe from HTTP worker threads)."""
    init_str = str(initial_dir) if initial_dir and initial_dir.is_dir() else ""
    if os.name == "nt":
        try:
            return _pick_clip_file_dialog_win32(init_str)
        except Exception as win32_exc:
            try:
                return _pick_clip_file_dialog_powershell(init_str)
            except Exception as ps_exc:
                raise RuntimeError(f"Win32({win32_exc}); PowerShell({ps_exc})") from ps_exc

    helper_code = (
        "import sys, tkinter as tk\n"
        "from tkinter import filedialog\n"
        "init_dir = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else None\n"
        "root = tk.Tk()\n"
        "root.withdraw()\n"
        "try:\n"
        "    root.attributes('-topmost', True)\n"
        "except Exception:\n"
        "    pass\n"
        "try:\n"
        "    p = filedialog.askopenfilename(\n"
        "        parent=root,\n"
        "        title='选择要实时预览的 CSP 文件（.clip）',\n"
        "        initialdir=init_dir,\n"
        "        filetypes=[('Clip Studio Paint 文件', '*.clip'), ('所有文件', '*.*')],\n"
        "    )\n"
        "    if p:\n"
        "        sys.stdout.buffer.write(p.encode('utf-8'))\n"
        "        sys.stdout.buffer.flush()\n"
        "finally:\n"
        "    root.destroy()\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", helper_code, init_str],
        capture_output=True,
        timeout=300,
        creationflags=_NO_WINDOW,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(err or f"file dialog exited with code {proc.returncode}")
    picked = proc.stdout.decode("utf-8", errors="replace").strip()
    return picked or None


class DesktopLifecycle:
    """Tracks browser app window heartbeats so --desktop exits cleanly when the window closes."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled
        self._lock = threading.Lock()
        self.started_at = time.monotonic()
        self.connected = False
        self.last_seen = time.monotonic()
        self.goodbye_at: float | None = None

    def touch(self) -> None:
        with self._lock:
            self.connected = True
            self.last_seen = time.monotonic()
            self.goodbye_at = None

    def mark_goodbye(self) -> None:
        with self._lock:
            self.goodbye_at = time.monotonic()

    def should_exit(self) -> bool:
        if not self.enabled:
            return False
        now = time.monotonic()
        with self._lock:
            if self.goodbye_at is not None and (now - self.goodbye_at) >= 2.2:
                return True
            # Heartbeat timeouts must NOT kill the backend while its window is
            # still open.  Chrome throttles background timers to roughly once
            # a minute when the app window is occluded/minimized, and a large
            # frame-decode burst can also delay the JS event loop for >12 s.
            # Either case used to orphan the live window with a dead server:
            # polling and "Open .clip" then stopped responding.  Only the
            # page's explicit beforeunload goodbye is proof that it closed.
            # The periodic heartbeat still updates connected/last_seen for
            # diagnostics; they are intentionally not an exit timer.
        return False


def _desktop_browser_candidates() -> list[tuple[str, Path]]:
    """Return installed browser executables for the desktop shell, best first.

    On this workstation Edge's browser process crashes when started in app mode
    from the non-elevated desktop launcher (even with its own user-data-dir).
    Chrome uses the same Chromium engine but is stable in this configuration, so
    prefer Chrome and retain Edge as a fallback for machines without Chrome.
    """
    candidates: list[tuple[str, Path]] = []
    seen: set[str] = set()

    def add(name: str, exe: Path | None) -> None:
        if exe is None:
            return
        key = str(exe).casefold()
        if key not in seen and exe.is_file():
            seen.add(key)
            candidates.append((name, exe))

    if os.name == "nt":
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        local_app = os.environ.get("LOCALAPPDATA", "")

        add("chrome", Path(local_app) / "Google" / "Chrome" / "Application" / "chrome.exe" if local_app else None)
        add("chrome", Path(pf) / "Google" / "Chrome" / "Application" / "chrome.exe")
        add("chrome", Path(pf86) / "Google" / "Chrome" / "Application" / "chrome.exe")
        add("edge", Path(pf86) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
        add("edge", Path(pf) / "Microsoft" / "Edge" / "Application" / "msedge.exe")

    for name in ("google-chrome", "chrome", "chromium", "microsoft-edge", "msedge"):
        found = shutil.which(name)
        if found:
            add(name, Path(found))

    return candidates


def _launch_desktop_window(
    url: str,
    profile_dir: Path | None = None,
    runtime_tmp: Path | None = None,
) -> str | None:
    """Launch a clean Chromium app window with an isolated, workspace-local profile.

    Chrome is preferred (see ``_desktop_browser_candidates``).  Each browser gets
    its own profile directory so a failed/old Edge profile can never poison the
    working Chrome profile.  Browser TEMP/TMP also stays under ``out`` instead of
    the user's %TEMP%.  Returns the browser kind that was launched, or ``None``
    when only the system default-browser fallback was available.
    """
    extra_flags = [
        f"--app={url}",
        "--window-size=1280,820",
        "--no-first-run",
        "--disable-fre",
        "--no-default-browser-check",
        "--disable-background-mode",
    ]
    if os.name == "nt":
        # On this workstation the Chromium sandbox fails to initialise when the
        # browser is spawned from pythonw (the browser exits immediately with
        # STATUS_BREAKPOINT and leaves a tiny Crashpad dump).  This window is a
        # dedicated, isolated-profile shell that only loads the loopback-only
        # previewer, so disable the incompatible sandbox to keep it launchable.
        # ``--test-type`` suppresses Chrome's unsupported-flag warning infobar,
        # leaving the same clean, toolbar-free app viewport as normal mode.
        extra_flags.extend(["--no-sandbox", "--test-type"])
    env = os.environ.copy()
    if runtime_tmp is not None:
        runtime_tmp.mkdir(parents=True, exist_ok=True)
        env["TEMP"] = str(runtime_tmp)
        env["TMP"] = str(runtime_tmp)

    for kind, exe in _desktop_browser_candidates():
        args = [str(exe), *extra_flags]
        if profile_dir is not None:
            browser_profile = profile_dir / kind
            browser_profile.mkdir(parents=True, exist_ok=True)
            args.append(f"--user-data-dir={browser_profile}")
        try:
            subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                creationflags=_NO_WINDOW,
            )
            return kind
        except OSError:
            pass

    webbrowser.open(url)
    return None


def make_handler(
    manager: PreviewManager,
    ui_html_path: Path,
    lifecycle: DesktopLifecycle | None = None,
) -> type[BaseHTTPRequestHandler]:
    class PreviewHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            # Keep terminal clean unless debugging
            pass

        def _send_json(self, payload: dict[str, Any], code: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            if lifecycle is not None and path in ("/", "/index.html", "/api/status"):
                lifecycle.touch()

            if path in ("/", "/index.html"):
                try:
                    html = ui_html_path.read_bytes()
                except OSError as exc:
                    self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(html)
                return

            support_assets = {
                "/support/wechat-reward.png": ("wechat-reward.png", "image/png"),
                "/support/alipay-reward.jpg": ("alipay-reward.jpg", "image/jpeg"),
            }
            if path in support_assets:
                filename, content_type = support_assets[path]
                asset = Path(__file__).resolve().parents[2] / "docs" / "assets" / "support" / filename
                try:
                    data = asset.read_bytes()
                except OSError:
                    self.send_error(HTTPStatus.NOT_FOUND, "Support image not found")
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=3600")
                self.end_headers()
                self.wfile.write(data)
                return

            if path == "/api/status":
                self._send_json({"ok": True, **manager.get_status()})
                return

            if path == "/api/export-log":
                report = manager.build_diagnostic_report().encode("utf-8")
                ts_name = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Disposition", f'attachment; filename="wai-preview-log-{ts_name}.txt"')
                self.send_header("Content-Length", str(len(report)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(report)
                return

            if path.startswith("/frames/"):
                parts = path[len("/frames/") :].split("/")
                if len(parts) == 2:
                    cache_key = unquote(parts[0])
                    filename = unquote(parts[1])
                    fpath = manager.resolve_frame_path(cache_key, filename)
                    if fpath is not None:
                        data = fpath.read_bytes()
                        self.send_response(HTTPStatus.OK)
                        self.send_header("Content-Type", "image/png")
                        self.send_header("Content-Length", str(len(data)))
                        self.send_header("Cache-Control", "public, max-age=3600")
                        self.end_headers()
                        self.wfile.write(data)
                        return
                self.send_error(HTTPStatus.NOT_FOUND, "Frame not found")
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Not found")

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            # Streaming raw binary upload for dropped .clip files (no JSON parse, bounded chunks)
            if path == "/api/open-dropped":
                try:
                    qs = parse_qs(parsed.query)
                    raw_name = self.headers.get("X-Clip-Filename") or (qs.get("name", [""])[0])
                    raw_name = unquote(raw_name)
                    safe_name = _sanitize_drop_filename(raw_name)
                    length_hdr = self.headers.get("Content-Length")
                    if length_hdr is None:
                        self._send_json({"ok": False, "error": "缺少文件大小信息（Content-Length）"}, HTTPStatus.BAD_REQUEST)
                        return
                    content_len = int(length_hdr)
                    if content_len <= 0:
                        self._send_json({"ok": False, "error": "拖入的 .clip 文件为空"}, HTTPStatus.OK)
                        return
                    if content_len > MAX_DROP_UPLOAD_BYTES:
                        self._send_json({"ok": False, "error": "拖入的 .clip 文件超过大小上限（1 GB），请直接通过路径或「打开 .clip」打开原文件"}, HTTPStatus.OK)
                        return

                    dest = manager.drop_root / f"{uuid.uuid4().hex[:10]}_{safe_name}"
                    remaining = content_len
                    chunk_size = 256 * 1024
                    try:
                        with open(dest, "wb") as out_f:
                            while remaining > 0:
                                chunk = self.rfile.read(min(chunk_size, remaining))
                                if not chunk:
                                    break
                                out_f.write(chunk)
                                remaining -= len(chunk)
                        if remaining != 0:
                            dest.unlink(missing_ok=True)
                            self._send_json({"ok": False, "error": "拖入文件传输不完整，请重试"}, HTTPStatus.OK)
                            return
                        st = manager.open_clip(
                            str(dest),
                            reason="拖入打开（临时副本）",
                            is_drop_copy=True,
                            display_name=safe_name,
                        )
                        manager.prune_drop_copies(keep_path=dest)
                        _diag_log("drop_copy", f"imported local copy name={safe_name} bytes={content_len}")
                        self._send_json({"ok": True, "imported_copy": True, **st})
                        return
                    except Exception:
                        try:
                            dest.unlink(missing_ok=True)
                        except OSError:
                            pass
                        raise
                except (ValueError, FileNotFoundError, OSError, CspaeError) as exc:
                    self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.OK)
                    return
                except Exception as exc:
                    _diag_log("http_error", f"POST /api/open-dropped -> {type(exc).__name__}: {exc}")
                    self._send_json({"ok": False, "error": f"服务异常：{exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)
                    return

            try:
                body = self._read_json_body()
            except Exception as exc:
                self._send_json({"ok": False, "error": f"无效请求体：{exc}"}, HTTPStatus.BAD_REQUEST)
                return

            try:
                if path == "/api/pick-file":
                    init_dir = (
                        manager.clip_path.parent
                        if manager.clip_path and manager.clip_path.parent.is_dir()
                        else manager.bridge_root / "work" / "fixtures"
                    )
                    try:
                        picked = _pick_clip_file_dialog(init_dir)
                    except Exception as exc:
                        _diag_log("pick_file_error", f"{type(exc).__name__}: {exc}")
                        self._send_json(
                            {"ok": False, "error": f"无法打开系统文件框（可直接粘贴路径）：{exc}"},
                            HTTPStatus.OK,
                        )
                        return
                    if not picked:
                        self._send_json({"ok": True, "cancelled": True})
                        return
                    st = manager.open_clip(picked, reason="打开文件")
                    self._send_json({"ok": True, "cancelled": False, **st})
                    return

                if path == "/api/open":
                    st = manager.open_clip(
                        str(body.get("path") or ""),
                        timeline_id=body.get("timeline_id"),
                        camera=body.get("camera"),
                        from_frame=body.get("from_frame"),
                        to_frame=body.get("to_frame"),
                        clarity=body.get("clarity"),
                        reason=str(body.get("reason") or "打开文件"),
                    )
                    self._send_json({"ok": True, **st})
                    return

                if path == "/api/match-dropped":
                    res = manager.match_dropped_file(
                        str(body.get("name") or ""),
                        body.get("size"),
                        body.get("last_modified_ms"),
                    )
                    self._send_json({"ok": True, **res})
                    return

                if path == "/api/render":
                    st = manager.rerender(
                        timeline_id=body.get("timeline_id"),
                        camera=body.get("camera"),
                        from_frame=body.get("from_frame"),
                        to_frame=body.get("to_frame"),
                        clarity=body.get("clarity"),
                        force=bool(body.get("force", False)),
                        reason=str(body.get("reason") or "更新预览参数"),
                    )
                    self._send_json({"ok": True, **st})
                    return

                if path == "/api/clarity":
                    st = manager.set_clarity(
                        str(body.get("clarity") or "auto"),
                        reason=body.get("reason"),
                    )
                    self._send_json({"ok": True, **st})
                    return

                if path == "/api/export-log":
                    _diag_log("export_log", f"user exported diagnostic log (lang={body.get('lang', '')})")
                    info = manager.export_diagnostic_log(client_info=body)
                    self._send_json({"ok": True, **info})
                    return

                if path == "/api/open-log-folder":
                    info = manager.open_log_folder()
                    self._send_json({"ok": True, **info})
                    return

                if path == "/api/watch":
                    st = manager.set_auto_watch(bool(body.get("enabled", True)))
                    self._send_json({"ok": True, **st})
                    return

                if path == "/api/heartbeat":
                    if lifecycle is not None:
                        lifecycle.touch()
                    self._send_json({"ok": True})
                    return

                if path == "/api/goodbye":
                    if lifecycle is not None:
                        lifecycle.mark_goodbye()
                    self._send_json({"ok": True})
                    return

                self.send_error(HTTPStatus.NOT_FOUND, "Unknown endpoint")
            except (ValueError, FileNotFoundError, OSError, CspaeError) as exc:
                self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.OK)
            except Exception as exc:
                _diag_log("http_error", f"POST {path} -> {type(exc).__name__}: {exc}")
                self._send_json({"ok": False, "error": f"服务异常：{exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    return PreviewHandler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CSP Live GPU Previewer")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default 8765)")
    parser.add_argument("--clip", default="", help="Optional .clip file to open immediately")
    parser.add_argument("--open-browser", action="store_true", help="Open browser automatically")
    parser.add_argument("--desktop", action="store_true", help="Run as standalone desktop app window and exit on window close")
    args = parser.parse_args(argv)

    bridge_root = Path(__file__).resolve().parents[2]
    ui_html = Path(__file__).resolve().parent / "ui.html"
    manager = PreviewManager(bridge_root)
    lifecycle = DesktopLifecycle(enabled=bool(args.desktop))

    if args.clip:
        try:
            manager.open_clip(args.clip, reason="启动加载")
        except Exception as exc:
            if sys.stderr is not None:
                print(f"[警告] 初始文件打开失败：{exc}", file=sys.stderr)

    handler_cls = make_handler(manager, ui_html, lifecycle=lifecycle)
    # Try preferred port, fall back to ephemeral port if busy
    try:
        httpd = ThreadingHTTPServer((args.host, args.port), handler_cls)
    except OSError:
        httpd = ThreadingHTTPServer((args.host, 0), handler_cls)

    actual_port = httpd.server_address[1]
    url = f"http://{args.host}:{actual_port}/"
    if not args.desktop and sys.stdout is not None:
        print(f"CSP 流畅预览器已启动：{url}")
        print("提示：在 CSP 中按 Ctrl+S 保存后，预览器会自动刷新；按 Ctrl+C 可停止服务。")

    if args.desktop:
        profile_dir = manager.bridge_root / "out" / "preview-app-profile"
        runtime_tmp = manager.bridge_root / "out" / "preview-app-runtime"
        threading.Timer(0.25, lambda: _launch_desktop_window(url, profile_dir, runtime_tmp)).start()

        def _desktop_watchdog() -> None:
            while not manager._stop_event.wait(0.8):
                if lifecycle.should_exit():
                    httpd.shutdown()
                    return

        threading.Thread(target=_desktop_watchdog, name="desktop-watchdog", daemon=True).start()
    elif args.open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        if not args.desktop and sys.stdout is not None:
            print("\n正在关闭预览器…")
    finally:
        manager.shutdown()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
