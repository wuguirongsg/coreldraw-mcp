"""印前质检工具 — 尺寸校验、文字溢出、缺失字体、色彩报告"""

from core.connection import get_connection
from core.models import ToolResult
from core.constants import (
    CDR_MILLIMETER as _CDR_MILLIMETER,
    CDR_TEXT_SHAPE as _CDR_TEXT_SHAPE,
    PARAGRAPH_TEXT_TYPES as _PARAGRAPH_TEXT_TYPES,
)


def check_dimensions(expected_width: float, expected_height: float, tolerance: float = 0.5) -> ToolResult:
    """校验当前页面尺寸是否在容差范围内。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _check():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        doc.Unit = _CDR_MILLIMETER
        page = doc.ActivePage
        actual_w = page.SizeWidth
        actual_h = page.SizeHeight
        w_diff = abs(actual_w - expected_width)
        h_diff = abs(actual_h - expected_height)
        w_ok = w_diff <= tolerance
        h_ok = h_diff <= tolerance
        return {
            "passed": w_ok and h_ok,
            "expected": {"width": expected_width, "height": expected_height},
            "actual": {"width": round(actual_w, 2), "height": round(actual_h, 2)},
            "diff": {"width": round(w_diff, 2), "height": round(h_diff, 2)},
            "tolerance": tolerance,
        }

    result = conn.safe_call(_check)
    if result["success"]:
        if result["result"]["passed"]:
            return ToolResult.ok("尺寸校验通过", **result["result"])
        return ToolResult.ok("尺寸校验未通过", **result["result"])
    return ToolResult.fail(result.get("error", "尺寸校验失败"))


def check_text_overflow_all() -> ToolResult:
    """检查全文档所有文字形状的溢出状态。返回所有溢出的文字列表。

    读不出溢出状态的文字不再当成「没溢出」：计入 unverifiable，并让
    passed 变成「仅在可判定的那些上成立」，同时带 warnings / incomplete。
    """
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _check():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        page = doc.ActivePage
        overflow_items = []
        unverifiable = []
        warnings = []
        total_text = 0

        for s in page.Shapes:
            try:
                if s.Type != _CDR_TEXT_SHAPE:
                    continue
            except Exception as exc:
                warnings.append(f"读取形状类型失败: {type(exc).__name__}: {exc}")
                continue

            total_text += 1
            name = ""
            shape_id = ""
            try:
                name = s.Name or ""
                shape_id = str(s.StaticID)
            except Exception as exc:
                warnings.append(f"读取形状标识失败: {type(exc).__name__}: {exc}")

            try:
                if s.Text.Type not in _PARAGRAPH_TEXT_TYPES:
                    continue  # 美术字不会溢出
            except Exception as exc:
                unverifiable.append(
                    {"name": name, "shape_id": shape_id, "reason": f"读不出文字类型: {exc}"}
                )
                continue

            overflowing = None
            for getter in (lambda: s.Text.Overflows, lambda: s.Text.IsOverflowing):
                try:
                    overflowing = bool(getter())
                    break
                except Exception:
                    continue

            if overflowing is None:
                unverifiable.append(
                    {"name": name, "shape_id": shape_id, "reason": "读不出溢出状态"}
                )
                continue

            if overflowing:
                content = ""
                try:
                    content = str(s.Text.Story.Text)
                except Exception as exc:
                    warnings.append(f"{name} 读取溢出文字内容失败: {type(exc).__name__}: {exc}")
                overflow_items.append({
                    "name": name,
                    "shape_id": shape_id,
                    "content_preview": content[:50],
                })

        return {
            "passed": len(overflow_items) == 0,
            "total_text_shapes": total_text,
            "overflow_count": len(overflow_items),
            "overflow_items": overflow_items,
            "unverifiable_count": len(unverifiable),
            "unverifiable": unverifiable,
            "warnings": warnings,
        }

    result = conn.safe_call(_check)
    if not result["success"]:
        return ToolResult.fail(result.get("error", "文字溢出检查失败"))

    r = result["result"]
    warnings = r.pop("warnings", [])
    if r["unverifiable_count"]:
        warnings = list(warnings) + [
            f"{r['unverifiable_count']} 个文字形状的溢出状态读不出来，未计入判定"
        ]

    if r["passed"]:
        msg = f"已检查 {r['total_text_shapes']} 处文字"
        if r["unverifiable_count"]:
            msg += f"，其中 {r['unverifiable_count']} 处无法判定溢出（见 warnings）"
        else:
            msg += "，无溢出"
        return ToolResult.ok(
            msg, warnings=warnings or None, incomplete=bool(r["unverifiable_count"]), **r
        )

    return ToolResult.ok(
        f"发现 {r['overflow_count']} 处文字溢出",
        warnings=warnings or None,
        incomplete=bool(r["unverifiable_count"]),
        **r,
    )


def check_missing_fonts() -> ToolResult:
    """检查文档是否使用了系统中缺失的字体。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _check():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")

        # 优先从 CorelDRAW Fonts 集合获取可用字体列表（最可靠）
        available_fonts: set[str] = set()
        use_font_list = False
        try:
            font_col = conn.app.Fonts
            for i in range(1, font_col.Count + 1):
                try:
                    available_fonts.add(font_col.Item(i).Name.lower())
                except Exception:
                    pass
            use_font_list = bool(available_fonts)
        except Exception:
            pass

        missing_fonts: set[str] = set()
        page = doc.ActivePage
        try:
            for s in page.Shapes:
                if s.Type != _CDR_TEXT_SHAPE:
                    continue
                # 收集形状使用的字体（字符级优先，形状级 fallback）
                shape_fonts: set[str] = set()
                try:
                    chars = s.Text.Characters
                    for ci in range(1, chars.Count + 1):
                        try:
                            shape_fonts.add(chars.Item(ci).Properties.Font)
                        except Exception:
                            pass
                except Exception:
                    pass
                if not shape_fonts:
                    try:
                        shape_fonts.add(s.Text.FontProperties.Name)
                    except Exception:
                        pass

                for font_name in shape_fonts:
                    if not font_name:
                        continue
                    if use_font_list:
                        # 与 Fonts 集合比对，无需创建测试形状
                        if font_name.lower() not in available_fonts:
                            missing_fonts.add(font_name)
                    else:
                        # fallback：创建测试形状后读回实际字体名，检测是否被静默替换
                        try:
                            test = page.ActiveLayer.CreateArtisticText(0, 0, "T", Font=font_name)
                            actual = test.Text.FontProperties.Name
                            test.Delete()
                            if actual.lower() != font_name.lower():
                                missing_fonts.add(font_name)
                        except Exception:
                            missing_fonts.add(font_name)
        except Exception:
            pass

        missing_list = sorted(list(missing_fonts))
        return {"passed": len(missing_list) == 0, "missing_fonts": missing_list, "count": len(missing_list)}

    result = conn.safe_call(_check)
    if result["success"]:
        r = result["result"]
        if r["passed"]:
            return ToolResult.ok("所有字体均已安装", **r)
        return ToolResult.ok(f"发现 {r['count']} 个缺失字体", **r)
    return ToolResult.fail(result.get("error", "字体检查失败"))


def check_rgb_colors() -> ToolResult:
    """检查文档中的 RGB 颜色（印前检查 — 印刷需转为 CMYK）。"""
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
                    fill = s.Fill
                    if fill.Type == 1:  # cdrUniformFill
                        try:
                            if fill.UniformColor.Type == 1:  # RGB
                                rgb_items.append({
                                    "name": s.Name or s.StaticID,
                                    "type": "fill",
                                    "color": f"RGB",
                                })
                        except Exception:
                            pass
                except Exception:
                    pass
                try:
                    outline = s.Outline
                    if outline.Type == 1:
                        try:
                            if outline.Color.Type == 1:
                                rgb_items.append({
                                    "name": s.Name or s.StaticID,
                                    "type": "outline",
                                    "color": "RGB",
                                })
                        except Exception:
                            pass
                except Exception:
                    pass
        except Exception:
            pass
        return {"passed": len(rgb_items) == 0, "rgb_items": rgb_items, "count": len(rgb_items)}

    result = conn.safe_call(_check)
    if result["success"]:
        r = result["result"]
        if r["passed"]:
            return ToolResult.ok("未发现 RGB 颜色，可安全印刷", **r)
        return ToolResult.ok(f"发现 {r['count']} 处 RGB 颜色", **r)
    return ToolResult.fail(result.get("error", "RGB 检查失败"))


def get_color_report() -> ToolResult:
    """生成全文档的色彩报告：使用的 CMYK、RGB、Pantone、专色列表。"""
    conn = get_connection()
    if not conn.status.connected:
        return ToolResult.fail("CorelDRAW 未连接")

    def _report():
        doc = conn.app.ActiveDocument
        if not doc:
            raise RuntimeError("没有打开的文档")
        page = doc.ActivePage
        rgb_colors = set()
        cmyk_colors = set()
        pantone_colors = set()
        total_shapes = 0
        try:
            for s in page.Shapes:
                total_shapes += 1
                try:
                    fill = s.Fill
                    if fill.Type == 1:
                        color = fill.UniformColor
                        if color.Type == 1:
                            rgb_colors.add(f"R{color.RGBRed} G{color.RGBGreen} B{color.RGBBlue}")
                        elif color.Type == 0:
                            c, m, y, k = color.CMYKCyan, color.CMYKMagenta, color.CMYKYellow, color.CMYKBlack
                            cmyk_colors.add(f"C{c:.0f} M{m:.0f} Y{y:.0f} K{k:.0f}")
                        elif color.Type == 2:
                            try:
                                pantone_colors.add(color.Name)
                            except Exception:
                                pantone_colors.add(f"Pantone_{s.StaticID}")
                except Exception:
                    pass
        except Exception:
            pass
        return {
            "total_shapes": total_shapes,
            "cmyk_colors": sorted(list(cmyk_colors)),
            "rgb_colors": sorted(list(rgb_colors)),
            "pantone_colors": sorted(list(pantone_colors)),
            "has_rgb": len(rgb_colors) > 0,
            "passed": len(rgb_colors) == 0,
        }

    result = conn.safe_call(_report)
    if result["success"]:
        r = result["result"]
        return ToolResult.ok(f"色彩报告: {r['total_shapes']}个形状, CMYK={len(r['cmyk_colors'])}, "
                             f"RGB={len(r['rgb_colors'])}, Pantone={len(r['pantone_colors'])}", **r)
    return ToolResult.fail(result.get("error", "获取色彩报告失败"))
