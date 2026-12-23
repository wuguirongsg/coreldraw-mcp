"""批量原语 —— 把一串白名单内的画布写操作放进单个事务、一次调用执行

为什么需要它：MCP 的每次工具调用都是一次 JSON-RPC 往返。还原一张 194 个形状的
门牌技术图纸要 393 次调用 —— 往返成本在协议层，不在 CorelDRAW 层。batch_apply
把同一批操作压成 1 次调用，同时保住「单个撤销单元、失败整体回滚」的语义。

为什么不做任意代码执行（run_script / exec_python）：MCP 工具按工具粒度授权
（read / write / external），一个能跑任意 Python 的工具会绕过所有档位，也没法
在开工前预检。这里只接受白名单里的既有工具名，所有校验在碰文档之前完成。

用法：
    batch_apply(ops=[
        {"op": "create_rectangle", "args": {"x": 44.3, "y": 270, "width": 289, "height": 0.5}},
        {"op": "set_fill_cmyk", "args": {"c": 0, "m": 0, "y": 0, "k": 100, "shape_id": "$0.shape_id"}},
    ])

- args 里形如 "$<index>.shape_id" 的字符串，替换成第 index 条 op 返回的 data.shape_id
  （只能引用更早的 op；要写以 $ 开头的字面量用 "$$" 转义）
- 全部 op 在同一个 CorelDRAW 命令组（document_transaction）里执行
- stop_on_error=True（默认）：任一 op 失败 → 整批撤销，success=False
- stop_on_error=False：继续跑完，成功项保留，结果带 incomplete=True 与 warnings
- include_data=False 时逐条结果只回 shape_id（大批量建议关掉，避免响应过长）
"""

from __future__ import annotations

import inspect
import re
from typing import Any, Dict, List, Optional, Tuple

from core.connection import get_connection
from core.models import ToolResult
from core.tx import document_transaction
from tools import colors, data_merge, layers, shapes, text

#: 白名单：只允许「改当前文档画布内容」的工具 + 只读的形状查找。
#: 刻意排除，理由见下：
#:   - document 生命周期（create_document / open_template / save_document /
#:     close_document / 页面增删切换 / set_page_size）：会切文档或落盘，打断「一个文档一个事务」
#:   - 导出（export_* / batch_export）与批处理合并（merge_record / batch_merge /
#:     assemble_engineering_drawing / populate_title_block / read_excel_data）：跨文档或出事务边界
#:   - 内省（dump_page / diff_page / get_document_info / check_*）与 undo_last_change：
#:     批处理里读页面是另一件事，撤销要放在批处理外面
_BATCHABLE = {
    # shapes
    "create_rectangle": shapes.create_rectangle,
    "create_ellipse": shapes.create_ellipse,
    "create_line": shapes.create_line,
    "import_svg": shapes.import_svg,
    "import_image": shapes.import_image,
    "set_shape_size": shapes.set_shape_size,
    "set_shape_position": shapes.set_shape_position,
    "boolean_operation": shapes.boolean_operation,
    "convert_to_curves": shapes.convert_to_curves,
    "group_shapes": shapes.group_shapes,
    "find_shape_by_name": shapes.find_shape_by_name,
    "align_shapes": shapes.align_shapes,
    "distribute_shapes": shapes.distribute_shapes,
    "set_z_order": shapes.set_z_order,
    "delete_shape": shapes.delete_shape,
    "rotate_shape": shapes.rotate_shape,
    "ungroup_shapes": shapes.ungroup_shapes,
    "scale_shape": shapes.scale_shape,
    "powerclip": shapes.powerclip,
    # text
    "set_text_content": text.set_text_content,
    "set_text_style": text.set_text_style,
    "fit_text_to_frame": text.fit_text_to_frame,
    "convert_text_to_curves": text.convert_text_to_curves,
    "create_text_frame": text.create_text_frame,
    # colors
    "set_fill_cmyk": colors.set_fill_cmyk,
    "set_fill_rgb": colors.set_fill_rgb,
    "set_fill_pantone": colors.set_fill_pantone,
    "set_outline": colors.set_outline,
    "set_no_fill": colors.set_no_fill,
    "set_no_outline": colors.set_no_outline,
    "set_fountain_fill": colors.set_fountain_fill,
    "set_transparency": colors.set_transparency,
    # layers
    "create_layer": layers.create_layer,
    "assign_to_layer": layers.assign_to_layer,
    "set_layer_visible": layers.set_layer_visible,
    "lock_layer": layers.lock_layer,
    # 生成并导入的图形素材
    "generate_barcode": data_merge.generate_barcode,
    "generate_qrcode": data_merge.generate_qrcode,
}

_SIGS = {name: inspect.signature(fn) for name, fn in _BATCHABLE.items()}

#: "$12.shape_id" / "$12" —— 引用第 12 条 op 的结果字段
_REF_RE = re.compile(r"^\$(\d+)(?:\.([A-Za-z_][A-Za-z0-9_]*))?$")


class _BatchAbort(Exception):
    """内部信号：触发事务回滚用，不外泄。"""


def _iter_refs(value: Any):
    if isinstance(value, dict):
        for item in value.values():
            yield from _iter_refs(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_refs(item)
    elif isinstance(value, str) and not value.startswith("$$"):
        found = _REF_RE.match(value)
        if found:
            yield found


def _validate(ops: Any) -> List[str]:
    """开工前校验：只做静态检查，不触碰文档。"""
    if not isinstance(ops, list):
        return ['ops 必须是 [{"op": "工具名", "args": {...}}] 列表']
    errors: List[str] = []
    if not ops:
        return ["ops 不能为空"]
    for i, item in enumerate(ops):
        if not isinstance(item, dict):
            errors.append(f"[{i}] 每项必须是对象，含 op 与 args")
            continue
        extra = sorted(set(item) - {"op", "args"})
        if extra:
            errors.append(f"[{i}] 未知字段 {extra}（只接受 op / args）")
        name = item.get("op")
        if not isinstance(name, str) or name not in _BATCHABLE:
            errors.append(
                f"[{i}] op 不可用: {name!r}；批处理只接受白名单内工具，可用: {sorted(_BATCHABLE)}"
            )
            continue
        args = item.get("args") or {}
        if not isinstance(args, dict):
            errors.append(f"[{i}] args 必须是对象，收到 {type(args).__name__}")
            continue
        params = _SIGS[name].parameters
        accepts_any = any(p.kind is p.VAR_KEYWORD for p in params.values())
        unknown = sorted(k for k in args if k not in params)
        if unknown and not accepts_any:
            errors.append(f"[{i}] {name} 不接受参数 {unknown}；可用参数: {list(params)}")
        missing = [
            k
            for k, p in params.items()
            if p.default is p.empty
            and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)
            and k not in args
        ]
        if missing:
            errors.append(f"[{i}] {name} 缺少必填参数 {missing}")
        for ref in _iter_refs(args):
            if int(ref.group(1)) >= i:
                errors.append(
                    f"[{i}] 引用 {ref.group(0)} 无效：只能引用更早的 op（当前下标 {i}）"
                )
                break
    return errors


def _coerce(value: Any, annotation: Any) -> Any:
    """按参数注解做轻量归一化：JSON 来的 "3" / 3 要能对上 float / int / str。"""
    if value is None or annotation is inspect.Parameter.empty:
        return value
    try:
        if annotation is str:
            return value if isinstance(value, str) else str(value)
        if annotation is float:
            return value if isinstance(value, float) and not isinstance(value, bool) else float(value)
        if annotation is int:
            if isinstance(value, bool):
                return int(value)
            if isinstance(value, int):
                return value
            number = float(value)
            if number.is_integer():
                return int(number)
        if annotation is bool:
            if isinstance(value, str):
                return value.strip().lower() in ("1", "true", "yes", "y", "on")
            return bool(value)
    except Exception:
        return value  # 转换失败就原样交给工具函数报错，错误信息更贴近参数本身
    return value


def _resolve_args(value: Any, resolved: List[Dict[str, Any]]) -> Tuple[Any, Optional[str]]:
    """把参数里的 "$<index>.<key>" 替换成前面 op 返回的 data 字段。"""
    if isinstance(value, dict):
        out: Dict[str, Any] = {}
        for key, item in value.items():
            resolved_item, error = _resolve_args(item, resolved)
            if error:
                return None, error
            out[key] = resolved_item
        return out, None
    if isinstance(value, list):
        out_list: List[Any] = []
        for item in value:
            resolved_item, error = _resolve_args(item, resolved)
            if error:
                return None, error
            out_list.append(resolved_item)
        return out_list, None
    if isinstance(value, str):
        if value.startswith("$$"):
            return value[1:], None
        found = _REF_RE.match(value)
        if found:
            idx = int(found.group(1))
            if idx >= len(resolved):
                return None, f"引用 {value} 越界（此前只有 {len(resolved)} 条 op 结果）"
            data = resolved[idx]
            key = found.group(2)
            if key is None:
                return data, None
            if key not in data:
                have = ", ".join(sorted(str(k) for k in data)) or "无"
                return None, f"引用 {value} 取不到字段 {key!r}（第 {idx} 条 op 的返回字段: {have}）"
            return data[key], None
    return value, None


def batch_apply(
    ops: List[Dict[str, Any]],
    stop_on_error: bool = True,
    include_data: bool = True,
) -> ToolResult:
    """一次调用执行多条白名单写操作（同一 CorelDRAW 事务，可整体撤销）。

    Args:
        ops: [{"op": "工具名", "args": {...}}, ...]；args 里可用 "$<index>.shape_id"
            引用更早 op 的返回字段（见模块说明）。
        stop_on_error: True（默认）时任一 op 失败就整批回滚；False 时继续执行并标 incomplete。
        include_data: True（默认）回逐条完整 data；大批量（上百条）建议设 False，
            只回 shape_id，避免响应过长。

    Returns:
        data 含 applied / failed / failures / results / transaction / shape_count_before /
        shape_count_after；事务回滚时 success=False 且 error 指明失败 op 的下标与原因。
    """
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    errors = _validate(ops)
    if errors:
        return ToolResult.fail(
            "批次校验未通过，未执行任何操作: " + "；".join(errors[:6]),
            validation_errors=errors,
            whitelist=sorted(_BATCHABLE),
        )

    def _run() -> ToolResult:
        doc = conn.app.ActiveDocument if conn.app is not None else None
        if doc is None:
            return ToolResult.fail("没有打开的文档")
        try:
            count_before = int(doc.ActivePage.Shapes.Count)
        except Exception:
            count_before = None

        results: List[Dict[str, Any]] = []
        #: 第 i 条 op 返回的 data（失败为空 dict），供后续 "$i.xxx" 引用
        resolved: List[Dict[str, Any]] = []
        failures: List[Dict[str, Any]] = []
        abort: Optional[Dict[str, Any]] = None

        tx = document_transaction("batch_apply", doc=doc)
        try:
            with tx:
                for i, item in enumerate(ops):
                    name = str(item["op"])
                    args, resolve_error = _resolve_args(item.get("args") or {}, resolved)
                    if resolve_error:
                        entry = {"index": i, "op": name, "success": False, "error": resolve_error}
                        results.append(entry)
                        resolved.append({})
                        failures.append({"index": i, "op": name, "error": resolve_error})
                        if stop_on_error:
                            abort = failures[-1]
                            raise _BatchAbort(resolve_error)
                        continue

                    sig = _SIGS[name]
                    normalized = {
                        key: _coerce(value, sig.parameters[key].annotation)
                        for key, value in args.items()
                        if key in sig.parameters
                    }
                    try:
                        res = _BATCHABLE[name](**normalized)
                        ok = bool(res.success)
                        err_text = res.error or res.message or "未知错误"
                        data = res.data or {}
                        incomplete = bool(res.incomplete)
                        op_warnings = list(res.warnings or [])
                    except Exception as exc:  # 工具函数自身崩了，同样按 op 失败处理
                        ok = False
                        err_text = f"{type(exc).__name__}: {exc}"
                        data = {}
                        incomplete = False
                        op_warnings = []

                    if ok:
                        entry: Dict[str, Any] = {"index": i, "op": name, "success": True}
                        if include_data:
                            entry["data"] = data
                        elif data.get("shape_id"):
                            entry["shape_id"] = data["shape_id"]
                        if incomplete:
                            entry["incomplete"] = True
                        if op_warnings:
                            entry["warnings"] = op_warnings
                        results.append(entry)
                        resolved.append(data)
                    else:
                        entry = {"index": i, "op": name, "success": False, "error": err_text}
                        results.append(entry)
                        resolved.append({})
                        failures.append({"index": i, "op": name, "error": err_text})
                        if stop_on_error:
                            abort = failures[-1]
                            raise _BatchAbort(err_text)
        except _BatchAbort:
            pass

        try:
            count_after = int(doc.ActivePage.Shapes.Count)
        except Exception:
            count_after = None
        tx_report = tx.report()
        applied = sum(1 for entry in results if entry["success"])

        if abort is not None:
            return ToolResult.fail(
                f"批处理在第 {abort['index']} 条（{abort['op']}）失败，已整批回滚: {abort['error']}",
                msg="批次中止并回滚",
                applied=applied,
                failed_index=abort["index"],
                failed_op=abort["op"],
                rolled_back=tx.rolled_back,
                shape_count_before=count_before,
                shape_count_after=count_after,
                results=results,
                transaction=tx_report,
            )

        warnings: List[str] = list(tx.warnings)
        for failure in failures:
            warnings.append(f"[{failure['index']}] {failure['op']} 失败: {failure['error']}")
        for entry in results:
            if entry.get("warnings"):
                warnings.extend(f"[{entry['index']}] {w}" for w in entry["warnings"])
        incomplete = bool(failures) or any(entry.get("incomplete") for entry in results)

        if failures and applied == 0:
            return ToolResult.fail(
                f"批处理的 {len(ops)} 条 op 全部失败（未回滚，请按 warnings 核对文档）",
                warnings=warnings,
                applied=0,
                failed=len(failures),
                failures=failures,
                shape_count_before=count_before,
                shape_count_after=count_after,
                results=results,
                transaction=tx_report,
            )

        summary = f"批处理完成: {applied}/{len(ops)} 条成功"
        if failures:
            summary += f"，{len(failures)} 条失败"
        return ToolResult.ok(
            summary,
            warnings=warnings or None,
            incomplete=incomplete,
            applied=applied,
            failed=len(failures),
            failures=failures,
            shape_count_before=count_before,
            shape_count_after=count_after,
            results=results,
            transaction=tx_report,
        )

    wrapped = conn.safe_call(_run, _timeout=600.0)
    if not wrapped.get("success"):
        return ToolResult.fail(f"批处理执行失败: {wrapped.get('error')}")
    return wrapped["result"]
