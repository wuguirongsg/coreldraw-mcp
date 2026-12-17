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
        str(Path(__file__).resolve().parent.parent / "logs" / "server.log"),
        rotation="10 MB",
        retention="7 days",
        level="DEBUG",
        format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function} - {message}",
    )


def register_tools():
    from tools import document, shapes, text, colors, layers, export, preflight, data_merge, templates, engineering, vision, jersey

    # document (8)
    mcp.add_tool(document.open_template)
    mcp.add_tool(document.create_document)
    mcp.add_tool(document.save_document)
    mcp.add_tool(document.close_document)
    mcp.add_tool(document.manage_page)
    mcp.add_tool(document.get_document_info)
    mcp.add_tool(document.list_all_text_shapes)
    mcp.add_tool(document.add_guideline)

    # shapes (17)
    mcp.add_tool(shapes.create_rectangle)
    mcp.add_tool(shapes.create_ellipse)
    mcp.add_tool(shapes.create_line)
    mcp.add_tool(shapes.import_file)
    mcp.add_tool(shapes.transform_shape)
    mcp.add_tool(shapes.boolean_operation)
    mcp.add_tool(shapes.convert_to_curves)
    mcp.add_tool(shapes.group_operation)
    mcp.add_tool(shapes.find_shapes)
    mcp.add_tool(shapes.align_shapes)
    mcp.add_tool(shapes.distribute_shapes)
    mcp.add_tool(shapes.set_z_order)
    mcp.add_tool(shapes.delete_shape)
    mcp.add_tool(shapes.powerclip)
    mcp.add_tool(shapes.rename_shape)
    mcp.add_tool(shapes.duplicate_shapes)
    mcp.add_tool(shapes.set_shape_locked)

    # text (5)
    mcp.add_tool(text.set_text_content)
    mcp.add_tool(text.get_text_content)
    mcp.add_tool(text.set_text_style)
    mcp.add_tool(text.check_text_overflow)
    mcp.add_tool(text.create_text)

    # colors (4)
    mcp.add_tool(colors.set_fill)
    mcp.add_tool(colors.set_outline)
    mcp.add_tool(colors.set_fountain_fill)
    mcp.add_tool(colors.set_transparency)

    # layers (1)
    mcp.add_tool(layers.manage_layer)

    # export (2)
    mcp.add_tool(export.export_file)
    mcp.add_tool(export.batch_export)

    # preflight (1)
    mcp.add_tool(preflight.preflight_check)

    # templates (1)
    mcp.add_tool(templates.query_templates)

    # engineering (1)
    mcp.add_tool(engineering.engineering_drawing)

    # data_merge (3)
    mcp.add_tool(data_merge.read_excel_data)
    mcp.add_tool(data_merge.merge_data)
    mcp.add_tool(data_merge.generate_code)

    # vision (1)
    mcp.add_tool(vision.view_canvas)

    # jersey (6)
    mcp.add_tool(jersey.scan_jersey_rows)
    mcp.add_tool(jersey.set_jersey_players)
    mcp.add_tool(jersey.set_jersey_material)
    mcp.add_tool(jersey.set_batch_mode)
    mcp.add_tool(jersey.set_batch_header)
    mcp.add_tool(jersey.manage_jersey_row)


def main():
    setup_logging()
    logger.info("启动 CorelDRAW Signage MCP Server...")

    if init_connection():
        logger.info("CorelDRAW 连接成功")
    else:
        logger.info("CorelDRAW 未运行，服务器已启动（将在 CorelDRAW 打开后自动连接）")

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