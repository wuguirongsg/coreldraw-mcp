"""文档事务 —— 把一段写操作包成 CorelDRAW 可撤销的单一命令组

官方对象模型（已核对 coreldraw.com SDK 文档）：
- Document.BeginCommandGroup(CommandGroupName)
- Document.EndCommandGroup()
- Document.Undo()

用法（必须在 conn.safe_call 的函数体内执行，也就是 COM STA 线程里）：

    doc = conn.app.OpenDocument(path)
    try:
        with document_transaction("populate_title_block") as tx:
            ... 写操作 ...
    except Exception:
        # tx.rolled_back 说明文档是否已经回到操作前
        raise

注意：事务只在文档仍然打开时有效。doc.Close() 之后撤销栈就没了，
所以「保存 / 关闭」必须放在 with 块之外、事务成功之后。
"""

from __future__ import annotations

from typing import Dict, List, Optional

from core.connection import get_connection


class DocumentTransaction:
    """上下文管理器：进入时开命令组，异常时撤销，正常退出时收起命令组。"""

    def __init__(self, label: str = "agent_edit", doc=None):
        self.label = label
        self.doc = doc
        self.group_started = False
        self.rolled_back = False
        self.rollback_error: Optional[str] = None
        self.warnings: List[str] = []

    # ---- 上下文协议 ----

    def __enter__(self) -> "DocumentTransaction":
        if self.doc is None:
            conn = get_connection()
            if not conn.status.connected:
                raise RuntimeError("CorelDRAW 未连接")
            self.doc = conn.app.ActiveDocument
        if self.doc is None:
            raise RuntimeError("没有打开的文档")

        try:
            self.doc.BeginCommandGroup(self.label)
            self.group_started = True
        except Exception as exc:  # 不支持命令组时仍继续，但必须说清
            self.warnings.append(
                f"BeginCommandGroup 不可用，本次写入无法整体撤销: {type(exc).__name__}: {exc}"
            )
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if self.group_started:
            try:
                self.doc.EndCommandGroup()
            except Exception as exc:
                self.group_started = False
                self.warnings.append(
                    f"EndCommandGroup 失败: {type(exc).__name__}: {exc}"
                )

        if exc_type is not None:
            self.rollback()

        return False  # 不吞异常，交给调用方处理

    # ---- 回滚 ----

    def rollback(self) -> bool:
        """尝试撤销本次命令组。返回是否成功；失败原因写进 rollback_error。"""
        if self.rolled_back:
            return True
        try:
            self.doc.Undo()
            self.rolled_back = True
            return True
        except Exception as exc:
            self.rollback_error = f"{type(exc).__name__}: {exc}"
            self.warnings.append(
                f"回滚失败，文档可能停留在半改状态: {self.rollback_error}"
            )
            return False

    # ---- 汇报 ----

    def report(self) -> Dict[str, object]:
        return {
            "transaction": self.label,
            "group_started": self.group_started,
            "rolled_back": self.rolled_back,
            "rollback_error": self.rollback_error,
            "warnings": list(self.warnings),
        }


def document_transaction(label: str = "agent_edit", doc=None) -> DocumentTransaction:
    """创建文档事务上下文管理器。"""
    return DocumentTransaction(label=label, doc=doc)


def undo_steps(doc, steps: int = 1) -> Dict[str, object]:
    """撤销 N 步，返回实际撤销数；不抛异常，失败原因写进 errors。"""
    requested = max(1, int(steps))
    done = 0
    errors: List[str] = []
    for i in range(requested):
        try:
            doc.Undo()
            done += 1
        except Exception as exc:
            errors.append(f"第 {i + 1} 次撤销失败: {type(exc).__name__}: {exc}")
            break
    return {"requested": requested, "undone": done, "errors": errors}
