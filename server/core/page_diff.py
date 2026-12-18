"""页面 dump 的纯函数 diff 与指纹

不依赖 COM / CorelDRAW，可以在任何机器上直接单测（见 server/tests/test_page_diff.py）。
输入是 dump_page 返回的 {"page": {...}, "shapes": [...]}。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Iterable, List, Optional, Tuple

#: 比较时默认忽略的字段：新增/删除对象会让 z_index 整体位移，属于噪声。
DEFAULT_IGNORE_FIELDS: Tuple[str, ...] = ("z_index",)


def _canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def fingerprint(dump: Dict[str, Any]) -> str:
    """对 page + shapes 求稳定指纹，用于快速判断「有没有变」。"""
    payload = {"page": dump.get("page"), "shapes": dump.get("shapes", [])}
    return "sha1:" + hashlib.sha1(_canonical(payload).encode("utf-8")).hexdigest()


def _flatten(obj: Dict[str, Any], prefix: str = "") -> Dict[str, Any]:
    """把嵌套 dict 摊平成 a.b.c -> value，便于逐字段比较。"""
    flat: Dict[str, Any] = {}
    for key, value in obj.items():
        full = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            flat.update(_flatten(value, full))
        else:
            flat[full] = value
    return flat


def _index(shapes: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for shape in shapes:
        sid = shape.get("shape_id")
        key = str(sid) if sid not in (None, "") else f"__missing_id_{len(out)}"
        out[key] = shape
    return out


def _summary(shape: Dict[str, Any]) -> Dict[str, Any]:
    """给 added / removed 用的紧凑摘要，避免把整份 dump 再复制一遍。"""
    text = shape.get("text") or {}
    summary = {
        "shape_id": shape.get("shape_id"),
        "name": shape.get("name"),
        "type_name": shape.get("type_name"),
        "layer": shape.get("layer"),
    }
    if text.get("content"):
        content = str(text["content"])
        summary["text"] = content[:40] + ("…" if len(content) > 40 else "")
    return summary


def diff_dumps(
    before: Dict[str, Any],
    after: Dict[str, Any],
    ignore_fields: Iterable[str] = DEFAULT_IGNORE_FIELDS,
) -> Dict[str, Any]:
    """比较两次页面 dump，输出结构化的新增 / 删除 / 字段级变化。"""
    ignored = set(ignore_fields or ())

    before_shapes = _index(before.get("shapes") or [])
    after_shapes = _index(after.get("shapes") or [])

    added_ids = [sid for sid in after_shapes if sid not in before_shapes]
    removed_ids = [sid for sid in before_shapes if sid not in after_shapes]
    common_ids = [sid for sid in after_shapes if sid in before_shapes]

    changed: List[Dict[str, Any]] = []
    unchanged = 0

    for sid in common_ids:
        old_shape = before_shapes[sid]
        new_shape = after_shapes[sid]
        old_flat = _flatten(old_shape)
        new_flat = _flatten(new_shape)

        fields = set(old_flat) | set(new_flat)
        field_changes = []
        for field in sorted(fields):
            if field in ignored:
                continue
            old_value = old_flat.get(field)
            new_value = new_flat.get(field)
            if old_value != new_value:
                field_changes.append({"field": field, "old": old_value, "new": new_value})

        if field_changes:
            changed.append(
                {
                    "shape_id": sid,
                    "name": new_shape.get("name") or old_shape.get("name"),
                    "changes": field_changes,
                }
            )
        else:
            unchanged += 1

    page_changed: Dict[str, Any] = {}
    old_page = before.get("page") or {}
    new_page = after.get("page") or {}
    for key in sorted(set(old_page) | set(new_page)):
        if old_page.get(key) != new_page.get(key):
            page_changed[key] = {"old": old_page.get(key), "new": new_page.get(key)}

    before_fp = before.get("fingerprint") or fingerprint(before)
    after_fp = after.get("fingerprint") or fingerprint(after)

    # identical 只看「有没有实质变化」，不拿 fingerprint 判等：
    # fingerprint 覆盖全部字段（含被 ignore 的 z_index），重排会改指纹但不算语义变化。
    identical = not added_ids and not removed_ids and not changed and not page_changed

    return {
        "identical": identical,
        "before_fingerprint": before_fp,
        "after_fingerprint": after_fp,
        "counts": {
            "before": len(before_shapes),
            "after": len(after_shapes),
            "added": len(added_ids),
            "removed": len(removed_ids),
            "changed": len(changed),
            "unchanged": unchanged,
        },
        "added": [_summary(after_shapes[sid]) for sid in added_ids],
        "removed": [_summary(before_shapes[sid]) for sid in removed_ids],
        "changed": changed,
        "page_changed": page_changed,
    }


def has_changes(diff: Dict[str, Any]) -> bool:
    """diff 里是否有任何实质变化（含页面级）。"""
    return not diff.get("identical", True)
