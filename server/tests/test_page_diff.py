"""纯逻辑单测：页面 diff / 指纹 / ToolResult 语义

不依赖 CorelDRAW 与 COM，任何机器都能跑：

    python server/tests/test_page_diff.py
    python -m pytest server/tests/test_page_diff.py
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.page_diff import diff_dumps, fingerprint, has_changes  # noqa: E402


def _shape(shape_id, name="s", text="A", width=10.0, z=0, type_name="text"):
    return {
        "shape_id": shape_id,
        "name": name,
        "type_code": 6,
        "type_name": type_name,
        "layer": "Layer 1",
        "z_index": z,
        "bbox": {"left": 0.0, "top": 0.0, "width": width, "height": 5.0},
        "fill": {"type_code": 0, "kind": "none"},
        "outline": {"type_code": 0, "width": 0.0},
        "text": {"content": text, "font": "SimHei", "size": 12.0},
    }


def _dump(shapes, width=100.0, height=60.0):
    payload = {
        "page": {"index": 1, "name": "Page 1", "width": width, "height": height},
        "shapes": shapes,
    }
    payload["fingerprint"] = fingerprint(payload)
    return payload


def test_identical():
    before = _dump([_shape("1"), _shape("2", name="b", z=1)])
    after = _dump([_shape("1"), _shape("2", name="b", z=1)])
    diff = diff_dumps(before, after)
    assert diff["identical"] is True, diff
    assert has_changes(diff) is False
    assert diff["counts"] == {
        "before": 2, "after": 2, "added": 0, "removed": 0, "changed": 0, "unchanged": 2,
    }


def test_text_edit_is_detected():
    before = _dump([_shape("1", text="旧文字")])
    after = _dump([_shape("1", text="新文字")])
    diff = diff_dumps(before, after)
    assert diff["identical"] is False
    assert diff["counts"]["changed"] == 1
    fields = {c["field"]: c for c in diff["changed"][0]["changes"]}
    assert fields["text.content"]["old"] == "旧文字"
    assert fields["text.content"]["new"] == "新文字"


def test_added_and_removed():
    before = _dump([_shape("1"), _shape("2", name="b", z=1)])
    after = _dump([_shape("1"), _shape("3", name="c", z=1)])
    diff = diff_dumps(before, after)
    assert [s["shape_id"] for s in diff["added"]] == ["3"]
    assert [s["shape_id"] for s in diff["removed"]] == ["2"]
    assert diff["counts"]["added"] == 1 and diff["counts"]["removed"] == 1


def test_z_index_only_change_is_ignored():
    before = _dump([_shape("1", z=0), _shape("2", name="b", z=1)])
    after = _dump([_shape("1", z=1), _shape("2", name="b", z=0)])
    diff = diff_dumps(before, after)
    assert diff["counts"]["changed"] == 0, diff["changed"]
    assert diff["identical"] is True


def test_nested_field_change_is_reported_with_path():
    before = _dump([_shape("1", width=10.0)])
    after = _dump([_shape("1", width=25.0)])
    diff = diff_dumps(before, after)
    fields = {c["field"]: c for c in diff["changed"][0]["changes"]}
    assert "bbox.width" in fields
    assert fields["bbox.width"]["old"] == 10.0
    assert fields["bbox.width"]["new"] == 25.0


def test_page_size_change_is_reported():
    before = _dump([_shape("1")])
    after = _dump([_shape("1")], width=120.0)
    diff = diff_dumps(before, after)
    assert "width" in diff["page_changed"]
    assert diff["page_changed"]["width"] == {"old": 100.0, "new": 120.0}
    assert diff["identical"] is False


def test_fingerprint_is_stable_and_sensitive():
    a = _dump([_shape("1", text="A")])
    b = _dump([_shape("1", text="A")])
    c = _dump([_shape("1", text="B")])
    assert a["fingerprint"] == b["fingerprint"]
    assert a["fingerprint"] != c["fingerprint"]
    assert a["fingerprint"].startswith("sha1:")


def test_tool_result_warnings_and_incomplete():
    from core.models import ToolResult

    plain = ToolResult.ok("好了", count=1)
    assert plain.success is True and plain.incomplete is False and plain.warnings is None

    partial = ToolResult.ok("只做了一半", warnings=["b 字段没找到"], incomplete=True, count=1)
    assert partial.success is True
    assert partial.incomplete is True
    assert partial.warnings == ["b 字段没找到"]

    failed = ToolResult.fail("一个都没换成", warnings=["没有 shapes"])
    assert failed.success is False
    assert failed.incomplete is True
    assert failed.warnings == ["没有 shapes"]


def _run_all():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failures = []
    for fn in tests:
        try:
            fn()
            print(f"PASS  {fn.__name__}")
        except AssertionError as exc:
            failures.append((fn.__name__, exc))
            print(f"FAIL  {fn.__name__}: {exc}")
        except Exception as exc:  # noqa: BLE001
            failures.append((fn.__name__, exc))
            print(f"ERROR {fn.__name__}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - len(failures)}/{len(tests)} 通过")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(_run_all())
