"""CorelDRAW 对象模型常量（仓库唯一来源）

取值来源（已核对官方 VBA 对象模型枚举文档）：

- cdrShapeType
  https://community.coreldraw.com/sdk/api/draw/17/e/cdrshapetype
  cdrCurveShape = 3 / cdrTextShape = 6 / cdrGroupShape = 7 / cdrBitmapShape = 5

- cdrTextType
  cdrArtisticText = 0 / cdrParagraphText = 1 /
  cdrFittedArtisticText = 2 / cdrFittedParagraphText = 3

历史坑：本仓库多个文件曾把 `_CDR_TEXT_SHAPE` 写成 3（那其实是 cdrCurveShape），
导致 `shape.Type == 3` 的文字判断匹配到曲线、匹配不到任何文字形状，
进而让标题栏填充 / 文字溢出检查 / 缺失字体检查全部静默失效。
所有形状类型判断一律从这里取常量，不要再写字面量。
"""

# ========== cdrShapeType ==========

CDR_NO_SHAPE = 0
CDR_RECTANGLE_SHAPE = 1
CDR_ELLIPSE_SHAPE = 2
CDR_CURVE_SHAPE = 3
CDR_POLYGON_SHAPE = 4
CDR_BITMAP_SHAPE = 5
CDR_TEXT_SHAPE = 6
CDR_GROUP_SHAPE = 7
CDR_SELECTION_SHAPE = 8
CDR_GUIDELINE_SHAPE = 9
CDR_BLEND_GROUP_SHAPE = 10
CDR_EXTRUDE_GROUP_SHAPE = 11
CDR_OLE_OBJECT_SHAPE = 12
CDR_CONTOUR_GROUP_SHAPE = 13
CDR_LINEAR_DIMENSION_SHAPE = 14
CDR_BEVEL_GROUP_SHAPE = 15
CDR_DROP_SHADOW_GROUP_SHAPE = 16
CDR_3D_OBJECT_SHAPE = 17
CDR_ARTISTIC_MEDIA_GROUP_SHAPE = 18
CDR_CONNECTOR_SHAPE = 19
CDR_MESH_FILL_SHAPE = 20
CDR_CUSTOM_SHAPE = 21
CDR_CUSTOM_EFFECT_GROUP_SHAPE = 22
CDR_SYMBOL_SHAPE = 23
CDR_HTML_FORM_OBJECT_SHAPE = 24
CDR_HTML_ACTIVE_OBJECT_SHAPE = 25
CDR_PERFECT_SHAPE = 26
CDR_EPS_SHAPE = 27

SHAPE_TYPE_NAMES = {
    CDR_NO_SHAPE: "none",
    CDR_RECTANGLE_SHAPE: "rectangle",
    CDR_ELLIPSE_SHAPE: "ellipse",
    CDR_CURVE_SHAPE: "curve",
    CDR_POLYGON_SHAPE: "polygon",
    CDR_BITMAP_SHAPE: "bitmap",
    CDR_TEXT_SHAPE: "text",
    CDR_GROUP_SHAPE: "group",
    CDR_SELECTION_SHAPE: "selection",
    CDR_GUIDELINE_SHAPE: "guideline",
    CDR_BLEND_GROUP_SHAPE: "blend_group",
    CDR_EXTRUDE_GROUP_SHAPE: "extrude_group",
    CDR_OLE_OBJECT_SHAPE: "ole_object",
    CDR_CONTOUR_GROUP_SHAPE: "contour_group",
    CDR_LINEAR_DIMENSION_SHAPE: "linear_dimension",
    CDR_BEVEL_GROUP_SHAPE: "bevel_group",
    CDR_DROP_SHADOW_GROUP_SHAPE: "drop_shadow_group",
    CDR_3D_OBJECT_SHAPE: "object_3d",
    CDR_ARTISTIC_MEDIA_GROUP_SHAPE: "artistic_media_group",
    CDR_CONNECTOR_SHAPE: "connector",
    CDR_MESH_FILL_SHAPE: "mesh_fill",
    CDR_CUSTOM_SHAPE: "custom",
    CDR_CUSTOM_EFFECT_GROUP_SHAPE: "custom_effect_group",
    CDR_SYMBOL_SHAPE: "symbol",
    CDR_PERFECT_SHAPE: "perfect_shape",
    CDR_EPS_SHAPE: "eps",
}


def shape_type_name(code) -> str:
    """把 cdrShapeType 数值转成语义标签；未知值返回 unknown_<code>。"""
    try:
        return SHAPE_TYPE_NAMES.get(int(code), f"unknown_{int(code)}")
    except (TypeError, ValueError):
        return "unknown"


# ========== cdrTextType ==========

CDR_ARTISTIC_TEXT = 0
CDR_PARAGRAPH_TEXT = 1
CDR_FITTED_ARTISTIC_TEXT = 2
CDR_FITTED_PARAGRAPH_TEXT = 3

#: 段落文字（可溢出）的两种类型
PARAGRAPH_TEXT_TYPES = (CDR_PARAGRAPH_TEXT, CDR_FITTED_PARAGRAPH_TEXT)

TEXT_TYPE_NAMES = {
    CDR_ARTISTIC_TEXT: "artistic",
    CDR_PARAGRAPH_TEXT: "paragraph",
    CDR_FITTED_ARTISTIC_TEXT: "fitted_artistic",
    CDR_FITTED_PARAGRAPH_TEXT: "fitted_paragraph",
}


def text_type_name(code) -> str:
    try:
        return TEXT_TYPE_NAMES.get(int(code), f"unknown_{int(code)}")
    except (TypeError, ValueError):
        return "unknown"


# ========== 其他（沿用现有代码约定） ==========

#: cdrUnit 中毫米的取值（现有工具一直使用 3）
CDR_MILLIMETER = 3

#: cdrFillType
CDR_NO_FILL = 0
CDR_UNIFORM_FILL = 1

#: Color.Type —— 沿用仓库既有约定（0=CMYK / 1=RGB / 2=专色），
#: 该组数值未在真机上逐项核对，读取时请以 type_code 为准。
CDR_COLOR_CMYK = 0
CDR_COLOR_RGB = 1
CDR_COLOR_SPOT = 2
