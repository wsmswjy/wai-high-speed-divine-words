"""Adapters for external tools: cspf, csp-keyprobe, and clipparse."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from .core import CspaeError, decode_json_bytes

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ToolAdapters:
    """Wraps cspf.exe, csp-keyprobe.exe, and optional clipparse validation.

    Separated into a class so unit tests can inject deterministic mocks on Linux
    without requiring the Windows binaries.
    """

    def __init__(self, bridge_root: Path):
        self.bridge_root = bridge_root
        self._cspf: Path | None = None
        self._probe: Path | None = None

    def find_cspf(self) -> Path:
        if self._cspf is not None:
            return self._cspf
        hits = sorted((self.bridge_root / "tools").glob("cspf-*/*/cspf.exe")) + sorted(
            (self.bridge_root / "tools").glob("cspf-*/*/cspf")
        )
        if not hits:
            raise CspaeError(
                3,
                "SOURCE_INVALID",
                "cspf executable not found under tools/cspf-*/",
                [str(self.bridge_root / "tools")],
            )
        self._cspf = hits[0]
        return self._cspf

    def find_probe(self) -> Path:
        if self._probe is not None:
            return self._probe
        candidates = [
            self.bridge_root / "work" / "rust" / "csp-keyprobe" / "target" / "release" / "csp-keyprobe.exe",
            self.bridge_root / "work" / "rust" / "csp-keyprobe" / "target" / "release" / "csp-keyprobe",
        ]
        for cand in candidates:
            if cand.is_file():
                self._probe = cand
                return cand
        raise CspaeError(
            9,
            "INTERNAL_ERROR",
            "csp-keyprobe executable not found under work/rust/csp-keyprobe/target/release/",
            [str(candidates[0])],
        )

    def _run_json(self, cmd: list[str], label: str) -> dict[str, Any]:
        try:
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
                creationflags=_NO_WINDOW,
            )
        except OSError as exc:
            raise CspaeError(3, "SOURCE_INVALID", f"{label} could not run: {exc}", cmd)
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise CspaeError(3, "SOURCE_INVALID", f"{label} failed (exit {proc.returncode})", [err] if err else [])
        try:
            data = decode_json_bytes(proc.stdout)
        except Exception as exc:
            raise CspaeError(3, "SOURCE_INVALID", f"{label} returned invalid JSON: {exc}")
        if not isinstance(data, dict):
            raise CspaeError(3, "SOURCE_INVALID", f"{label} returned non-object JSON")
        return data

    def _run_json_allow_null(self, cmd: list[str], label: str) -> dict[str, Any] | None:
        try:
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
                creationflags=_NO_WINDOW,
            )
        except OSError as exc:
            raise CspaeError(3, "SOURCE_INVALID", f"{label} could not run: {exc}", cmd)
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise CspaeError(3, "SOURCE_INVALID", f"{label} failed (exit {proc.returncode})", [err] if err else [])
        try:
            data = decode_json_bytes(proc.stdout)
        except Exception as exc:
            raise CspaeError(3, "SOURCE_INVALID", f"{label} returned invalid JSON: {exc}")
        if data is None:
            return None
        if not isinstance(data, dict):
            raise CspaeError(3, "SOURCE_INVALID", f"{label} returned non-object JSON")
        return data

    def cspf_anim(self, clip_path: Path) -> dict[str, Any]:
        cspf = self.find_cspf()
        data = self._run_json_allow_null([str(cspf), "anim", str(clip_path)], "cspf anim")
        if data is None:
            raise CspaeError(3, "SOURCE_INVALID", "clip has no timelines", ["no timeline"])
        return data

    def cspf_inspect(self, clip_path: Path) -> tuple[dict[int, dict[str, Any]], dict[str, Any]]:
        cspf = self.find_cspf()
        data = self._run_json([str(cspf), "inspect", str(clip_path)], "cspf inspect")
        layers = {int(layer["id"]): layer for layer in data.get("layers", [])}
        return layers, data["canvas"]

    def cspf_check(self, clip_path: Path) -> tuple[bool, str]:
        cspf = self.find_cspf()
        try:
            proc = subprocess.run(
                [str(cspf), "check", str(clip_path)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
                creationflags=_NO_WINDOW,
            )
        except OSError as exc:
            return False, f"cspf check could not run: {exc}"
        if proc.returncode != 0:
            return False, proc.stderr.decode("utf-8", errors="replace").strip() or f"exit {proc.returncode}"
        try:
            data = decode_json_bytes(proc.stdout)
        except Exception as exc:
            return False, f"invalid JSON from cspf check: {exc}"
        ok = bool(data.get("ok"))
        errors = data.get("report", {}).get("errors", [])
        if ok and not errors:
            return True, "ok"
        return False, f"ok={ok}, errors={errors!r}"

    def clipparse_validate(self, clip_path: Path) -> tuple[bool | None, str]:
        """Return (True/False, detail), or (None, reason) if clipparse isn't installed."""
        try:
            import clipparse  # type: ignore
        except ImportError:
            return None, "clipparse not installed in current Python environment"
        try:
            issues = clipparse.validate(str(clip_path))
        except Exception as exc:
            return False, f"clipparse exception: {exc}"
        if not issues:
            return True, "[]"
        return False, f"{issues!r}"

    def probe_replace_key(
        self,
        in_path: Path,
        out_path: Path,
        track_id: int,
        curve_kind: str,
        axis: str | None,
        key_index: int,
        motion_tick: float,
        value_f32: float,
    ) -> None:
        probe = self.find_probe()
        axis_arg = "-" if axis is None else str(axis)
        # Format float precisely for CLI parsing in Rust
        tick_arg = f"{motion_tick:.9g}"
        val_arg = f"{value_f32:.9g}"
        cmd = [
            str(probe),
            "replace-key",
            str(in_path),
            str(out_path),
            str(track_id),
            curve_kind,
            axis_arg,
            str(key_index),
            tick_arg,
            val_arg,
        ]
        try:
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
                creationflags=_NO_WINDOW,
            )
        except OSError as exc:
            raise CspaeError(9, "INTERNAL_ERROR", f"csp-keyprobe could not run: {exc}", cmd)
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise CspaeError(
                8,
                "VERIFY_FAILED",
                f"csp-keyprobe replace-key failed (exit {proc.returncode})",
                [err] if err else [],
            )

    def probe_inspect_ok(self, clip_path: Path) -> tuple[bool, str]:
        try:
            probe = self.find_probe()
        except CspaeError as exc:
            return False, exc.message
        try:
            proc = subprocess.run(
                [str(probe), "inspect", str(clip_path), "--keys", "1"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
                creationflags=_NO_WINDOW,
            )
        except OSError as exc:
            return False, f"csp-keyprobe inspect could not run: {exc}"
        if proc.returncode == 0:
            return True, "ok"
        return False, proc.stderr.decode("utf-8", errors="replace").strip() or f"exit {proc.returncode}"
