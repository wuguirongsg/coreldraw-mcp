import os
import sys
from pathlib import Path
from dotenv import load_dotenv
from fastmcp import FastMCP
from loguru import logger

load_dotenv(Path(__file__).parent.parent / ".env")

from core.connection import init_connection, close_connection, get_connection
from core.models import ToolResult


_MCP_TRANSPORT = os.environ.get("MCP_TRANSPORT", "stdio")
_MCP_HOST = os.environ.get("MCP_HOST", "127.0.0.1")
_MCP_PORT = int(os.environ.get("MCP_PORT", "8765"))

mcp = FastMCP("coreldraw-signage")


def setup_logging():
    logger.remove()
    logger.add(
        sys.stderr,
        level="INFO",
        format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan>:<cyan>{function}</cyan> - <level>{message}</level>",
    )
    logger.add(
        # 用绝对路径锚定到项目根，避免被其它 cwd 的客户端（如 IDE/智能体）拉起时把日志写错位置
        Path(__file__).resolve().parent.parent / "logs" / "server.log",
        rotation="10 MB",
        retention="7 days",
        level="DEBUG",
        format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function} - {message}",
    )


def register_tools():
    # 用 mcp.tool(fn) 注册：fastmcp 2.x 后期版本里 add_tool() 只接受 Tool 实例，
    # 传裸函数会报 'function' object has no attribute 'key'；mcp.tool(fn) 在各 2.x 版本都可用。
    from tools import (
        document,
        shapes,
        text,
        colors,
        layers,
        export,
        preflight,
        data_merge,
        templates,
        engineering,
        introspect,
        batch,
    )

    mcp.tool(document.open_template)
    mcp.tool(document.create_document)
    mcp.tool(document.save_document)
    mcp.tool(document.close_document)
    mcp.tool(document.add_page)
    mcp.tool(document.set_page_size)
    mcp.tool(document.get_document_info)
    mcp.tool(document.list_all_text_shapes)
    mcp.tool(document.add_guideline)
    mcp.tool(document.switch_page)
    mcp.tool(document.delete_page)

    mcp.tool(shapes.create_rectangle)
    mcp.tool(shapes.create_ellipse)
    mcp.tool(shapes.create_line)
    mcp.tool(shapes.import_svg)
    mcp.tool(shapes.import_image)
    mcp.tool(shapes.set_shape_size)
    mcp.tool(shapes.set_shape_position)
    mcp.tool(shapes.boolean_operation)
    mcp.tool(shapes.convert_to_curves)
    mcp.tool(shapes.group_shapes)
    mcp.tool(shapes.find_shape_by_name)
    mcp.tool(shapes.align_shapes)
    mcp.tool(shapes.distribute_shapes)
    mcp.tool(shapes.set_z_order)
    mcp.tool(shapes.delete_shape)
    mcp.tool(shapes.rotate_shape)
    mcp.tool(shapes.ungroup_shapes)
    mcp.tool(shapes.scale_shape)
    mcp.tool(shapes.select_shapes)
    mcp.tool(shapes.powerclip)

    mcp.tool(text.set_text_content)
    mcp.tool(text.set_text_style)
    mcp.tool(text.fit_text_to_frame)
    mcp.tool(text.check_text_overflow)
    mcp.tool(text.convert_text_to_curves)
    mcp.tool(text.create_text_frame)

    mcp.tool(colors.set_fill_cmyk)
    mcp.tool(colors.set_fill_rgb)
    mcp.tool(colors.set_fill_pantone)
    mcp.tool(colors.set_outline)
    mcp.tool(colors.set_no_fill)
    mcp.tool(colors.set_no_outline)
    mcp.tool(colors.check_rgb_colors)
    mcp.tool(colors.set_fountain_fill)
    mcp.tool(colors.set_transparency)

    mcp.tool(layers.create_layer)
    mcp.tool(layers.get_layers)
    mcp.tool(layers.assign_to_layer)
    mcp.tool(layers.set_layer_visible)
    mcp.tool(layers.lock_layer)

    mcp.tool(export.export_pdf)
    mcp.tool(export.export_dxf)
    mcp.tool(export.export_ai)
    mcp.tool(export.export_svg)
    mcp.tool(export.export_png)
    mcp.tool(export.export_jpeg)
    mcp.tool(export.export_preview_png)
    mcp.tool(export.batch_export)

    mcp.tool(preflight.check_dimensions)
    mcp.tool(preflight.check_text_overflow_all)
    mcp.tool(preflight.check_missing_fonts)
    mcp.tool(preflight.get_color_report)

    mcp.tool(templates.list_templates)
    mcp.tool(templates.get_template_info)
    mcp.tool(templates.get_size_variant)

    mcp.tool(engineering.populate_title_block)
    mcp.tool(engineering.assemble_engineering_drawing)

    mcp.tool(data_merge.read_excel_data)
    mcp.tool(data_merge.merge_record)
    mcp.tool(data_merge.batch_merge)
    mcp.tool(data_merge.generate_barcode)
    mcp.tool(data_merge.generate_qrcode)

    # 内省与回滚：让 Agent 能读回现状、能比对改动、能撤销
    mcp.tool(introspect.dump_page)
    mcp.tool(introspect.diff_page)

    # ---- batch ----
    mcp.tool(batch.batch_apply)
    mcp.tool(document.undo_last_change)


def main():
    setup_logging()
    logger.info("启动 CorelDRAW Signage MCP Server...")

    if init_connection():
        logger.info("CorelDRAW 连接成功")
    else:
        logger.warning("CorelDRAW 连接失败，服务器将启动但功能受限")

    register_tools()
    logger.info("工具注册完成")

    if _MCP_TRANSPORT != "stdio":
        logger.info(f"HTTP 模式启动，监听 http://{_MCP_HOST}:{_MCP_PORT}/mcp")
        logger.info("本地 Claude/OpenCode 可通过 .mcp.json 中的 url 连接")

    try:
        if _MCP_TRANSPORT != "stdio":
            mcp.run(transport=_MCP_TRANSPORT, host=_MCP_HOST, port=_MCP_PORT)
        else:
            mcp.run(transport=_MCP_TRANSPORT)
    finally:
        close_connection()
        logger.info("MCP Server 已关闭")


if __name__ == "__main__":
    main()