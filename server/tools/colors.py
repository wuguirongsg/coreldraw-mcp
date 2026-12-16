"""颜色与填充工具 — CMYK/RGB/Pantone 填充、描边、颜色检查"""

from typing import Optional, Literal

from core.connection import get_connection
from core.models import ToolResult

_CDR_TEXT_SHAPE = 6
_FILL_MAP = {"cmyk": 0, "rgb": 1, "pantone": 2}


def _find_shape(shape_id: str):
    """按名称或 StaticID 查找形状"""
    conn = get_connection()
    doc = conn.app.ActiveDocument
    if not doc:
        return None
    target = str(shape_id)
    try:
        shapes = doc.ActivePage.Shapes
        try:
            return shapes(shape_id)
        except Exception:
            for s in shapes:
                try:
                    if str(s.StaticID) == target or s.Name == target:
                        return s
                except Exception:
                    continue
        return None
    except Exception:
        return None


def set_fill_cmyk(c: float, m: float, y: float, k: float, shape_id: str = "") -> ToolResult:
    """设置形状的 CMYK 填充色。shape_id 为空时作用于选中形状。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _fill():
        if shape_id:
            shape = _find_shape(shape_id)
            if shape is None:
                raise ValueError(f"未找到形状: {shape_id}")
            shape.Fill.UniformColor.CMYKAssign(c, m, y, k)
        else:
            sel = conn.app.ActiveDocument.Selection()
            if not sel or sel.Shapes.Count == 0:
                raise RuntimeError("没有选中的形状，请指定 shape_id 或先选中形状")
            for s in sel.Shapes:
                try:
                    s.Fill.UniformColor.CMYKAssign(c, m, y, k)
                except Exception:
                    pass
        return {"shape_id": shape_id or "selection", "cmyk": [c, m, y, k]}

    result = conn.safe_call(_fill)
    if result["success"]:
        return ToolResult.ok(f"CMYK 填充: C{c} M{m} Y{y} K{k}", **result["result"])
    return ToolResult.fail(result.get("error", "设置 CMYK 填充失败"))


def set_fill_rgb(r: int, g: int, b: int, shape_id: str = "") -> ToolResult:
    """设置形状的 RGB 填充色。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _fill():
        if shape_id:
            shape = _find_shape(shape_id)
            if shape is None:
                raise ValueError(f"未找到形状: {shape_id}")
            shape.Fill.UniformColor.RGBAssign(r, g, b)
        else:
            sel = conn.app.ActiveDocument.Selection()
            if not sel or sel.Shapes.Count == 0:
                raise RuntimeError("没有选中的形状")
            for s in sel.Shapes:
                try:
                    s.Fill.UniformColor.RGBAssign(r, g, b)
                except Exception:
                    pass
        return {"shape_id": shape_id or "selection", "rgb": [r, g, b]}

    result = conn.safe_call(_fill)
    if result["success"]:
        return ToolResult.ok(f"RGB 填充: ({r}, {g}, {b})", **result["result"])
    return ToolResult.fail(result.get("error", "设置 RGB 填充失败"))


def set_fill_pantone(shape_id: str, pantone_code: str) -> ToolResult:
    """设置形状的 Pantone 专色填充。pantone_code 如 '485 C'。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _fill():
        shape = _find_shape(shape_id)
        if shape is None:
            raise ValueError(f"未找到形状: {shape_id}")
        # Pantone 填充需要通过 Color 对象的 FindPantone 或类似方法
        # 尝试用 NamedColor 或通过 Application 的 Pantone 查找
        try:
            pantone_color = conn.app.CreateRGBColor(0, 0, 0)
            pantone_color.FindPantone(pantone_code)
            shape.Fill.ApplyUniformFill(pantone_color)
        except Exception:
            try:
                color = conn.app.CreateCMYKColor(0, 0, 0, 0)
                color.FindPantone(pantone_code)
                shape.Fill.ApplyUniformFill(color)
            except Exception:
                raise RuntimeError(f"无法应用 Pantone 色: {pantone_code}")
        return {"shape_id": shape_id, "pantone": pantone_code}

    result = conn.safe_call(_fill)
    if result["success"]:
        return ToolResult.ok(f"Pantone 填充: {pantone_code}", **result["result"])
    return ToolResult.fail(result.get("error", "设置 Pantone 填充失败"))


def set_outline(
    shape_id: str = "",
    width: Optional[float] = None,
    color: str = "",
    color_mode: str = "CMYK",
    remove: bool = False,
) -> ToolResult:
    """设置或移除形状描边。remove=True 或 width=0 时移除描边；shape_id 为空时作用于选中形状。"""
    if remove or width == 0:
        return set_no_outline(shape_id=shape_id)
    if width is None:
        return ToolResult.fail("请提供描边宽度 width，或设置 remove=True")

    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _apply(s):
        s.Outline.Width = width
        if color:
            parts = [float(x.strip()) for x in color.split(",")]
            if color_mode.upper() == "CMYK" or len(parts) == 4:
                c, m, y, k = parts
                s.Outline.Color.CMYKAssign(c, m, y, k)
            elif color_mode.upper() == "RGB" or len(parts) == 3:
                r, g, b = [int(x) for x in parts]
                s.Outline.Color.RGBAssign(r, g, b)

    def _outline():
        if shape_id:
            shape = _find_shape(shape_id)
            if shape is None:
                raise ValueError(f"未找到形状: {shape_id}")
            _apply(shape)
        else:
            sel = conn.app.ActiveDocument.Selection()
            if not sel or sel.Shapes.Count == 0:
                raise RuntimeError("没有选中的形状，请指定 shape_id 或先选中形状")
            for s in sel.Shapes:
                _apply(s)
        return {"shape_id": shape_id or "selection", "width": width, "color": color, "color_mode": color_mode}

    result = conn.safe_call(_outline)
    if result["success"]:
        return ToolResult.ok(f"描边: {width}mm, color={color or '保持原色'}", **result["result"])
    return ToolResult.fail(result.get("error", "设置描边失败"))


def set_fill(
    shape_id: str = "",
    mode: Literal["cmyk", "rgb", "pantone", "none"] = "cmyk",
    values: Optional[list[float]] = None,
    pantone_code: str = "",
) -> ToolResult:
    """统一设置或移除形状填充色（CMYK/RGB/Pantone/无填充）。shape_id 为空时作用于选中形状。"""
    m = mode.lower()
    if m == "none":
        return set_no_fill(shape_id=shape_id)
    if m == "cmyk":
        if not values or len(values) != 4:
            return ToolResult.fail("CMYK 模式需要 4 个值: values=[c, m, y, k]")
        return set_fill_cmyk(values[0], values[1], values[2], values[3], shape_id=shape_id)
    if m == "rgb":
        if not values or len(values) != 3:
            return ToolResult.fail("RGB 模式需要 3 个值: values=[r, g, b]")
        return set_fill_rgb(int(values[0]), int(values[1]), int(values[2]), shape_id=shape_id)
    if m == "pantone":
        if not pantone_code:
            return ToolResult.fail("Pantone 模式需要提供 pantone_code")
        if shape_id:
            return set_fill_pantone(shape_id=shape_id, pantone_code=pantone_code)
        conn = get_connection()
        if not conn.status.connected:
            return ToolResult.fail("CorelDRAW 未连接")

        def _pantone_sel():
            sel = conn.app.ActiveDocument.Selection()
            if not sel or sel.Shapes.Count == 0:
                raise RuntimeError("没有选中的形状，请指定 shape_id 或先选中形状")
            for s in sel.Shapes:
                try:
                    c_obj = conn.app.CreateRGBColor(0, 0, 0)
                    c_obj.FindPantone(pantone_code)
                    s.Fill.ApplyUniformFill(c_obj)
                except Exception:
                    c_obj = conn.app.CreateCMYKColor(0, 0, 0, 0)
                    c_obj.FindPantone(pantone_code)
                    s.Fill.ApplyUniformFill(c_obj)
            return {"shape_id": "selection", "pantone": pantone_code}

        result = conn.safe_call(_pantone_sel)
        if result["success"]:
            return ToolResult.ok(f"Pantone 填充: {pantone_code}", **result["result"])
        return ToolResult.fail(result.get("error", "设置 Pantone 填充失败"))
    return ToolResult.fail(f"不支持的填充模式: {mode}")


def set_no_fill(shape_id: str = "") -> ToolResult:
    """移除形状的填充（设为镂空）。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _no_fill():
        if shape_id:
            shape = _find_shape(shape_id)
            if shape is None:
                raise ValueError(f"未找到形状: {shape_id}")
            shape.Fill.ApplyNoFill()
        else:
            sel = conn.app.ActiveDocument.Selection()
            if not sel or sel.Shapes.Count == 0:
                raise RuntimeError("没有选中的形状")
            for s in sel.Shapes:
                try:
                    s.Fill.ApplyNoFill()
                except Exception:
                    pass
        return {"shape_id": shape_id or "selection"}

    result = conn.safe_call(_no_fill)
    if result["success"]:
        return ToolResult.ok("已移除填充", **result["result"])
    return ToolResult.fail(result.get("error", "移除填充失败"))


def set_no_outline(shape_id: str = "") -> ToolResult:
    """移除形状的描边。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _no_outline():
        if shape_id:
            shape = _find_shape(shape_id)
            if shape is None:
                raise ValueError(f"未找到形状: {shape_id}")
            shape.Outline.SetNoOutline()
        else:
            sel = conn.app.ActiveDocument.Selection()
            if not sel or sel.Shapes.Count == 0:
                raise RuntimeError("没有选中的形状")
            for s in sel.Shapes:
                try:
                    s.Outline.SetNoOutline()
                except Exception:
                    pass
        return {"shape_id": shape_id or "selection"}

    result = conn.safe_call(_no_outline)
    if result["success"]:
        return ToolResult.ok("已移除描边", **result["result"])
    return ToolResult.fail(result.get("error", "移除描边失败"))


def check_rgb_colors() -> ToolResult:
    """检测文档中的 RGB 颜色（印前检查用，印刷需转 CMYK）。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _check():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        page = doc.ActivePage
        rgb_items = []
        try:
            for s in page.Shapes:
                try:
                    fill_type = s.Fill.Type
                    if fill_type == 1:  # cdrUniformFill
                        try:
                            color = s.Fill.UniformColor
                            if color.Type == 1:  # RGB
                                rgb_items.append({
                                    "name": s.Name,
                                    "type": "fill",
                                    "color": f"R{color.RGBAssign}",
                                })
                        except Exception:
                            pass
                    if s.Outline.Type == 1:
                        try:
                            color = s.Outline.Color
                            if color.Type == 1:
                                rgb_items.append({
                                    "name": s.Name,
                                    "type": "outline",
                                    "color": f"R{color.RGBRed} G{color.RGBGreen} B{color.RGBBlue}",
                                })
                        except Exception:
                            pass
                except Exception:
                    continue
        except Exception:
            pass
        return {"found": len(rgb_items), "items": rgb_items, "passed": len(rgb_items) == 0}

    result = conn.safe_call(_check)
    if result["success"]:
        r = result["result"]
        if r["passed"]:
            return ToolResult.ok("未发现 RGB 颜色，可安全印刷", **r)
        return ToolResult.ok(f"发现 {r['found']} 处 RGB 颜色，建议转为 CMYK", **r)
    return ToolResult.fail(result.get("error", "RGB 检查失败"))


def set_fountain_fill(
    shape_id: str,
    fill_type: str,
    c1: float, m1: float, y1: float, k1: float,
    c2: float, m2: float, y2: float, k2: float,
    angle: float = 45.0
) -> ToolResult:
    """设置形状的渐变填充。fill_type: linear/radial/conical/square，颜色为 CMYK。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _fill():
        shape = _find_shape(shape_id)
        if shape is None:
            raise ValueError(f"未找到形状: {shape_id}")
        # CorelDRAW fountain fill constants: linear=1, radial=2, conical=3, square=4.
        type_map = {"linear": 1, "radial": 2, "conical": 3, "square": 4}
        ftype = type_map.get(fill_type.lower())
        if ftype is None:
            raise ValueError(f"无效的渐变类型: {fill_type}，支持 linear/radial/conical/square")
        start_color = conn.app.CreateCMYKColor(c1, m1, y1, k1)
        end_color = conn.app.CreateCMYKColor(c2, m2, y2, k2)
        shape.Fill.ApplyFountainFill(start_color, end_color, ftype, angle)
        return {
            "shape_id": shape_id,
            "fill_type": fill_type,
            "from_cmyk": [c1, m1, y1, k1],
            "to_cmyk": [c2, m2, y2, k2],
            "angle": angle
        }

    result = conn.safe_call(_fill)
    if result["success"]:
        return ToolResult.ok(f"渐变填充: {fill_type}, C{c1}M{y1}Y{y1}K{k1} → C{c2}M{m2}Y{y2}K{k2}", **result["result"])
    return ToolResult.fail(result.get("error", "设置渐变填充失败"))


def set_transparency(shape_id: str, opacity: float) -> ToolResult:
    """设置形状的透明度。opacity: 0-100，0 为完全透明，100 为不透明。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _transparency():
        shape = _find_shape(shape_id)
        if shape is None:
            raise ValueError(f"未找到形状: {shape_id}")
        if opacity < 0 or opacity > 100:
            raise ValueError("opacity 必须在 0-100 之间")
        transparency = int(round(100 - opacity))
        shape.Transparency.ApplyUniformTransparency(transparency)
        return {"shape_id": shape_id, "opacity": opacity}

    result = conn.safe_call(_transparency)
    if result["success"]:
        return ToolResult.ok(f"透明度: {opacity}%", **result["result"])
    return ToolResult.fail(result.get("error", "设置透明度失败"))
