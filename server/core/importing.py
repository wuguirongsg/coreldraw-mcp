"""CorelDRAW 文件导入兼容层。

导入方法在 Layer 上（``Layer.Import`` / ``Layer.ImportEx``），``Document`` 对象
没有 ``Import`` —— CorelDRAW 16.1 实测 ``AttributeError``，用户反馈 CorelDRAW 27
同样不存在（issue #4）。所有素材导入（SVG / 位图 / 条码 / QR / 设计稿）统一走这里。

- ``Filter=0``：按文件扩展名自动识别格式。
- ``Options`` 必须显式传 ``None``：pywin32 gencache 生成的签名默认 ``Options=0``，
  直接调用会抛 ``TypeError: The Python instance can not be converted to a COM object``。
"""


def import_into_document(doc, path: str):
    """把素材文件导入文档的当前活动图层，返回 ShapeRange（已 Finish）。"""
    layer = doc.ActiveLayer
    if layer is None:
        raise RuntimeError("当前文档没有活动图层，无法导入")
    imported = layer.ImportEx(path, 0, None)
    try:
        imported.Finish()
    except Exception:
        pass
    return imported
