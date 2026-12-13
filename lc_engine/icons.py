"""Safe, zero-dependency SVG icon parser & sanitizer for drop-in curriculum packs.

Parses `packs/<pack-id>/icons/*.svg` into allowlisted vector primitives so custom
pack icons render natively inside WorkCurriculum's Field Atlas / Star Chart medals
with zero raw-SVG XSS risk and zero extra HTTP requests.
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

MAX_ICON_FILE_BYTES = 64 * 1024  # 64 KB
MAX_ICON_SHAPES = 64
MAX_SVG_GROUP_DEPTH = 32

_ICON_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
_SAFE_PATH_D_RE = re.compile(r"^[0-9eE.+\-,\sMmLlHhVvCcSsQqTtAaZz]+$")
_SAFE_POINTS_RE = re.compile(r"^[0-9eE.+\-,\s]+$")
_FORBIDDEN_XML_RE = re.compile(r"<!\s*(DOCTYPE|ENTITY)\b", re.IGNORECASE)

_ALLOWED_PRIMITIVES = {
    "path",
    "circle",
    "ellipse",
    "rect",
    "line",
    "polyline",
    "polygon",
}
_IGNORED_METADATA_TAGS = {"title", "desc", "metadata", "defs"}
_FORBIDDEN_TAGS = {
    "script",
    "foreignobject",
    "iframe",
    "object",
    "embed",
    "image",
    "use",
    "style",
    "a",
    "animate",
    "set",
    "handler",
}


def normalize_icon_name(stem: str) -> str:
    """Normalize an SVG filename stem into a lowercase icon lookup key."""
    return str(stem or "").strip().lower()


def is_valid_icon_name(name: str) -> bool:
    """Return True if an icon key is a safe, lowercase slug/ID."""
    return bool(_ICON_NAME_RE.match(name))


def _local_tag(tag: str) -> str:
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.rsplit("}", 1)[-1].lower()
    return tag.lower()


def _parse_float(raw: Any) -> float | None:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    # Strip trailing 'px' if present on root width/height
    if s.endswith("px"):
        s = s[:-2].strip()
    try:
        val = float(s)
    except ValueError:
        return None
    if not math.isfinite(val):
        return None
    return val


def _fmt_num(val: float) -> str:
    if abs(val - round(val)) < 1e-6:
        return str(int(round(val)))
    return f"{val:.4f}".rstrip("0").rstrip(".")


def _parse_viewbox(root: ET.Element) -> tuple[float, float, float, float]:
    vb = root.attrib.get("viewBox") or root.attrib.get("viewbox")
    if vb:
        parts = re.split(r"[\s,]+", vb.strip())
        if len(parts) == 4:
            nums = [_parse_float(p) for p in parts]
            if all(n is not None for n in nums):
                min_x, min_y, w, h = nums  # type: ignore[misc]
                if w > 0 and h > 0:
                    return (min_x, min_y, w, h)
    w = _parse_float(root.attrib.get("width"))
    h = _parse_float(root.attrib.get("height"))
    if w and h and w > 0 and h > 0:
        return (0.0, 0.0, w, h)
    return (0.0, 0.0, 24.0, 24.0)


def _detect_filled_mode(root: ET.Element) -> bool:
    """Return True if the SVG root explicitly targets filled-solid monochrome style."""
    stroke = str(root.attrib.get("stroke", "")).strip().lower()
    fill = str(root.attrib.get("fill", "")).strip().lower()
    if stroke == "none" and fill and fill != "none":
        return True
    return False


def _check_safe_attributes(elem: ET.Element, label: str) -> None:
    for raw_k in elem.attrib:
        k = _local_tag(raw_k)
        if k.startswith("on"):
            raise ValueError(f"{label}: forbidden event attribute '{raw_k}'.")
        if k in ("href", "xlink:href"):
            raise ValueError(f"{label}: forbidden link attribute '{raw_k}'.")


def _extract_shape(tag: str, elem: ET.Element, label: str) -> dict[str, str]:
    shape: dict[str, str] = {"tag": tag}
    if tag == "path":
        d = str(elem.attrib.get("d") or "").strip()
        if not d:
            raise ValueError(f"{label}: <path> missing 'd' attribute.")
        if not _SAFE_PATH_D_RE.match(d):
            raise ValueError(f"{label}: <path> contains unsupported characters in 'd'.")
        shape["d"] = d
    elif tag == "circle":
        cx = _parse_float(elem.attrib.get("cx", "0"))
        cy = _parse_float(elem.attrib.get("cy", "0"))
        r = _parse_float(elem.attrib.get("r"))
        if cx is None or cy is None or r is None or r < 0:
            raise ValueError(f"{label}: <circle> requires valid numeric cx, cy, r.")
        shape["cx"] = _fmt_num(cx)
        shape["cy"] = _fmt_num(cy)
        shape["r"] = _fmt_num(r)
    elif tag == "ellipse":
        cx = _parse_float(elem.attrib.get("cx", "0"))
        cy = _parse_float(elem.attrib.get("cy", "0"))
        rx = _parse_float(elem.attrib.get("rx"))
        ry = _parse_float(elem.attrib.get("ry"))
        if cx is None or cy is None or rx is None or ry is None or rx < 0 or ry < 0:
            raise ValueError(f"{label}: <ellipse> requires valid numeric cx, cy, rx, ry.")
        shape["cx"] = _fmt_num(cx)
        shape["cy"] = _fmt_num(cy)
        shape["rx"] = _fmt_num(rx)
        shape["ry"] = _fmt_num(ry)
    elif tag == "rect":
        x = _parse_float(elem.attrib.get("x", "0"))
        y = _parse_float(elem.attrib.get("y", "0"))
        w = _parse_float(elem.attrib.get("width"))
        h = _parse_float(elem.attrib.get("height"))
        if x is None or y is None or w is None or h is None or w < 0 or h < 0:
            raise ValueError(f"{label}: <rect> requires valid numeric width and height.")
        shape["x"] = _fmt_num(x)
        shape["y"] = _fmt_num(y)
        shape["width"] = _fmt_num(w)
        shape["height"] = _fmt_num(h)
        rx = _parse_float(elem.attrib.get("rx"))
        ry = _parse_float(elem.attrib.get("ry"))
        if rx is not None and rx >= 0:
            shape["rx"] = _fmt_num(rx)
        if ry is not None and ry >= 0:
            shape["ry"] = _fmt_num(ry)
    elif tag == "line":
        x1 = _parse_float(elem.attrib.get("x1"))
        y1 = _parse_float(elem.attrib.get("y1"))
        x2 = _parse_float(elem.attrib.get("x2"))
        y2 = _parse_float(elem.attrib.get("y2"))
        if None in (x1, y1, x2, y2):
            raise ValueError(f"{label}: <line> requires valid numeric x1, y1, x2, y2.")
        shape["x1"] = _fmt_num(x1)  # type: ignore[arg-type]
        shape["y1"] = _fmt_num(y1)  # type: ignore[arg-type]
        shape["x2"] = _fmt_num(x2)  # type: ignore[arg-type]
        shape["y2"] = _fmt_num(y2)  # type: ignore[arg-type]
    elif tag in ("polyline", "polygon"):
        pts = str(elem.attrib.get("points") or "").strip()
        if not pts or not _SAFE_POINTS_RE.match(pts):
            raise ValueError(f"{label}: <{tag}> requires valid numeric 'points'.")
        shape["points"] = pts
    return shape


def parse_svg_icon_text(svg_text: str, label: str = "icon.svg") -> dict[str, Any]:
    """Parse and sanitize an SVG string into a safe vector-icon dictionary.

    Raises ValueError if the SVG is malformed, exceeds limits, contains unsafe
    elements/attributes, or has zero drawable primitives.
    """
    if not isinstance(svg_text, str) or not svg_text.strip():
        raise ValueError(f"{label}: SVG file is empty.")
    raw_bytes = svg_text.encode("utf-8")
    if len(raw_bytes) > MAX_ICON_FILE_BYTES:
        raise ValueError(
            f"{label}: SVG exceeds maximum size of {MAX_ICON_FILE_BYTES // 1024} KB."
        )
    if _FORBIDDEN_XML_RE.search(svg_text):
        raise ValueError(f"{label}: DOCTYPE/ENTITY declarations are not allowed in pack icons.")

    try:
        root = ET.fromstring(svg_text)
    except ET.ParseError as exc:
        raise ValueError(f"{label}: invalid XML ({exc}).") from exc

    if _local_tag(root.tag) != "svg":
        raise ValueError(f"{label}: root element must be <svg>.")

    _check_safe_attributes(root, label)
    min_x, min_y, vw, vh = _parse_viewbox(root)
    filled = _detect_filled_mode(root)

    shapes: list[dict[str, str]] = []

    def _walk(node: ET.Element, depth: int = 0) -> None:
        if depth > MAX_SVG_GROUP_DEPTH:
            raise ValueError(f"{label}: SVG group nesting exceeds maximum depth.")
        for child in node:
            tag = _local_tag(child.tag)
            if tag in _FORBIDDEN_TAGS:
                raise ValueError(f"{label}: forbidden SVG element <{tag}>.")
            _check_safe_attributes(child, label)
            if tag in _IGNORED_METADATA_TAGS:
                continue
            if tag == "g":
                _walk(child, depth + 1)
                continue
            if tag in _ALLOWED_PRIMITIVES:
                if len(shapes) >= MAX_ICON_SHAPES:
                    raise ValueError(
                        f"{label}: exceeds maximum of {MAX_ICON_SHAPES} vector shapes."
                    )
                shapes.append(_extract_shape(tag, child, label))
            # Other benign SVG metadata tags are ignored safely

    _walk(root, 0)

    if not shapes:
        raise ValueError(
            f"{label}: no supported vector primitives found "
            "(allowed: path, circle, ellipse, rect, line, polyline, polygon)."
        )

    return {
        "viewBox": [_fmt_num(min_x), _fmt_num(min_y), _fmt_num(vw), _fmt_num(vh)],
        "filled": filled,
        "shapes": shapes,
    }


def parse_svg_icon_file(path: Path) -> dict[str, Any]:
    """Read and sanitize a `.svg` file from disk."""
    raw = path.read_text(encoding="utf-8")
    return parse_svg_icon_text(raw, label=path.name)
