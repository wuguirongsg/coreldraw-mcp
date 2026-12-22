"""文字处理工具 — 替换文字内容、样式设置、溢出检查、创建文本框"""

from core.connection import get_connection
from core.models import ToolResult
from core.constants import (
    CDR_MILLIMETER as _CDR_MILLIMETER,
    CDR_TEXT_SHAPE as _CDR_TEXT_SHAPE,
    PARAGRAPH_TEXT_TYPES as _PARAGRAPH_TEXT_TYPES,
)

#: 兼容旧引用：段落文字包含 cdrParagraphText(1) 与 cdrFittedParagraphText(3)
_CDR_PARAGRAPH_TEXT = 1
#: CorelDRAW cdrAlignment 枚举：cdrLeftAlignment=1 / cdrRightAlignment=2 / cdrCenterAlignment=3
#: （用 EnsureDispatch 读 VGCore 类型库实测得到；0 为该属性未设置时的默认值）
_ALIGNMENT_MAP = {"left": 1, "center": 3, "right": 2, "none": 0}
#: 中文字符集（GB2312_CHARSET）与默认中文字体。
#: CorelDRAW 16.1 实测：新建文字若不传 CharSet+Font，会被锁定成 Hangul 字符集（129）+ Malgun Gothic，
#: 之后任何 Font 赋值都被静默忽略（不抛异常，回读不变，宽度不变）。必须在创建调用时同时给
#: CharSet=134 与 Font 才能拿到中文字符集，之后 set_text_style(font=...) 才生效。
_GB2312_CHARSET = 134
_DEFAULT_CJK_FONT = "微软雅黑"


def _find_text_shape(shape_id: str):
    """查找文字形状，确保是文字类型"""
    conn = get_connection()
    doc = conn.app.ActiveDocument
    if doc is None:
        return None
    target = str(shape_id)
    try:
        shapes = doc.ActivePage.Shapes
        try:
            shape = shapes(shape_id)
        except Exception:
            for s in shapes:
                try:
                    if str(s.StaticID) == target or s.Name == target:
                        shape = s
                        break
                except Exception:
                    continue
            else:
                return None
        try:
            if shape.Type == _CDR_TEXT_SHAPE:
                return shape
        except Exception:
            pass
        try:
            _ = shape.Text
        except Exception:
            return None
        return shape
    except Exception:
        return None


def _get_text_content(text) -> str:
    for getter in (
        lambda: text.Contents,
        lambda: text.GetContents(),
        lambda: text.Story.Text,
        lambda: text.Story,
    ):
        try:
            value = getter()
            if isinstance(value, str):
                return value
        except Exception:
            continue
    return ""


def _normalize_multiline(text: str) -> str:
    """统一换行为 CorelDRAW 段落分隔符 CR。

    CorelDRAW 16.1 实测：给 CreateParagraphText / 文字 Contents 传 "\\n" 换行会被吞掉，
    "FIRE ALARM\\nCLOSET" 读回 "FIRE ALARMCLOSET" 挤成一行；段落分隔要用 "\\r"。
    """
    return text.replace("\r\n", "\r").replace("\n", "\r")


def _set_text_content(text, content: str) -> None:
    content = _normalize_multiline(content)
    for setter in (
        lambda: setattr(text, "Contents", content),
        lambda: text.SetContents(2, content),
        lambda: setattr(text, "Story", content),
    ):
        try:
            setter()
            return
        except Exception:
            continue
    raise RuntimeError("当前 CorelDRAW 版本不支持已知的文字内容写入 API")


def _set_text_font(text, font: str) -> None:
    """设置字体，并回读确认。

    CorelDRAW 对字符集不匹配的字体赋值不抛异常而是静默忽略（16.1 实测：文字字符集被锁成
    Hangul 129 时，微软雅黑 / SimSun 都写不进去）。不回读的话工具会谎报成功。
    """
    try:
        before = str(text.Story.Font or "")
    except Exception:
        before = ""
    for setter in (
        lambda: setattr(text.Story, "Font", font),
        lambda: setattr(text.FontProperties, "Name", font),
    ):
        try:
            setter()
            break
        except Exception:
            continue
    else:
        raise RuntimeError("当前 CorelDRAW 版本不支持设置字体")

    try:
        after = str(text.Story.Font or "")
    except Exception:
        return  # 读不回来就没法校验，按写入成功处理
    if before and after == before and font.lower() != before.lower():
        charset = "?"
        try:
            charset = str(text.Story.CharSet)
        except Exception:
            pass
        raise RuntimeError(
            f"字体设置未生效：要求 '{font}'，回读仍为 '{after}'（charSet={charset}）。"
            "多为文字创建时未锁定中文字符集（被置为 129 韩文）导致字体赋值被拒绝，"
            "请删掉该文字框并用 create_text_frame 重建。"
        )


def _set_text_size(text, size: float) -> None:
    for setter in (
        lambda: setattr(text.Story, "Size", size),
        lambda: setattr(text.FontProperties, "Size", size),
    ):
        try:
            setter()
            return
        except Exception:
            continue


def _set_text_bold(text, bold: bool) -> None:
    for setter in (
        lambda: setattr(text.Story, "Bold", bold),
        lambda: setattr(text.FontProperties, "Bold", bold),
    ):
        try:
            setter()
            return
        except Exception:
            continue


def _set_text_alignment(text, value: int) -> None:
    """设置段落对齐。Alignment 属性在 TextRange(Story) 上，Text 对象没有该属性。"""
    for setter in (
        lambda: setattr(text.Story, "Alignment", value),
        lambda: setattr(text, "Alignment", value),
    ):
        try:
            setter()
            return
        except Exception:
            continue
    raise RuntimeError("当前 CorelDRAW 版本不支持设置文字对齐")


def _apply_default_text_style(shape, frame_height: float) -> None:
    text = shape.Text
    size = max(8.0, min(18.0, frame_height * 0.55))
    _set_text_size(text, size)
    try:
        shape.Fill.UniformColor.CMYKAssign(0, 0, 0, 100)
    except Exception:
        pass


def set_text_content(shape_id: str, content: str) -> ToolResult:
    """替换文字形状的文本内容。shape_id 为形状名称或 ID。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _set():
        shape = _find_text_shape(shape_id)
        if shape is None:
            raise ValueError(f"未找到文字形状: {shape_id}")
        old_content = _get_text_content(shape.Text)
        _set_text_content(shape.Text, content)
        text_type = "段落文字" if shape.Text.Type in _PARAGRAPH_TEXT_TYPES else "美术字"
        return {"shape_id": shape_id, "old_content": old_content, "new_content": content, "text_type": text_type}

    result = conn.safe_call(_set)
    if result["success"]:
        return ToolResult.ok(f"文字已替换: '{result['result']['old_content']}' → '{content}'", **result["result"])
    return ToolResult.fail(result.get("error", "替换文字失败"))


def set_text_style(
    shape_id: str,
    font: str = "",
    size: float = 0,
    bold: bool = False,
    italic: bool = False,
    alignment: str = "",
) -> ToolResult:
    """设置文字形状的样式：字体、字号、粗体、斜体、对齐。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _style():
        shape = _find_text_shape(shape_id)
        if shape is None:
            raise ValueError(f"未找到文字形状: {shape_id}")
        changes = {}
        text = shape.Text
        if font:
            _set_text_font(text, font)
            changes["font"] = font
        if size > 0:
            _set_text_size(text, size)
            changes["size"] = size
        if bold:
            _set_text_bold(text, True)
            changes["bold"] = True
        if italic:
            try:
                text.FontProperties.Italic = True
                changes["italic"] = True
            except Exception:
                pass
        if alignment and alignment in _ALIGNMENT_MAP:
            _set_text_alignment(text, _ALIGNMENT_MAP[alignment])
            changes["alignment"] = alignment
        if not changes:
            raise ValueError("未指定任何样式变更")
        return {"shape_id": shape_id, "changes": changes}

    result = conn.safe_call(_style)
    if result["success"]:
        changes = result["result"]["changes"]
        return ToolResult.ok(f"文字样式已更新: {changes}", **result["result"])
    return ToolResult.fail(result.get("error", "设置文字样式失败"))


def fit_text_to_frame(shape_id: str) -> ToolResult:
    """将段文字自适应到文本框大小（仅对段落文字有效）。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _fit():
        shape = _find_text_shape(shape_id)
        if shape is None:
            raise ValueError(f"未找到文字形状: {shape_id}")
        if shape.Text.Type not in _PARAGRAPH_TEXT_TYPES:
            raise ValueError(f"只能对段落文字使用自适应，当前类型: {shape.Text.Type}")
        shape.Text.FitTextToFrame = True
        return {"shape_id": shape_id, "fitted": True}

    result = conn.safe_call(_fit)
    if result["success"]:
        return ToolResult.ok(f"文字已自适应到文本框", **result["result"])
    return ToolResult.fail(result.get("error", "文字自适应失败"))


def check_text_overflow(shape_id: str) -> ToolResult:
    """检查文字是否超出文本框（溢出）。返回溢出状态。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _check():
        shape = _find_text_shape(shape_id)
        if shape is None:
            raise ValueError(f"未找到文字形状: {shape_id}")
        text_type = shape.Text.Type
        overflowing = False
        if text_type in _PARAGRAPH_TEXT_TYPES:
            try:
                overflowing = shape.Text.Overflows
            except Exception:
                try:
                    overflowing = shape.Text.IsOverflowing
                except Exception:
                    pass
        content_length = 0
        content_length = len(_get_text_content(shape.Text))
        return {
            "shape_id": shape_id,
            "overflowing": overflowing,
            "text_type": "paragraph" if text_type in _PARAGRAPH_TEXT_TYPES else "artistic",
            "content_length": content_length,
        }

    result = conn.safe_call(_check)
    if result["success"]:
        status = "溢出" if result["result"]["overflowing"] else "正常"
        return ToolResult.ok(f"文字状态: {status}", **result["result"])
    return ToolResult.fail(result.get("error", "检查文字溢出失败"))


def convert_text_to_curves(shape_id: str) -> ToolResult:
    """将文字转换为曲线（印前必须操作，防止字体依赖）。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _convert():
        shape = _find_text_shape(shape_id)
        if shape is None:
            raise ValueError(f"未找到文字形状: {shape_id}")
        shape.ConvertToCurves()
        return {"shape_id": shape_id, "converted": True}

    result = conn.safe_call(_convert)
    if result["success"]:
        return ToolResult.ok(f"文字已转曲: {shape_id}", **result["result"])
    return ToolResult.fail(result.get("error", "文字转曲失败"))


def create_text_frame(x: float, y: float, width: float, height: float, text: str) -> ToolResult:
    """创建段落文本框。返回形状 ID。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _create():
        doc = conn.app.ActiveDocument
        doc.Unit = _CDR_MILLIMETER
        layer = doc.ActivePage.ActiveLayer
        left, top = x, y
        right, bottom = x + width, y + height
        shape = layer.CreateParagraphText(
            left, top, right, bottom, _normalize_multiline(text),
            CharSet=_GB2312_CHARSET, Font=_DEFAULT_CJK_FONT,
        )
        _apply_default_text_style(shape, height)
        shape.Name = f"text_{shape.StaticID}"
        return {
            "shape_id": str(shape.StaticID),
            "name": shape.Name,
            "width": width,
            "height": height,
            "x": x,
            "y": y,
            "content": text,
        }

    result = conn.safe_call(_create)
    if result["success"]:
        return ToolResult.ok(f"文本框创建成功: {width}×{height}", **result["result"])
    return ToolResult.fail(result.get("error", "创建文本框失败"))
