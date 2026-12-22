"""文档管理工具 — 打开模板、创建/保存/关闭文档、页面管理"""

from core.connection import get_connection
from core.constants import CDR_TEXT_SHAPE as _CDR_TEXT_SHAPE
from core.models import ToolResult
from core.tx import undo_steps

_CDR_MILLIMETER = 3
_UNIT_MAP = {"mm": _CDR_MILLIMETER, "cm": 4, "inch": 1, "pt": 14, "px": 5}


def _get_page_size(doc):
    """读取当前页面尺寸（mm）"""
    try:
        doc.Unit = _CDR_MILLIMETER
        page = doc.ActivePage
        return page.SizeWidth, page.SizeHeight
    except Exception:
        return 0.0, 0.0


def _get_page(doc, page_index: int):
    """Return a CorelDRAW page by 1-based index."""
    return doc.Pages(page_index)


def open_template(path: str) -> ToolResult:
    """打开 CDR 模板文件。path 为模板文件的绝对路径。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _open():
        import os
        if not os.path.isfile(path):
            raise FileNotFoundError(f"模板文件不存在: {path}")
        doc = conn.app.OpenDocument(path)
        doc.Unit = _CDR_MILLIMETER
        width, height = _get_page_size(doc)
        return {"path": path, "pages": doc.Pages.Count, "width": width, "height": height}

    result = conn.safe_call(_open)
    if result["success"]:
        return ToolResult.ok(f"模板已打开: {path}", **result["result"])
    return ToolResult.fail(result.get("error", "打开模板失败"))


def create_document(width: float, height: float, unit: str = "mm") -> ToolResult:
    """新建指定尺寸的 CorelDRAW 文档。width/height 为文档尺寸，unit 支持 mm/cm/inch/pt/px。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _create():
        doc = conn.app.CreateDocument()
        cdr_unit = _UNIT_MAP.get(unit.lower(), _CDR_MILLIMETER)
        doc.Unit = cdr_unit
        page = doc.ActivePage
        page.SetSize(width, height)
        return {"width": width, "height": height, "unit": unit, "pages": 1}

    result = conn.safe_call(_create)
    if result["success"]:
        return ToolResult.ok(f"新建文档: {width}×{height} {unit}", **result["result"])
    return ToolResult.fail(result.get("error", "创建文档失败"))


def save_document(path: str = "") -> ToolResult:
    """保存当前文档。path 为空时保存到原路径，否则另存为指定路径。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _save():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        if path:
            # CorelDRAW 类型库签名为 SaveAs(FileName, Options=0)。pywin32 gen_py 的
            # 默认 int 0 会被尝试转成 COM 对象而抛 "The Python instance can not be
            # converted to a COM object"；显式传 None 才会走默认选项并成功保存。
            doc.SaveAs(path, None)
            saved_path = path
        else:
            doc.Save()
            saved_path = doc.FilePath + doc.FileName if doc.FilePath else "未命名.cdr"
        return {"path": saved_path}

    result = conn.safe_call(_save)
    if result["success"]:
        return ToolResult.ok(f"文档已保存: {result['result']['path']}")
    return ToolResult.fail(result.get("error", "保存文档失败"))


def close_document() -> ToolResult:
    """关闭当前文档。如有未保存修改会提示。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _close():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        name = doc.FileName or "未命名"
        modified = doc.Modified if hasattr(doc, "Modified") else False
        doc.Close()
        return {"name": name, "had_unsaved_changes": modified}

    result = conn.safe_call(_close)
    if result["success"]:
        info = result["result"]
        msg = f"已关闭: {info['name']}"
        if info.get("had_unsaved_changes"):
            msg += "（如有未保存修改）"
        return ToolResult.ok(msg, **info)
    return ToolResult.fail(result.get("error", "关闭文档失败"))


def add_page() -> ToolResult:
    """在当前文档末尾添加一个新页面，并激活它。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _add():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        doc.AddPages(1)
        page = doc.Pages.Last
        page.Activate()
        width, height = _get_page_size(doc)
        return {"page_index": page.Index, "total_pages": doc.Pages.Count, "width": width, "height": height}

    result = conn.safe_call(_add)
    if result["success"]:
        return ToolResult.ok("已添加新页面", **result["result"])
    return ToolResult.fail(result.get("error", "添加页面失败"))


def set_page_size(width: float, height: float) -> ToolResult:
    """修改当前页面尺寸（mm）。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _set():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        doc.Unit = _CDR_MILLIMETER
        page = doc.ActivePage
        page.SetSize(width, height)
        return {"width": width, "height": height, "unit": "mm"}

    result = conn.safe_call(_set)
    if result["success"]:
        return ToolResult.ok(f"页面尺寸已设为: {width}×{height} mm", **result["result"])
    return ToolResult.fail(result.get("error", "设置页面尺寸失败"))


def get_document_info() -> ToolResult:
    """获取当前文档的状态信息：路径、页数、尺寸、形状数等。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _info():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        doc.Unit = _CDR_MILLIMETER
        page = doc.ActivePage
        width, height = _get_page_size(doc)

        shapes_count = 0
        text_shapes = 0
        try:
            shapes = page.Shapes
            shapes_count = shapes.Count
            for s in shapes:
                if s.Type == _CDR_TEXT_SHAPE:
                    text_shapes += 1
        except Exception:
            pass

        layers_info = []
        try:
            for layer in page.Layers:
                layers_info.append({
                    "name": layer.Name,
                    "visible": layer.Visible if hasattr(layer, "Visible") else True,
                    "editable": layer.Editable if hasattr(layer, "Editable") else True,
                })
        except Exception:
            pass

        return {
            "name": doc.FileName or "未命名",
            "path": doc.FilePath or "",
            "pages": doc.Pages.Count,
            "current_page": page.Index,
            "width": round(width, 2),
            "height": round(height, 2),
            "unit": "mm",
            "shapes_count": shapes_count,
            "text_shapes_count": text_shapes,
            "layers": layers_info,
        }

    result = conn.safe_call(_info)
    if result["success"]:
        return ToolResult.ok("文档信息获取成功", **result["result"])
    return ToolResult.fail(result.get("error", "获取文档信息失败"))


def list_all_text_shapes(page_index: int = 0, content_preview_len: int = 40) -> ToolResult:
    """列出当前文档指定页面的所有文字形状。
    返回每个形状的 name、shape_id、text_type（artistic/paragraph/curve）、
    writable（是否可通过 set_text_content 写入）、content_preview，
    以及位置和尺寸（x、y、width、height，单位 mm）。
    page_index=0 表示当前页，其他值为页码（从 1 起）。
    用于在批量合并前确认标题栏/占位符形状的真实 ID、位置和可写状态。
    """
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _list():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        if page_index == 0:
            page = doc.ActivePage
        else:
            page = _get_page(doc, page_index)

        items = []
        for s in page.Shapes:
            # 判断是否文字形状：cdrTextShape 快速路径，失败则 duck-typing
            is_text = False
            try:
                is_text = s.Type == _CDR_TEXT_SHAPE
            except Exception:
                pass
            if not is_text:
                try:
                    _ = s.Text.Story
                    is_text = True
                except Exception:
                    pass
            if not is_text:
                continue

            item = {"name": "", "shape_id": "", "text_type": "unknown",
                    "writable": False, "content_preview": "",
                    "x": 0.0, "y": 0.0, "width": 0.0, "height": 0.0}
            try:
                item["name"] = s.Name or ""
            except Exception:
                pass
            try:
                item["shape_id"] = str(s.StaticID)
            except Exception:
                pass
            try:
                item["x"] = round(s.PositionX, 2)
                item["y"] = round(s.PositionY, 2)
                item["width"] = round(s.SizeWidth, 2)
                item["height"] = round(s.SizeHeight, 2)
            except Exception:
                pass

            # 区分美术字 / 段落文字 / 已转曲
            try:
                t = s.Text
                story = t.Story
                item["writable"] = True
                item["content_preview"] = (story[:content_preview_len] + "…"
                                           if len(story) > content_preview_len else story)
                try:
                    item["text_type"] = "paragraph" if t.Type == 1 else "artistic"
                except Exception:
                    item["text_type"] = "artistic"
            except Exception:
                item["text_type"] = "curve"  # 已转曲，不可写
                item["writable"] = False

            items.append(item)

        writable = sum(1 for x in items if x["writable"])
        return {"page": page.Index, "total": len(items),
                "writable": writable, "shapes": items}

    result = conn.safe_call(_list)
    if result["success"]:
        r = result["result"]
        return ToolResult.ok(
            f"第{r['page']}页共 {r['total']} 个文字形状，{r['writable']} 个可写入",
            **r,
        )
    return ToolResult.fail(result.get("error", "列举文字形状失败"))


def add_guideline(position: float, orientation: str = "horizontal") -> ToolResult:
    """在当前页面添加辅助线。position 为辅助线位置（mm），orientation 为 horizontal 或 vertical。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _add():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        doc.Unit = _CDR_MILLIMETER
        page = doc.ActivePage
        orientation_lower = orientation.lower()
        if orientation_lower not in ("horizontal", "vertical"):
            raise ValueError("orientation 必须是 horizontal 或 vertical")

        try:
            if orientation_lower == "horizontal":
                guide = page.ActiveLayer.CreateGuide(0, position, page.SizeWidth, position)
            else:
                guide = page.ActiveLayer.CreateGuide(position, 0, position, page.SizeHeight)
        except Exception:
            try:
                guides = page.Guides
                if orientation_lower == "horizontal":
                    guide = guides.Add(position, 0)
                else:
                    guide = guides.Add(position, 90)
            except Exception:
                raise RuntimeError(f"无法添加 {orientation} 辅助线")

        data = {"position": position, "orientation": orientation_lower}
        try:
            data["shape_id"] = str(guide.StaticID)
        except Exception:
            pass
        return data

    result = conn.safe_call(_add)
    if result["success"]:
        return ToolResult.ok(f"已添加 {orientation} 辅助线: {position} mm", **result["result"])
    return ToolResult.fail(result.get("error", "添加辅助线失败"))


def switch_page(page_index: int) -> ToolResult:
    """切换到指定页面。page_index 为页码（从 1 起）。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _switch():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        if page_index < 1 or page_index > doc.Pages.Count:
            raise ValueError(f"页码 {page_index} 超出范围（1-{doc.Pages.Count}）")
        page = _get_page(doc, page_index)
        page.Activate()
        doc.Unit = _CDR_MILLIMETER
        width, height = _get_page_size(doc)
        return {"page_index": page_index, "width": width, "height": height}

    result = conn.safe_call(_switch)
    if result["success"]:
        return ToolResult.ok(f"已切换到第 {page_index} 页", **result["result"])
    return ToolResult.fail(result.get("error", "切换页面失败"))


def delete_page(page_index: int) -> ToolResult:
    """删除指定页面。page_index 为页码（从 1 起）。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _delete():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        if doc.Pages.Count <= 1:
            raise RuntimeError("无法删除最后一页")
        if page_index < 1 or page_index > doc.Pages.Count:
            raise ValueError(f"页码 {page_index} 超出范围（1-{doc.Pages.Count}）")
        page = _get_page(doc, page_index)
        page.Delete()
        return {"remaining_pages": doc.Pages.Count}

    result = conn.safe_call(_delete)
    if result["success"]:
        return ToolResult.ok(f"已删除第 {page_index} 页，剩余 {result['result']['remaining_pages']} 页", **result["result"])
    return ToolResult.fail(result.get("error", "删除页面失败"))



def undo_last_change(steps: int = 1) -> ToolResult:
    """撤销最近一次（或 N 次）写入操作。

    每次调用算一次撤销步数：组合型工具（populate_title_block、
    assemble_engineering_drawing、merge_record）内部的全部写入会合成一步，
    所以一次步骤就能把整批改动退掉。
    """
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _undo():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        return undo_steps(doc, steps)

    result = conn.safe_call(_undo)
    if not result["success"]:
        return ToolResult.fail(result.get("error", "撤销失败"))

    info = result["result"]
    if info["undone"] == 0:
        return ToolResult.fail(
            "撤销未生效（可能是可撤销记录为空，或文档已关闭保存）",
            warnings=info["errors"],
            **info,
        )
    incomplete = info["undone"] < info["requested"]
    message = f"已撤销 {info['undone']} 步" + (
        f"，另有 {info['requested'] - info['undone']} 步未能撤销" if incomplete else ""
    )
    return ToolResult.ok(
        message,
        warnings=info["errors"] or None,
        incomplete=incomplete,
        **info,
    )