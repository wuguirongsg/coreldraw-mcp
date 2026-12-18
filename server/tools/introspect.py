"""内省工具 —— 让 Agent 读回页面真实状态（dump_page / diff_page）

设计要点：
- 只读：不修改文档、不改 doc.Unit、不新建任何对象
- 读不到的字段一律进 warnings，绝不用 0 或空串冒充真实值
- 组合形状递归展开，带 group_id 与 depth；深度与总量都有上限
- fingerprint 用于快速判断「有没有变」；diff_page 与基线比对给出字段级变化

基线语义：dump_page 默认会把结果存为该文档该页的基线；diff_page 读取基线
但不覆盖它。所以「先 dump 建立基线 → 改动 → diff_page」是标准用法；
中途再调一次 dump_page 会覆盖基线，想看改动就别中途 dump。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from core.connection import get_connection
from core.constants import (
    CDR_COLOR_CMYK,
    CDR_COLOR_RGB,
    CDR_COLOR_SPOT,
    CDR_GROUP_SHAPE,
    CDR_NO_FILL,
    CDR_TEXT_SHAPE,
    CDR_UNIFORM_FILL,
    shape_type_name,
    text_type_name,
)
from core.models import ToolResult
from core.page_diff import diff_dumps, fingerprint

_TEXT_PREVIEW_LEN = 60

#: 进程内的页面基线（key = 文档路径 + 页号）
_BASELINES: Dict[str, Dict[str, Any]] = {}


# ========== 读取辅助 ==========


class _Warner:
    """收集字段读取失败：同一字段只记一条，带发生次数。"""

    def __init__(self) -> None:
        self._items: Dict[str, List[Any]] = {}
        self.truncated = False

    def add(self, label: str, exc: Exception) -> None:
        if label in self._items:
            self._items[label][0] += 1
        else:
            self._items[label] = [1, f"{type(exc).__name__}: {exc}"]

    def messages(self) -> List[str]:
        return [f"{label} 读取失败 ×{count}: {msg}" for label, (count, msg) in self._items.items()]


class _Probe:
    """同一个访问器只尝试一次：失败即停用并记入 warnings，避免刷屏。"""

    def __init__(self, warner: _Warner) -> None:
        self._warner = warner
        self._disabled: set = set()

    def get(self, label: str, getter, default=None):
        if label in self._disabled:
            return default
        try:
            return getter()
        except Exception as exc:
            self._disabled.add(label)
            self._warner.add(label, exc)
            return default


def _num(value, digits: int = 2):
    if value is None:
        return None
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def _read_color(color, probe: _Probe) -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "type_code": probe.get("color.Type", lambda: int(color.Type)),
        "model": "unknown",
    }
    code = info["type_code"]
    if code == CDR_COLOR_RGB:
        info["model"] = "rgb"
        info["value"] = [
            probe.get("color.RGBRed", lambda: int(color.RGBRed)),
            probe.get("color.RGBGreen", lambda: int(color.RGBGreen)),
            probe.get("color.RGBBlue", lambda: int(color.RGBBlue)),
        ]
    elif code == CDR_COLOR_CMYK:
        info["model"] = "cmyk"
        info["value"] = [
            _num(probe.get("color.CMYKCyan", lambda: float(color.CMYKCyan)), 1),
            _num(probe.get("color.CMYKMagenta", lambda: float(color.CMYKMagenta)), 1),
            _num(probe.get("color.CMYKYellow", lambda: float(color.CMYKYellow)), 1),
            _num(probe.get("color.CMYKBlack", lambda: float(color.CMYKBlack)), 1),
        ]
    elif code == CDR_COLOR_SPOT:
        info["model"] = "spot"
        info["name"] = probe.get("color.Name", lambda: str(color.Name))
    return info


def _read_fill(shape, probe: _Probe) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    fill_type = probe.get("fill.Type", lambda: int(shape.Fill.Type))
    out["type_code"] = fill_type
    if fill_type == CDR_NO_FILL:
        out["kind"] = "none"
    elif fill_type == CDR_UNIFORM_FILL:
        out["kind"] = "uniform"
        color = probe.get("fill.UniformColor", lambda: shape.Fill.UniformColor)
        if color is not None:
            out["color"] = _read_color(color, probe)
    else:
        out["kind"] = f"other_{fill_type}"
    return out


def _read_outline(shape, probe: _Probe) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "type_code": probe.get("outline.Type", lambda: int(shape.Outline.Type)),
        "width": _num(probe.get("outline.Width", lambda: float(shape.Outline.Width))),
    }
    color = probe.get("outline.Color", lambda: shape.Outline.Color)
    if color is not None:
        out["color"] = _read_color(color, probe)
    return out


def _read_text(shape, probe: _Probe, detail: str) -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "text_type": None,
        "text_type_name": None,
        "content": None,
        "truncated": False,
        "font": None,
        "size": None,
        "bold": None,
        "italic": None,
    }
    code = probe.get("text.Type", lambda: int(shape.Text.Type))
    if code is not None:
        info["text_type"] = code
        info["text_type_name"] = text_type_name(code)

    story = probe.get("text.Story", lambda: shape.Text.Story)
    if story is None:
        return info

    content = probe.get("text.Story.Text", lambda: str(story.Text))
    if content is not None:
        if detail != "full" and len(content) > _TEXT_PREVIEW_LEN:
            info["content"] = content[:_TEXT_PREVIEW_LEN] + "…"
            info["truncated"] = True
        else:
            info["content"] = content

    info["font"] = probe.get("text.Story.Font", lambda: str(story.Font))
    info["size"] = _num(probe.get("text.Story.Size", lambda: float(story.Size)), 2)
    info["bold"] = probe.get("text.Story.Bold", lambda: bool(story.Bold))
    info["italic"] = probe.get("text.Story.Italic", lambda: bool(story.Italic))
    return info


# ========== 形状遍历 ==========


def _extract_shape(
    shape,
    *,
    layer_name: Optional[str],
    z_index: Optional[int],
    depth: int,
    group_id: Optional[str],
    probe: _Probe,
    warner: _Warner,
    detail: str,
    include_groups: bool,
    max_depth: int,
    max_shapes: int,
    collected: List[Dict[str, Any]],
) -> None:
    if len(collected) >= max_shapes:
        warner.truncated = True
        return

    shape_id = probe.get("shape.StaticID", lambda: str(shape.StaticID), default="")
    type_code = probe.get("shape.Type", lambda: int(shape.Type))

    left = probe.get("shape.LeftX", lambda: float(shape.LeftX))
    top = probe.get("shape.TopY", lambda: float(shape.TopY))
    width = probe.get("shape.SizeWidth", lambda: float(shape.SizeWidth))
    height = probe.get("shape.SizeHeight", lambda: float(shape.SizeHeight))

    right = None
    bottom = None
    if left is not None and width is not None:
        right = _num(float(left) + float(width))
    if top is not None and height is not None:
        bottom = _num(float(top) - float(height))

    item: Dict[str, Any] = {
        "shape_id": shape_id,
        "name": probe.get("shape.Name", lambda: str(shape.Name or ""), default=""),
        "type_code": type_code,
        "type_name": shape_type_name(type_code),
        "layer": layer_name,
        "z_index": z_index,
        "depth": depth,
        "group_id": group_id,
        "bbox": {
            "left": _num(left),
            "top": _num(top),
            "right": right,
            "bottom": bottom,
            "width": _num(width),
            "height": _num(height),
            "center_x": _num(probe.get("shape.CenterX", lambda: float(shape.CenterX))),
            "center_y": _num(probe.get("shape.CenterY", lambda: float(shape.CenterY))),
        },
        "rotation": _num(probe.get("shape.RotationAngle", lambda: float(shape.RotationAngle))),
        "locked": probe.get("shape.Locked", lambda: bool(shape.Locked)),
        "visible": probe.get("shape.Visible", lambda: bool(shape.Visible)),
        "fill": _read_fill(shape, probe),
        "outline": _read_outline(shape, probe),
    }

    if type_code == CDR_TEXT_SHAPE:
        item["text"] = _read_text(shape, probe, detail)

    collected.append(item)

    if include_groups and depth < max_depth and type_code == CDR_GROUP_SHAPE:
        children = probe.get("shape.Shapes", lambda: list(shape.Shapes))
        if children:
            child_group = group_id or shape_id or f"group_z{z_index}"
            for child_index, child in enumerate(children):
                _extract_shape(
                    child,
                    layer_name=layer_name,
                    z_index=child_index,
                    depth=depth + 1,
                    group_id=child_group,
                    probe=probe,
                    warner=warner,
                    detail=detail,
                    include_groups=include_groups,
                    max_depth=max_depth,
                    max_shapes=max_shapes,
                    collected=collected,
                )


def _build_payload(
    doc,
    page,
    *,
    detail: str,
    include_groups: bool,
    max_depth: int,
    max_shapes: int,
):
    """构造整页 dump。返回 (payload, warnings)。"""
    warner = _Warner()
    probe = _Probe(warner)

    page_info: Dict[str, Any] = {
        "index": probe.get("page.Index", lambda: int(page.Index)),
        "name": probe.get("page.Name", lambda: str(page.Name or ""), default=""),
        "width": _num(probe.get("page.SizeWidth", lambda: float(page.SizeWidth))),
        "height": _num(probe.get("page.SizeHeight", lambda: float(page.SizeHeight))),
    }

    unit_code = probe.get("doc.Unit", lambda: int(doc.Unit))
    document_info = {
        "name": probe.get("doc.Name", lambda: str(doc.Name or ""), default=""),
        "path": probe.get("doc.FullFileName", lambda: str(doc.FullFileName or ""), default=""),
        "unit_code": unit_code,
        "unit": "mm" if unit_code == 3 else f"unit_{unit_code}",
    }

    layers: List[Dict[str, Any]] = []
    layer_iter = probe.get("page.Layers", lambda: list(page.Layers)) or []
    for layer in layer_iter:
        layers.append(
            {
                "name": probe.get("layer.Name", lambda: str(layer.Name or ""), default=""),
                "visible": probe.get("layer.Visible", lambda: bool(layer.Visible)),
                "printable": probe.get("layer.Printable", lambda: bool(layer.Printable)),
                "editable": probe.get("layer.Editable", lambda: bool(layer.Editable)),
                "shape_count": probe.get("layer.Shapes.Count", lambda: int(layer.Shapes.Count)),
            }
        )

    shapes: List[Dict[str, Any]] = []
    top_shapes = probe.get("page.Shapes", lambda: list(page.Shapes)) or []
    for z_index, shape in enumerate(top_shapes):
        if len(shapes) >= max_shapes:
            warner.truncated = True
            break
        _extract_shape(
            shape,
            layer_name=probe.get("shape.Layer.Name", lambda: str(shape.Layer.Name or ""), default=None),
            z_index=z_index,
            depth=0,
            group_id=None,
            probe=probe,
            warner=warner,
            detail=detail,
            include_groups=include_groups,
            max_depth=max_depth,
            max_shapes=max_shapes,
            collected=shapes,
        )

    page_info["shape_count"] = len(shapes)
    page_info["layer_count"] = len(layers)

    payload: Dict[str, Any] = {
        "document": document_info,
        "page": page_info,
        "layers": layers,
        "shapes": shapes,
        "shape_count": len(shapes),
        "truncated": warner.truncated,
        "detail": detail,
    }
    payload["fingerprint"] = fingerprint(payload)
    return payload, warner.messages()


def _doc_key(doc, page) -> str:
    try:
        path = str(doc.FullFileName or "")
    except Exception:
        path = ""
    if not path:
        try:
            path = f"<untitled>:{doc.Name}"
        except Exception:
            path = "<untitled>"
    try:
        index = int(page.Index)
    except Exception:
        index = 0
    return f"{path}#page{index}"


def _resolve_page(doc, page_index: int):
    if page_index == 0:
        page = doc.ActivePage
    else:
        page = doc.Pages(page_index)
    if page is None:
        raise RuntimeError(f"找不到页面: page_index={page_index}")
    return page


# ========== MCP 工具 ==========


def dump_page(
    page_index: int = 0,
    detail: str = "standard",
    include_groups: bool = True,
    max_depth: int = 3,
    max_shapes: int = 2000,
    save_baseline: bool = True,
) -> ToolResult:
    """读取整页对象清单（只读）。

    返回 page（尺寸/单位/页号）、layers（图层及其可见/可打印/可编辑/对象数）、
    shapes（每个对象：shape_id、name、type_code、type_name、layer、z_index、
    bbox{left,top,right,bottom,width,height,center_x,center_y}、rotation、
    locked、visible、fill、outline，文字对象另有 text{content,font,size,bold,italic}）、
    shape_count、truncated、fingerprint。

    detail: "standard" 文字内容只给 60 字预览；"full" 给完整内容。
    include_groups=True 时递归展开组合形状（带 group_id 与 depth）。

    默认把本次结果存为该文档该页的基线，供 diff_page 比对；中途再次调用
    dump_page 会覆盖基线，所以「要看刚才改了什么」请直接调 diff_page。
    """
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    if detail not in ("standard", "full"):
        return ToolResult.fail(f"detail 只支持 standard / full，收到: {detail}")

    def _dump():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        page = _resolve_page(doc, page_index)
        payload, warnings = _build_payload(
            doc,
            page,
            detail=detail,
            include_groups=include_groups,
            max_depth=max_depth,
            max_shapes=max_shapes,
        )
        return payload, warnings, _doc_key(doc, page)

    result = conn.safe_call(_dump)
    if not result["success"]:
        return ToolResult.fail(result.get("error", "读取页面失败"))

    payload, warnings, key = result["result"]
    saved = False
    if save_baseline:
        _BASELINES[key] = payload
        saved = True

    message = (
        f"页面 {payload['page'].get('index')}: {payload['shape_count']} 个对象, "
        f"{len(payload['layers'])} 个图层, fingerprint {str(payload['fingerprint'])[:16]}"
    )
    if payload.get("truncated"):
        warnings = list(warnings) + [f"对象数超过 max_shapes={max_shapes}，结果已截断"]

    return ToolResult.ok(
        message,
        warnings=warnings or None,
        baseline_saved=saved,
        **payload,
    )


def diff_page(page_index: int = 0) -> ToolResult:
    """把当前页面与最近一次 dump_page 建立的基线比较。

    返回 added（新增对象摘要）、removed（删除对象摘要）、changed（逐对象逐字段的
    old/new）、page_changed（页面级变化）、counts、identical、前后 fingerprint。

    没有基线时直接报错（不会返回一个空的「没变化」骗人）。
    """
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _diff():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        page = _resolve_page(doc, page_index)
        key = _doc_key(doc, page)
        if key not in _BASELINES:
            raise RuntimeError(
                "没有比对基线：请先调用 dump_page 建立基线，再做改动，然后调用 diff_page"
            )
        payload, warnings = _build_payload(
            doc,
            page,
            detail="standard",
            include_groups=True,
            max_depth=3,
            max_shapes=2000,
        )
        return _BASELINES[key], payload, warnings

    result = conn.safe_call(_diff)
    if not result["success"]:
        return ToolResult.fail(result.get("error", "页面比对失败"))

    baseline, payload, warnings = result["result"]
    diff = diff_dumps(baseline, payload)

    counts = diff["counts"]
    message = (
        "页面无变化"
        if diff["identical"]
        else f"页面有变化：新增 {counts['added']}，删除 {counts['removed']}，"
        f"修改 {counts['changed']}，未变 {counts['unchanged']}"
    )

    return ToolResult.ok(message, warnings=warnings or None, **diff)
