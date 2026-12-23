"""纯逻辑单测：batch_apply 的白名单 / 前置校验 / 引用解析 / 类型归一化

不依赖 CorelDRAW 与 COM，任何机器都能跑：

    python server/tests/test_batch_validate.py
    python -m pytest server/tests/test_batch_validate.py
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from tools.batch import _BATCHABLE, _coerce, _resolve_args, _validate  # noqa: E402


def test_whitelist_excludes_lifecycle_and_export():
    for name in ("create_document", "open_template", "save_document", "close_document",
                 "export_pdf", "batch_export", "merge_record", "batch_merge",
                 "assemble_engineering_drawing", "dump_page", "undo_last_change"):
        assert name not in _BATCHABLE, f"{name} 不该在批处理白名单里"


def test_valid_ops_pass():
    ops = [
        {"op": "create_rectangle", "args": {"x": 1, "y": 2, "width": 3, "height": 4}},
        {"op": "set_fill_rgb", "args": {"shape_id": "$0.shape_id", "r": 10, "g": 20, "b": 30}},
    ]
    assert _validate(ops) == []


def test_rejects_non_whitelisted_op():
    errors = _validate([{"op": "save_document", "args": {"path": "x.cdr"}}])
    assert errors and "save_document" in errors[0]


def test_rejects_unknown_op():
    errors = _validate([{"op": "create_square", "args": {}}])
    assert errors and "create_square" in errors[0]


def test_rejects_unknown_arg():
    errors = _validate([{"op": "create_rectangle",
                         "args": {"x": 1, "y": 1, "width": 5, "height": 5, "colour": "red"}}])
    assert errors and "colour" in errors[0]


def test_rejects_missing_arg():
    errors = _validate([{"op": "create_rectangle", "args": {"x": 1, "y": 1, "width": 5}}])
    assert errors and "height" in errors[0]


def test_rejects_forward_ref():
    errors = _validate([
        {"op": "set_outline", "args": {"shape_id": "$1.shape_id", "width": 1}},
        {"op": "create_rectangle", "args": {"x": 1, "y": 1, "width": 5, "height": 5}},
    ])
    assert errors and "$1.shape_id" in errors[0]


def test_rejects_empty_and_non_list():
    assert _validate([]) == ["ops 不能为空"]
    assert _validate({"op": "x"}) and "列表" in _validate({"op": "x"})[0]


def test_resolve_shape_id_ref():
    args, error = _resolve_args({"shape_id": "$0.shape_id", "width": 1}, [{"shape_id": "12"}])
    assert error is None and args == {"shape_id": "12", "width": 1}


def test_resolve_nested_dict_and_list():
    resolved = [{"pts": ["a", "b"], "shape_id": "7"}]
    args, error = _resolve_args({"nested": {"id": "$0.shape_id"}, "names": ["$0.shape_id", "x"]}, resolved)
    assert error is None and args == {"nested": {"id": "7"}, "names": ["7", "x"]}


def test_resolve_escaped_dollar():
    args, error = _resolve_args({"text": "$$100"}, [])
    assert error is None and args == {"text": "$100"}


def test_resolve_missing_key_reports_fields():
    args, error = _resolve_args({"shape_id": "$0.nope"}, [{"shape_id": "1", "width": 3}])
    assert args is None and "nope" in error and "shape_id" in error


def test_resolve_out_of_range():
    args, error = _resolve_args({"shape_id": "$2.shape_id"}, [{}])
    assert args is None and "越界" in error


def test_coerce_basic_types():
    assert _coerce("3", float) == 3.0
    assert _coerce(3, str) == "3"
    assert _coerce(3.0, int) == 3
    assert _coerce("true", bool) is True
    assert _coerce("0", bool) is False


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
