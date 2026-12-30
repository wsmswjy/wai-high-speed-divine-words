#!/usr/bin/env python3
"""Verify 4-language i18n key parity, placeholder parity, and HTML/JS references."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

EXPECTED_LANGS = ("zh-CN", "ja", "en", "fr")
EXPECTED_DOCS = (
    "docs/TUTORIAL.md",
    "docs/TUTORIAL.ja.md",
    "docs/TUTORIAL.en.md",
    "docs/TUTORIAL.fr.md",
)


def extract_i18n_dict(html: str) -> dict[str, dict[str, str]]:
    m = re.search(r"const I18N = (\{[\s\S]*?\n  \});", html)
    if not m:
        raise RuntimeError("Could not locate `const I18N = {...};` in ui.html")
    raw = m.group(1)
    # Convert JS object keys (unquoted identifier keys) to JSON double-quoted keys
    json_ready = re.sub(r'(?m)^(\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:', r'\1"\2":', raw)
    return json.loads(json_ready)


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    ui_path = root / "work" / "preview" / "ui.html"
    html = ui_path.read_text(encoding="utf-8")
    i18n = extract_i18n_dict(html)

    errors: list[str] = []

    if set(i18n.keys()) != set(EXPECTED_LANGS):
        errors.append(f"Languages mismatch: got {sorted(i18n.keys())}, expected {sorted(EXPECTED_LANGS)}")

    base = i18n.get("zh-CN", {})
    base_keys = set(base.keys())

    for lang in EXPECTED_LANGS:
        d = i18n.get(lang, {})
        keys = set(d.keys())
        missing = sorted(base_keys - keys)
        extra = sorted(keys - base_keys)
        if missing:
            errors.append(f"[{lang}] Missing keys: {missing}")
        if extra:
            errors.append(f"[{lang}] Extra keys: {extra}")
        for k, v in d.items():
            if not isinstance(v, str) or not v.strip():
                errors.append(f"[{lang}] Empty value for key: {k}")
            if k in base:
                base_ph = set(re.findall(r"\{[A-Za-z0-9_]+\}", base[k]))
                cur_ph = set(re.findall(r"\{[A-Za-z0-9_]+\}", v))
                if base_ph != cur_ph:
                    errors.append(f"[{lang}] Placeholder mismatch on {k}: {cur_ph} != {base_ph}")

    # Check all data-i18n* attributes in HTML
    attr_keys = set(re.findall(r'data-i18n(?:-[a-z]+)?="([^"]+)"', html))
    missing_attr = sorted(attr_keys - base_keys)
    if missing_attr:
        errors.append(f"HTML data-i18n* references unknown keys: {missing_attr}")

    # Check static t("...") calls in JS
    js_keys = set(re.findall(r'\bt\(\s*"([^"]+)"', html))
    missing_js = sorted(js_keys - base_keys)
    if missing_js:
        errors.append(f"JS t() references unknown keys: {missing_js}")

    # Check tutorial doc files exist
    for rel in EXPECTED_DOCS:
        if not (root / rel).is_file():
            errors.append(f"Missing tutorial doc: {rel}")

    if errors:
        print("I18N CHECK FAILED:", file=sys.stderr)
        for e in errors:
            print("  -", e, file=sys.stderr)
        return 1

    print(f"I18N CHECK OK: {len(EXPECTED_LANGS)} languages, {len(base_keys)} keys each, {len(attr_keys)} HTML attrs, {len(js_keys)} JS refs, {len(EXPECTED_DOCS)} tutorial docs.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
