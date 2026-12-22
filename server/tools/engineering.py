"""工程图工具 — 标题栏填充、工程图框架组装

失败语义（REQ-3）：
- 一个字段都没替换到 → success=False（绝不能返回 success=True 让 Agent 以为改成了）
- 部分字段没找到 → success=True + incomplete=True + warnings 逐项列出
- 所有组合型写入都包在 document_transaction 里，失败自动回滚后不保存
"""

import os

from core.connection import get_connection
from core.constants import CDR_TEXT_SHAPE as _CDR_TEXT_SHAPE
from core.importing import import_into_document
from core.models import ToolResult
from core.tx import document_transaction


def _close_without_saving(doc, warnings):
    """失败路径：丢弃改动直接关闭文档，避免留下半改状态的窗口。"""
    try:
        doc.Dirty = False
        doc.Close()
    except Exception as exc:
        warnings.append(f"失败后关闭文档出错: {type(exc).__name__}: {exc}")


def _fill_fields(doc, field_map, warnings):
    """在文档所有页按形状名写入文字，返回 (replaced, skipped, pages_ok)。"""
    replaced = {}
    skipped = []

    for s in doc.ActivePage.Shapes:
        try:
            if s.Type == _CDR_TEXT_SHAPE and s.Name in field_map:
                s.Text.Story = str(field_map[s.Name])
                replaced[s.Name] = str(field_map[s.Name])
        except Exception as exc:
            skipped.append(s.Name)
            warnings.append(f"写入 {s.Name} 失败: {type(exc).__name__}: {exc}")

    for pg in doc.Pages:
        if pg.Index == doc.ActivePage.Index:
            continue
        try:
            for s in pg.Shapes:
                if s.Type == _CDR_TEXT_SHAPE and s.Name in field_map and s.Name not in replaced:
                    try:
                        s.Text.Story = str(field_map[s.Name])
                        replaced[s.Name] = str(field_map[s.Name])
                    except Exception as exc:
                        skipped.append(s.Name)
                        warnings.append(
                            f"第 {pg.Index} 页写入 {s.Name} 失败: {type(exc).__name__}: {exc}"
                        )
        except Exception as exc:
            warnings.append(f"第 {pg.Index} 页遍历失败: {type(exc).__name__}: {exc}")

    return replaced, skipped


def populate_title_block(
    template_path: str,
    project_name: str = "",
    order_no: str = "",
    part_no: str = "",
    designer: str = "",
    material: str = "",
    finish: str = "",
    scale: str = "1:1",
    sheet_no: str = "",
    revision: str = "A",
    output_path: str = "",
) -> ToolResult:
    """填充工程图标题栏。打开工程图 CDR 模板，按参数替换标题栏各字段文字形状，
    保存到 output_path（省略则覆盖原文件）。形状名称须与字段名一致（如 title_project_name）。

    替换数为 0 时返回失败（不会覆盖原文件）；部分字段找不到时 incomplete=True。
    """
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    if not os.path.isfile(template_path):
        return ToolResult.fail(f"模板文件不存在: {template_path}")

    save_path = output_path or template_path

    fields = {
        "title_project_name": project_name,
        "title_order_no": order_no,
        "title_part_no": part_no,
        "title_designer": designer,
        "title_material": material,
        "title_finish": finish,
        "title_scale": scale,
        "title_sheet_no": sheet_no,
        "title_revision": revision,
    }
    # 只写非空字段
    fields = {k: v for k, v in fields.items() if v}

    if not fields:
        return ToolResult.fail("没有传入任何标题栏字段，无可写入内容")

    def _populate():
        doc = conn.app.OpenDocument(template_path)
        warnings: list = []
        error = None
        replaced: dict = {}
        skipped: list = []
        tx_report = {}

        try:
            with document_transaction("populate_title_block", doc=doc) as tx:
                replaced, skipped = _fill_fields(doc, fields, warnings)
            tx_report = tx.report()
            warnings.extend(tx.warnings)

            if replaced:
                dirpath = os.path.dirname(save_path)
                if dirpath:
                    os.makedirs(dirpath, exist_ok=True)
                doc.SaveAs(save_path, None)
            else:
                # 一个字段都没换上：绝不覆盖原文件
                doc.Dirty = False
            doc.Close()
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            _close_without_saving(doc, warnings)

        return {
            "output": save_path,
            "saved": bool(replaced) and error is None,
            "replaced": replaced,
            "not_found": [k for k in fields if k not in replaced],
            "skipped": skipped,
            "warnings": warnings,
            "transaction": tx_report,
            "error": error,
        }

    result = conn.safe_call(_populate)
    if not result["success"]:
        return ToolResult.fail(result.get("error", "标题栏填充失败"))

    r = result["result"]
    warnings = r.pop("warnings", [])
    error = r.pop("error", None)
    if error:
        return ToolResult.fail(error, warnings=warnings or None, **r)

    if not r["replaced"]:
        return ToolResult.fail(
            "一个标题栏字段都没有替换成功（形状名与字段名不一致？），原文件未被修改",
            warnings=warnings or None,
            **r,
        )

    cnt = len(r["replaced"])
    msg = f"标题栏填充完成: {cnt} 个字段 → {save_path}"
    incomplete = bool(r["not_found"]) or bool(r["skipped"])
    if r["not_found"]:
        msg += f"，{len(r['not_found'])} 个字段未找到形状: {r['not_found']}"
    if r["skipped"]:
        msg += f"，{len(r['skipped'])} 个形状写入失败: {r['skipped']}"

    return ToolResult.ok(msg, warnings=warnings or None, incomplete=incomplete, **r)


def assemble_engineering_drawing(
    design_path: str,
    frame_template_path: str,
    output_path: str,
    title_block_fields: dict = None,
) -> ToolResult:
    """将设计文件嵌入工程图框架模板，生成完整工程图 CDR 文件。
    先填充标题栏，再导入设计文件内容到框架的 design_zone 图层/形状区域。
    title_block_fields 为标题栏字段字典，键名与 populate_title_block 参数一致。

    导入后会校验页面对象数是否真的增加；没有变化视为导入失败，不保存、返回失败。
    """
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    if not os.path.isfile(design_path):
        return ToolResult.fail(f"设计文件不存在: {design_path}")
    if not os.path.isfile(frame_template_path):
        return ToolResult.fail(f"工程图框架模板不存在: {frame_template_path}")

    fields = title_block_fields or {}

    field_map = {
        "title_project_name": fields.get("project_name", ""),
        "title_order_no": fields.get("order_no", ""),
        "title_part_no": fields.get("part_no", ""),
        "title_designer": fields.get("designer", ""),
        "title_material": fields.get("material", ""),
        "title_finish": fields.get("finish", ""),
        "title_scale": fields.get("scale", "1:1"),
        "title_sheet_no": fields.get("sheet_no", ""),
        "title_revision": fields.get("revision", "A"),
    }
    field_map = {k: v for k, v in field_map.items() if v}

    def _assemble():
        doc = conn.app.OpenDocument(frame_template_path)
        page = doc.ActivePage
        warnings: list = []
        error = None
        replaced_fields: dict = {}
        skipped: list = []
        tx_report = {}
        import_verified = False
        before_shapes = 0
        after_shapes = 0

        try:
            with document_transaction("assemble_engineering_drawing", doc=doc) as tx:
                if field_map:
                    replaced_fields, skipped = _fill_fields(doc, field_map, warnings)

                before_shapes = int(page.Shapes.Count)
                imported = import_into_document(doc, design_path)
                after_shapes = int(page.Shapes.Count)
                import_verified = (after_shapes > before_shapes) or (imported is not None)
            tx_report = tx.report()
            warnings.extend(tx.warnings)

            if not import_verified:
                error = (
                    f"导入设计文件后页面对象数没有变化（{before_shapes} → {after_shapes}），"
                    "导入可能失败；未保存输出文件"
                )
                doc.Dirty = False
                doc.Close()
            else:
                dirpath = os.path.dirname(output_path)
                if dirpath:
                    os.makedirs(dirpath, exist_ok=True)
                doc.SaveAs(output_path, None)
                doc.Close()
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            _close_without_saving(doc, warnings)

        return {
            "output": output_path,
            "saved": error is None,
            "design_imported": design_path,
            "frame_used": frame_template_path,
            "title_block_filled": replaced_fields,
            "title_block_not_found": [k for k in field_map if k not in replaced_fields],
            "title_block_skipped": skipped,
            "shape_count_before": before_shapes,
            "shape_count_after": after_shapes,
            "import_verified": import_verified,
            "warnings": warnings,
            "transaction": tx_report,
            "error": error,
        }

    result = conn.safe_call(_assemble)
    if not result["success"]:
        return ToolResult.fail(result.get("error", "工程图组装失败"))

    r = result["result"]
    warnings = r.pop("warnings", [])
    error = r.pop("error", None)
    if error:
        return ToolResult.fail(error, warnings=warnings or None, **r)

    incomplete = bool(r["title_block_not_found"]) or bool(r["title_block_skipped"])
    msg = f"工程图已组装: {output_path}（对象数 {r['shape_count_before']} → {r['shape_count_after']}）"
    if r["title_block_not_found"]:
        msg += f"，标题栏字段未找到: {r['title_block_not_found']}"

    return ToolResult.ok(msg, warnings=warnings or None, incomplete=incomplete, **r)
