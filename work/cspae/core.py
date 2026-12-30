"""Core helpers: hashing, safe file install, snapshot building, baseline diff."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import struct
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0"
DOCUMENT_TYPE = "csp-animation-snapshot"
EXPORTER_PRODUCER = {
    "name": "csp-ae-bridge",
    "version": "0.1.0",
    "component": "exporter",
}

TRACK_KIND_BY_CODE = {
    1000: "folder",
    2000: "cels",
    2001: "keyframe_layer",
    2003: "paper",
    2005: "camera_2d",
    4000: "play_time",
    4001: "audio",
}

CSPF_KIND_TO_CODE = {
    "Cels": 2000,
    "Keyframes": 2001,
    "Paper": 2003,
    "Camera": 2005,
}

UNIT_BY_CHANNEL = {
    "camera.position.x": "canvas_px",
    "camera.position.y": "canvas_px",
    "camera.center.x": "canvas_px",
    "camera.center.y": "canvas_px",
    "camera.scale": "percent",
    "camera.rotation": "degrees",
    "camera.opacity": "percent",
    "layer.position.x": "canvas_px",
    "layer.position.y": "canvas_px",
    "layer.center.x": "canvas_px",
    "layer.center.y": "canvas_px",
    "layer.scale.x": "percent",
    "layer.scale.y": "percent",
    "layer.rotation": "degrees",
    "layer.opacity": "percent",
    "cels.name": "cel_index",
}

CHANNEL_BY_CURVE = {
    ("camera_2d", "ImagePosition", "X"): "camera.position.x",
    ("camera_2d", "ImagePosition", "Y"): "camera.position.y",
    ("camera_2d", "ImageCenter", "X"): "camera.center.x",
    ("camera_2d", "ImageCenter", "Y"): "camera.center.y",
    ("camera_2d", "ImageScale", None): "camera.scale",
    ("camera_2d", "ImageRotation", None): "camera.rotation",
    ("camera_2d", "Opacity", None): "camera.opacity",
    ("keyframe_layer", "ImagePosition", "X"): "layer.position.x",
    ("keyframe_layer", "ImagePosition", "Y"): "layer.position.y",
    ("keyframe_layer", "ImageCenter", "X"): "layer.center.x",
    ("keyframe_layer", "ImageCenter", "Y"): "layer.center.y",
    ("keyframe_layer", "ImageAspectScale", "X"): "layer.scale.x",
    ("keyframe_layer", "ImageAspectScale", "Y"): "layer.scale.y",
    ("keyframe_layer", "ImageRotation", None): "layer.rotation",
    ("keyframe_layer", "Opacity", None): "layer.opacity",
    ("cels", "ImageCelName", None): "cels.name",
}


class CspaeError(Exception):
    """Structured error carrying CLI exit code and machine-readable code."""

    def __init__(self, exit_code: int, code: str, message: str, details: list[str] | None = None):
        super().__init__(message)
        self.exit_code = exit_code
        self.code = code
        self.message = message
        self.details = details or []


def decode_json_bytes(raw: bytes) -> Any:
    """Decode cspf stdout/file bytes (handles UTF-16LE/BE BOM on Windows and UTF-8)."""
    if raw[:2] == b"\xff\xfe":
        text = raw[2:].decode("utf-16-le")
    elif raw[:2] == b"\xfe\xff":
        text = raw[2:].decode("utf-16-be")
    else:
        text = raw.decode("utf-8-sig")
    return json.loads(text)


def sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    total = 0
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            total += len(chunk)
    return digest.hexdigest(), total


def canonical_json_bytes(data: Any) -> bytes:
    """Deterministic UTF-8 without BOM, LF line endings."""
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    return text.encode("utf-8")


def f32_round(value: float) -> float:
    """Round Python float (f64) to IEEE-754 binary32 round-to-nearest-even."""
    return struct.unpack("<f", struct.pack("<f", float(value)))[0]


def normalize_uuid(value: str | None) -> str | None:
    if value is None:
        return None
    return value.replace("-", "").lower()


def check_output_path_available(out_path: Path, source_path: Path | None = None) -> None:
    """Ensure --out does not exist, is not the source file, and parent dir exists & is writable."""
    parent = out_path.parent
    if not parent.exists() or not parent.is_dir():
        raise CspaeError(
            7,
            "OUTPUT_CONFLICT",
            f"output parent directory does not exist: {parent}",
            [str(parent)],
        )
    if not os.access(parent, os.W_OK):
        raise CspaeError(
            7,
            "OUTPUT_CONFLICT",
            f"output parent directory is not writable: {parent}",
            [str(parent)],
        )
    # Check symlink target or existing file without following away conflict
    if out_path.exists() or out_path.is_symlink():
        raise CspaeError(
            7,
            "OUTPUT_CONFLICT",
            f"output path already exists (refusing to overwrite): {out_path}",
            [str(out_path)],
        )
    if source_path is not None and source_path.exists():
        try:
            if out_path.resolve(strict=False) == source_path.resolve(strict=True):
                raise CspaeError(
                    7,
                    "OUTPUT_CONFLICT",
                    f"output path must not be the same as source: {out_path}",
                    [str(out_path)],
                )
        except OSError:
            pass


def make_temp_path(parent: Path, suffix: str = ".clip") -> Path:
    token = secrets.token_hex(6)
    return parent / f".cspae-tmp-{os.getpid()}-{token}{suffix}"


def write_bytes_exclusive_atomic(out_path: Path, data: bytes) -> None:
    """Write via same-dir staging file, fsync, and install without overwriting."""
    tmp = make_temp_path(out_path.parent, suffix=out_path.suffix or ".tmp")
    created_final = False
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        install_no_overwrite(tmp, out_path)
        created_final = True
    except FileExistsError:
        raise CspaeError(
            7,
            "OUTPUT_CONFLICT",
            f"output path was created concurrently (refusing to overwrite): {out_path}",
            [str(out_path)],
        )
    except CspaeError:
        raise
    except Exception as exc:
        if created_final:
            _safe_unlink(out_path)
        raise CspaeError(9, "INTERNAL_ERROR", f"failed writing output: {exc}", [str(out_path)])
    finally:
        _safe_unlink(tmp)


def install_no_overwrite(stage_path: Path, out_path: Path) -> None:
    """Install stage_path to out_path without ever overwriting an existing file."""
    try:
        os.link(stage_path, out_path)
    except FileExistsError:
        raise CspaeError(
            7,
            "OUTPUT_CONFLICT",
            f"output path already exists (refusing to overwrite): {out_path}",
            [str(out_path)],
        )
    except OSError:
        # Fallback if filesystem doesn't support hardlinks: exclusive copy
        if out_path.exists() or out_path.is_symlink():
            raise CspaeError(
                7,
                "OUTPUT_CONFLICT",
                f"output path already exists (refusing to overwrite): {out_path}",
                [str(out_path)],
            )
        fd = os.open(str(out_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        try:
            with os.fdopen(fd, "wb") as dst, stage_path.open("rb") as src:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    dst.write(chunk)
                dst.flush()
                os.fsync(dst.fileno())
        except BaseException:
            _safe_unlink(out_path)
            raise


def _safe_unlink(path: Path) -> None:
    try:
        if path.exists() or path.is_symlink():
            path.unlink()
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Snapshot building (mirrors work/schema/build_example.py)
# ---------------------------------------------------------------------------


def normalize_interp(value: Any) -> tuple[str, str | None]:
    if value is None:
        return "smooth", None
    if isinstance(value, str):
        raw = value
    elif isinstance(value, dict) and "Other" in value:
        raw = str(value["Other"])
    else:
        return "unknown", json.dumps(value, ensure_ascii=False)
    mapping = {"Constant": "constant", "Smooth": "smooth", "Default": "smooth", "Linear": "linear"}
    return mapping.get(raw, "unknown"), raw


def motion_tick_to_frame(tick: float, clip: dict[str, list[float]], fps: float) -> float:
    ts, te = clip["time_ticks"]
    ms, me = clip["motion_ticks"]
    if me == ms:
        timeline_tick = ts
    else:
        timeline_tick = ts + (tick - ms) * (te - ts) / (me - ms)
    return timeline_tick * fps / 60.0


def layer_kind_from_inspect(layer: dict[str, Any]) -> str:
    if layer.get("kind") == "folder" and int(layer.get("type", 0)) & 512:
        return "camera_2d"
    return layer.get("kind", "other")


def channel_status(
    track_kind: str, layer_kind: str, channel: str, keys: list[dict[str, Any]], policy: dict[str, Any]
) -> tuple[str, str]:
    if track_kind in policy["rejected_track_kinds"]:
        return "rejected", "unknown_track_kind"
    if track_kind in policy["read_only_track_kinds"]:
        if channel in policy["read_only_channels"].get(track_kind, []):
            return "read_only", "channel_read_only"
        return "read_only", "track_kind_not_writable"
    if layer_kind in policy["rejected_csp_layer_kinds"]:
        return "rejected", "layer_kind_rejected"
    if layer_kind not in policy["allowed_layer_kinds"].get(track_kind, []):
        return "read_only", "layer_kind_not_writable"
    if channel in policy["read_only_channels"].get(track_kind, []):
        return "read_only", "channel_read_only"
    if channel not in policy["allowed_channels"].get(track_kind, []):
        return "read_only", "channel_not_whitelisted"
    for key in keys:
        if key["interpolation"] == "unknown":
            return "read_only", "keys_unsupported_shape"
        if key["tag"] is not None:
            return "read_only", "keys_unsupported_shape"
        if key.get("revise_constant") is not None:
            return "read_only", "keys_unsupported_shape"
        if abs(key["left_slope"]) > 1e-12 or abs(key["right_slope"]) > 1e-12:
            return "read_only", "keys_unsupported_shape"
    return "allowed", "writable_2d_transform"


def track_status(
    track_kind: str, layer_kind: str, channels: list[dict[str, Any]], policy: dict[str, Any]
) -> tuple[str, str]:
    if track_kind in policy["rejected_track_kinds"]:
        return "rejected", "unknown_track_kind"
    if track_kind in policy["read_only_track_kinds"]:
        return "read_only", "track_kind_not_writable"
    if layer_kind in policy["rejected_csp_layer_kinds"]:
        return "rejected", "layer_kind_rejected"
    if layer_kind not in policy["allowed_layer_kinds"].get(track_kind, []):
        return "read_only", "layer_kind_not_writable"
    if not channels:
        return "read_only", "no_keyed_channels"
    if any(ch["editability"] == "allowed" for ch in channels):
        return "allowed", "writable_2d_transform"
    return "read_only", "no_allowed_channels"


def layer_status(
    layer_kind: str, tracks: list[dict[str, Any]], policy: dict[str, Any]
) -> tuple[str, str]:
    if layer_kind in policy["rejected_csp_layer_kinds"]:
        return "rejected", "layer_kind_rejected"
    if any(t["editability"] == "allowed" for t in tracks):
        return "allowed", "writable_2d_transform"
    if any(t["editability"] == "rejected" for t in tracks):
        return "rejected", "track_rejected"
    allowed_kinds = {k for kinds in policy["allowed_layer_kinds"].values() for k in kinds}
    if layer_kind in allowed_kinds:
        return "read_only", "no_writable_channels"
    return "read_only", "layer_kind_not_writable"


def _append_unsupported_for_track(
    entries: list[dict[str, Any]], index: int, track: dict[str, Any]
) -> None:
    if track["editability"] != "allowed":
        kind_name = track["track_kind"]["name"]
        if track["editability"] == "rejected":
            code = "track.rejected.layer_kind" if track["editability_reason"] == "layer_kind_rejected" else "track.rejected.unknown_kind"
            severity, handling = "warning", "rejected"
        elif kind_name == "paper":
            code, severity, handling = "track.read_only.paper", "info", "read_only"
        elif kind_name == "cels":
            code, severity, handling = "track.read_only.cels", "info", "read_only"
        elif kind_name == "folder":
            code, severity, handling = "track.read_only.folder", "info", "read_only"
        elif track["editability_reason"] == "no_keyed_channels":
            code, severity, handling = "track.read_only.no_curves", "info", "read_only"
        else:
            code, severity, handling = "track.read_only.policy", "info", "read_only"
        entries.append({
            "code": code,
            "severity": severity,
            "handling": handling,
            "scope": {"track_index": index, "layer_uuid": track["layer_uuid"]},
            "message": f"track kind {track['track_kind']['code']} ({kind_name}) is {track['editability']}: {track['editability_reason']}",
        })
    for ch in track["channels"]:
        if ch["editability"] == "allowed":
            continue
        if ch["editability"] == "rejected":
            code, severity, handling = "channel.rejected.track", "warning", "rejected"
        elif ch["channel"] == "cels.name":
            code, severity, handling = "channel.read_only.cel_name", "info", "read_only"
        elif ch["channel"].endswith(".opacity"):
            code, severity, handling = "channel.read_only.opacity", "info", "read_only"
        elif ch["editability_reason"] == "keys_unsupported_shape":
            code, severity, handling = "channel.read_only.unsupported_shape", "info", "read_only"
        elif ch["editability_reason"] == "channel_read_only":
            code, severity, handling = "channel.read_only.whitelisted_ro", "info", "read_only"
        else:
            code, severity, handling = "channel.read_only.unknown_curve", "info", "read_only"
        entries.append({
            "code": code,
            "severity": severity,
            "handling": handling,
            "scope": {
                "track_index": index,
                "layer_uuid": track["layer_uuid"],
                "channel": ch["channel"],
            },
            "message": f"channel {ch['channel']} is {ch['editability']}: {ch['editability_reason']}",
        })


def select_timeline(
    timelines: list[dict[str, Any]], selector: str | None, *, require_single: bool = True
) -> dict[str, Any]:
    if not timelines:
        raise CspaeError(3, "SOURCE_INVALID", "clip has no timelines", ["no timeline"])
    if selector is None:
        if len(timelines) == 1:
            return timelines[0]
        if require_single:
            raise CspaeError(
                2,
                "USAGE",
                f"clip has {len(timelines)} timelines; specify --timeline ID",
                ["multiple timelines; use --timeline"],
            )
        return timelines[0]
    norm = normalize_uuid(selector)
    matches = []
    for tl in timelines:
        tl_uuid = normalize_uuid(tl.get("uuid"))
        if tl_uuid is not None and tl_uuid == norm:
            matches.append(tl)
        elif selector.isdigit() and int(tl["main_id"]) == int(selector):
            matches.append(tl)
    if len(matches) == 1:
        return matches[0]
    if len(matches) == 0:
        raise CspaeError(2, "USAGE", f"timeline selector {selector!r} did not match any timeline", [selector])
    raise CspaeError(2, "USAGE", f"timeline selector {selector!r} is ambiguous", [selector])


def match_timeline_for_snapshot(timelines: list[dict[str, Any]], snap_tl: dict[str, Any]) -> dict[str, Any]:
    if not timelines:
        raise CspaeError(3, "SOURCE_INVALID", "source clip has no timelines", ["no timeline"])
    want_uuid = normalize_uuid(snap_tl.get("uuid"))
    if want_uuid is not None:
        matches = [t for t in timelines if normalize_uuid(t.get("uuid")) == want_uuid]
        if len(matches) == 1:
            return matches[0]
        raise CspaeError(
            5,
            "POLICY_VIOLATION",
            f"snapshot timeline uuid {want_uuid!r} not uniquely found in source clip",
            ["$.timeline.uuid"],
        )
    matches = [
        t
        for t in timelines
        if int(t["main_id"]) == int(snap_tl["main_id"])
        and float(t["frame_rate"]) == float(snap_tl["fps"])
        and float(t["start_frame"]) == float(snap_tl["start_frame"])
        and float(t["end_frame"]) == float(snap_tl["end_frame"])
    ]
    if len(matches) == 1:
        return matches[0]
    raise CspaeError(
        5,
        "POLICY_VIOLATION",
        "snapshot timeline could not be uniquely matched in source clip",
        ["$.timeline"],
    )


def build_snapshot_from_cspf(
    anim: dict[str, Any],
    inspected_layers: dict[int, dict[str, Any]],
    canvas: dict[str, Any],
    clip_path: Path,
    clip_sha: str,
    clip_bytes: int,
    policy: dict[str, Any],
    timeline: dict[str, Any],
    producer: dict[str, str] | None = None,
) -> dict[str, Any]:
    fps = float(timeline["frame_rate"])
    tracks_out: list[dict[str, Any]] = []
    unknown_curves_by_track: dict[int, list[tuple[Any, Any, int]]] = {}
    target_layer_ids: list[int] = []

    for track in timeline["tracks"]:
        track_index = len(tracks_out)
        layer_id = track.get("layer_id")
        if layer_id is None or layer_id not in inspected_layers:
            raise CspaeError(
                3,
                "SOURCE_INVALID",
                f"track {track.get('main_id')} has unresolved layer_id {layer_id!r}",
            )
        if layer_id not in target_layer_ids:
            target_layer_ids.append(layer_id)
        kind = track["kind"]
        code: int | None = None
        if isinstance(kind, str):
            code = CSPF_KIND_TO_CODE.get(kind)
        elif isinstance(kind, dict) and "Other" in kind:
            code = int(kind["Other"])
        if code is None:
            raise CspaeError(3, "SOURCE_INVALID", f"unmapped cspf track kind {kind!r}")
        name = TRACK_KIND_BY_CODE.get(code, "unknown")
        layer = inspected_layers[layer_id]
        layer_kind = layer_kind_from_inspect(layer)
        clip = {
            "time_ticks": [float(track["clip"]["time"][0]), float(track["clip"]["time"][1])],
            "motion_ticks": [float(track["clip"]["motion"][0]), float(track["clip"]["motion"][1])],
        }
        channels: list[dict[str, Any]] = []
        known_channels: set[str] = set()
        for curve in track["clip"].get("curves", []):
            ckind = curve.get("kind")
            axis = curve.get("axis")
            cname = CHANNEL_BY_CURVE.get((name, ckind, axis))
            if cname is None:
                unknown_curves_by_track.setdefault(track_index, []).append(
                    (ckind, axis, len(curve.get("keys", [])))
                )
                continue
            if cname in known_channels:
                continue
            known_channels.add(cname)
            keys: list[dict[str, Any]] = []
            for raw_key in curve["keys"]:
                interp, raw_interp = normalize_interp(raw_key.get("interp"))
                tick = float(raw_key["frame"])
                keys.append({
                    "frame": motion_tick_to_frame(tick, clip, fps),
                    "motion_tick": tick,
                    "value": float(raw_key["value"]),
                    "interpolation": interp,
                    "csp_interp": raw_interp,
                    "left_slope": float(raw_key.get("left_slope", 0.0)),
                    "right_slope": float(raw_key.get("right_slope", 0.0)),
                    "tag": raw_key.get("tag"),
                })
            keys.sort(key=lambda k: k["motion_tick"])
            editability, reason = channel_status(name, layer_kind, cname, keys, policy)
            channels.append({
                "channel": cname,
                "csp_curve_kind": ckind,
                "csp_axis": axis,
                "unit": UNIT_BY_CHANNEL[cname],
                "editability": editability,
                "editability_reason": reason,
                "keys": keys,
            })
        editability, reason = track_status(name, layer_kind, channels, policy)
        tracks_out.append({
            "layer_uuid": normalize_uuid(track["layer_uuid"]),
            "track_kind": {"code": code, "name": name},
            "csp_track_main_id": int(track["main_id"]),
            "csp_track_option_flag": int(track.get("option_flag", 0)),
            "editability": editability,
            "editability_reason": reason,
            "clip": clip,
            "channels": channels,
        })

    layers_out: list[dict[str, Any]] = []
    for layer_id in target_layer_ids:
        layer = inspected_layers[layer_id]
        layer_uuid = normalize_uuid(
            next(t["layer_uuid"] for t in timeline["tracks"] if t["layer_id"] == layer_id)
        )
        kind = layer_kind_from_inspect(layer)
        layer_tracks = [t for t in tracks_out if t["layer_uuid"] == layer_uuid]
        editability, reason = layer_status(kind, layer_tracks, policy)
        layers_out.append({
            "layer_uuid": layer_uuid,
            "name": layer.get("name", ""),
            "kind": kind,
            "layer_type_code": int(layer.get("type", 0)),
            "visible": bool(layer.get("visible", True)),
            "opacity_raw": int(layer.get("opacity", 256)),
            "editability": editability,
            "editability_reason": reason,
        })

    unsupported: list[dict[str, Any]] = []
    for index, track in enumerate(tracks_out):
        _append_unsupported_for_track(unsupported, index, track)
        for ckind, axis, key_count in unknown_curves_by_track.get(index, []):
            unsupported.append({
                "code": "curve.read_only.unknown",
                "severity": "info",
                "handling": "read_only",
                "scope": {"track_index": index, "layer_uuid": track["layer_uuid"], "section": "other"},
                "message": (
                    f"FCurve {ckind!r} axis={axis!r} ({key_count} keys) has no v1 channel mapping; "
                    "it is preserved in the source clip and is not editable"
                ),
            })
    for layer in layers_out:
        if layer["editability"] == "rejected":
            code = "layer.rejected.kind" if layer["editability_reason"] == "layer_kind_rejected" else "layer.rejected.track"
            unsupported.append({
                "code": code,
                "severity": "warning",
                "handling": "rejected",
                "scope": {"layer_uuid": layer["layer_uuid"]},
                "message": f"layer {layer['name']!r} ({layer['kind']}) is rejected: {layer['editability_reason']}",
            })
    if anim.get("onion_skin") is not None:
        unsupported.append({
            "code": "csp.onion_skin.ignored",
            "severity": "info",
            "handling": "ignored",
            "scope": {"section": "onion_skin"},
            "message": "onion-skin display settings are not transferred; they remain in the source clip",
        })
    if any(t["clip"].get("params") for t in timeline["tracks"]):
        unsupported.append({
            "code": "csp.params.ignored",
            "severity": "info",
            "handling": "ignored",
            "scope": {"section": "params"},
            "message": "constant Param values are not transferred and stay read-only in the source clip",
        })
    if any(t.get("value_map") for t in timeline["tracks"]):
        unsupported.append({
            "code": "csp.value_map.ignored",
            "severity": "info",
            "handling": "ignored",
            "scope": {"section": "value_map"},
            "message": "TrackValueMap (current-frame values) is not transferred and stays read-only",
        })
    if timeline.get("labels"):
        unsupported.append({
            "code": "csp.labels.ignored",
            "severity": "info",
            "handling": "ignored",
            "scope": {"section": "labels"},
            "message": "timeline labels are not transferred and stay read-only",
        })

    frame = anim["frame"]
    return {
        "schema_version": SCHEMA_VERSION,
        "document_type": DOCUMENT_TYPE,
        "producer": producer or dict(EXPORTER_PRODUCER),
        "source": {
            "kind": "clip",
            "clip_name": clip_path.name,
            "clip_sha256": clip_sha,
            "clip_bytes": int(clip_bytes),
        },
        "canvas": {
            "width_px": float(canvas["width_px"]),
            "height_px": float(canvas["height_px"]),
            "resolution_dpi": float(canvas["resolution"]),
        },
        "timeline": {
            "main_id": int(timeline["main_id"]),
            "uuid": normalize_uuid(timeline.get("uuid")),
            "name": timeline.get("name", ""),
            "fps": fps,
            "start_frame": float(timeline["start_frame"]),
            "end_frame": float(timeline["end_frame"]),
            "end_frame_exclusive": True,
            "current_frame": float(timeline["current_frame"]),
        },
        "reference_frame": {
            "x": float(frame["x"]),
            "y": float(frame["y"]),
            "width": float(frame["width"]),
            "height": float(frame["height"]),
        },
        "edit_policy": policy,
        "layers": layers_out,
        "tracks": tracks_out,
        "csp_unsupported": unsupported,
    }


def _equal_except(a: Any, b: Any, path: str, violations: list[str], ignore_keys: set[str] | None = None) -> None:
    if type(a) is not type(b):
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
            if float(a) != float(b):
                violations.append(f"{path}: baseline {a!r} != submitted {b!r}")
            return
        violations.append(f"{path}: type mismatch baseline {type(a).__name__} != submitted {type(b).__name__}")
        return
    if isinstance(a, dict):
        keys_a = set(a.keys()) - (ignore_keys or set())
        keys_b = set(b.keys()) - (ignore_keys or set())
        if keys_a != keys_b:
            missing = sorted(keys_a - keys_b)
            extra = sorted(keys_b - keys_a)
            if missing:
                violations.append(f"{path}: missing keys {missing}")
            if extra:
                violations.append(f"{path}: unexpected keys {extra}")
        for k in sorted(keys_a & keys_b):
            _equal_except(a[k], b[k], f"{path}.{k}", violations)
        return
    if isinstance(a, list):
        if len(a) != len(b):
            violations.append(f"{path}: length mismatch baseline {len(a)} != submitted {len(b)}")
            return
        for i, (va, vb) in enumerate(zip(a, b)):
            _equal_except(va, vb, f"{path}[{i}]", violations)
        return
    if a != b:
        violations.append(f"{path}: baseline {a!r} != submitted {b!r}")


def diff_value_only_edits(
    baseline: dict[str, Any], submitted: dict[str, Any]
) -> list[dict[str, Any]]:
    """Compare submitted snapshot against baseline.

    Only `channels[].keys[].value` on `editability == "allowed"` channels may differ.
    Raises CspaeError(5, POLICY_VIOLATION, ...) on any other difference.
    """
    violations: list[str] = []
    # Everything except producer & tracks
    for key in ("schema_version", "document_type", "source", "canvas", "timeline", "reference_frame", "edit_policy", "layers", "csp_unsupported"):
        _equal_except(baseline[key], submitted[key], f"$.{key}", violations)

    base_tracks = baseline["tracks"]
    sub_tracks = submitted["tracks"]
    if len(base_tracks) != len(sub_tracks):
        violations.append(f"$.tracks: length mismatch baseline {len(base_tracks)} != submitted {len(sub_tracks)}")
        raise CspaeError(5, "POLICY_VIOLATION", "snapshot structure differs from baseline", violations)

    edits: list[dict[str, Any]] = []
    for ti, (bt, st) in enumerate(zip(base_tracks, sub_tracks)):
        tp = f"$.tracks[{ti}]"
        for field in ("layer_uuid", "track_kind", "csp_track_main_id", "csp_track_option_flag", "editability", "editability_reason", "clip"):
            _equal_except(bt[field], st[field], f"{tp}.{field}", violations)
        b_chs = bt["channels"]
        s_chs = st["channels"]
        if len(b_chs) != len(s_chs):
            violations.append(f"{tp}.channels: length mismatch baseline {len(b_chs)} != submitted {len(s_chs)}")
            continue
        for ci, (bc, sc) in enumerate(zip(b_chs, s_chs)):
            cp = f"{tp}.channels[{ci}]"
            for field in ("channel", "csp_curve_kind", "csp_axis", "unit", "editability", "editability_reason"):
                _equal_except(bc[field], sc[field], f"{cp}.{field}", violations)
            b_keys = bc["keys"]
            s_keys = sc["keys"]
            if len(b_keys) != len(s_keys):
                violations.append(f"{cp}.keys: key count changed (insert/remove is deferred in v1): baseline {len(b_keys)} != submitted {len(s_keys)}")
                continue
            for ki, (bk, sk) in enumerate(zip(b_keys, s_keys)):
                kp = f"{cp}.keys[{ki}]"
                _equal_except(bk, sk, kp, violations, ignore_keys={"value"})
                b_val = float(bk["value"])
                s_val = float(sk["value"])
                if b_val == s_val:
                    continue
                if bc["editability"] != "allowed":
                    violations.append(f"{kp}.value: channel {bc['channel']!r} is {bc['editability']} and cannot be edited ({b_val} -> {s_val})")
                    continue
                b_f32 = f32_round(b_val)
                s_f32 = f32_round(s_val)
                if b_f32 == s_f32:
                    # Rounds back to baseline f32 -> ignore as no-op
                    continue
                edits.append({
                    "track_index": ti,
                    "track_main_id": int(bt["csp_track_main_id"]),
                    "layer_uuid": bt["layer_uuid"],
                    "track_kind": bt["track_kind"]["name"],
                    "channel": bc["channel"],
                    "csp_curve_kind": bc["csp_curve_kind"],
                    "csp_axis": bc["csp_axis"],
                    "key_index": ki,
                    "motion_tick": float(bk["motion_tick"]),
                    "before": b_val,
                    "after": s_val,
                    "stored_after": s_f32,
                })

    if violations:
        raise CspaeError(
            5,
            "POLICY_VIOLATION",
            f"snapshot violates v1 value-only edit policy ({len(violations)} issue(s))",
            violations,
        )

    edits.sort(key=lambda e: (e["track_index"], e["channel"], e["key_index"]))
    return edits
