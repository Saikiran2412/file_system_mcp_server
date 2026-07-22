"""
File System MCP Server

MCP server exposing filesystem tools: list_directory, read_file,
write_file, search_files (search_files still TODO).

Run it with the MCP Inspector:
    npx @modelcontextprotocol/inspector uv run main.py
"""

import asyncio
from pathlib import Path

import mcp.server.stdio
import mcp.types as types
from mcp.server import NotificationOptions, Server
from mcp.server.models import InitializationOptions

# ---------------------------------------------------------------------------
# Sandbox root: every tool must resolve paths relative to this and refuse
# to touch anything outside it. This is the #1 production concern for a
# filesystem-access tool.
# ---------------------------------------------------------------------------
SANDBOX_ROOT = Path("./sandbox").resolve()
SANDBOX_ROOT.mkdir(exist_ok=True)

server = Server("fs-mcp-server")


def resolve_safe_path(user_path: str) -> Path:
    user_path = user_path.strip()
    candidate = SANDBOX_ROOT / user_path
    resolved = candidate.resolve()
    if not resolved.is_relative_to(SANDBOX_ROOT):
        raise ValueError(f"Path '{user_path}' escapes the sandbox")
    return resolved


# ---------------------------------------------------------------------------
# tools/list — this is the schema the LLM actually sees.
# ---------------------------------------------------------------------------
@server.list_tools()
async def handle_list_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="read_file",
            description=(
                "Reads and returns the full text content of a file. "
                "The path must be relative to the server's sandboxed root "
                "directory. Returns an error if the file does not exist, "
                "is not readable as text, or resolves outside the sandbox."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path to the file, e.g. 'notes/todo.txt'",
                    }
                },
                "required": ["path"],
            },
        ),
        types.Tool(
            name="list_directory",
            description=(
                "Lists the contents of a directory within the sandbox. "
                "Returns file and folder names, with folders marked so they "
                "can be told apart from files. If no path is given, lists the "
                "sandbox root directory."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": (
                            "Relative path to a subdirectory within the sandbox. "
                            "Optional — defaults to the sandbox root if omitted."
                        ),
                    }
                },
                "required": [],
            },
        ),
        types.Tool(
            name="write_file",
            description=(
                "Writes text content to a file within the sandbox. If the file "
                "already exists, it will only be overwritten if 'overwrite' is "
                "set to true — otherwise this returns an error to avoid "
                "accidental data loss. Missing parent directories are created "
                "automatically."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path to the file to write, e.g. 'notes/todo.txt'",
                    },
                    "content": {
                        "type": "string",
                        "description": "The full text content to write to the file.",
                    },
                    "overwrite": {
                        "type": "boolean",
                        "description": "Must be true to overwrite an existing file. Defaults to false.",
                    },
                },
                "required": ["path", "content"],
            },
        ),
        types.Tool(
            name="search_files",
            description=(
                "Searches for files within the sandbox, recursively through all "
                "subdirectories. Can match by filename pattern (e.g. '*.txt'), "
                "by text found inside file contents, or both — at least one of "
                "'pattern' or 'contains' must be given. Returns up to 100 matching "
                "file paths; if more exist, the result notes that matches were "
                "truncated."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                "pattern": {
                "type": "string",
                "description": "Glob pattern to match filenames against, e.g. '*.txt' or 'notes/*.md'.",
            },
            "contains": {
                "type": "string",
                "description": "Text to search for inside file contents (case-insensitive substring match).",
            },
        },
        "required": [],
    },
),
    ]


# ---------------------------------------------------------------------------
# tools/call — this is where the LLM's requested tool call actually
# executes. `arguments` is whatever JSON the LLM sent — never trust it
# blindly.
# ---------------------------------------------------------------------------
@server.call_tool()
async def handle_call_tool(
    name: str, arguments: dict | None
) -> list[types.TextContent]:
    if name == "read_file":
        if not arguments or "path" not in arguments:
            return [types.TextContent(type="text", text="Error: 'path' argument is required")]

        try:
            safe_path = resolve_safe_path(arguments["path"])
        except ValueError as e:
            return [types.TextContent(type="text", text=f"Error: {e}")]

        if not safe_path.exists():
            return [types.TextContent(type="text", text=f"Error: file '{arguments['path']}' does not exist")]

        if not safe_path.is_file():
            return [types.TextContent(type="text", text=f"Error: '{arguments['path']}' is not a file")]

        try:
            content = safe_path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            return [types.TextContent(type="text", text=f"Error: '{arguments['path']}' is not readable as text")]

        return [types.TextContent(type="text", text=content)]

    elif name == "list_directory":
        raw_path = (arguments or {}).get("path", "")

        try:
            safe_path = resolve_safe_path(raw_path)
        except ValueError as e:
            return [types.TextContent(type="text", text=f"Error: {e}")]

        if not safe_path.exists():
            return [types.TextContent(type="text", text=f"Error: '{raw_path}' does not exist")]

        if not safe_path.is_dir():
            return [types.TextContent(type="text", text=f"Error: '{raw_path}' is not a directory")]

        entries = []
        for entry in sorted(safe_path.iterdir()):
            label = entry.name + "/" if entry.is_dir() else entry.name
            entries.append(label)

        if not entries:
            return [types.TextContent(type="text", text="(empty directory)")]

        return [types.TextContent(type="text", text="\n".join(entries))]

    elif name == "write_file":
        if not arguments or "path" not in arguments or "content" not in arguments:
            return [types.TextContent(type="text", text="Error: 'path' and 'content' are required")]

        overwrite = arguments.get("overwrite", False)

        try:
            safe_path = resolve_safe_path(arguments["path"])
        except ValueError as e:
            return [types.TextContent(type="text", text=f"Error: {e}")]

        if safe_path.exists() and not overwrite:
            return [types.TextContent(
                type="text",
                text=f"Error: '{arguments['path']}' already exists. Pass overwrite: true to replace it.",
            )]

        safe_path.parent.mkdir(parents=True, exist_ok=True)
        safe_path.write_text(arguments["content"], encoding="utf-8")

        return [types.TextContent(
            type="text",
            text=f"Wrote {len(arguments['content'])} characters to '{arguments['path']}'",
        )]
    elif name == "search_files":
        args = arguments or {}
        pattern = args.get("pattern")
        contains = args.get("contains")

        if not pattern and not contains:
            return [types.TextContent(
                type="text",
                text="Error: provide at least one of 'pattern' or 'contains'",
            )]

        glob_pattern = pattern if pattern else "*"
        matches = []
        truncated = False

        for candidate in sorted(SANDBOX_ROOT.rglob(glob_pattern)):
            if not candidate.is_file():
                continue

            if contains:
                try:
                    text = candidate.read_text(encoding="utf-8-sig")
                except (UnicodeDecodeError, PermissionError):
                    continue
                if contains.lower() not in text.lower():
                    continue

            if len(matches) >= 100:
                truncated = True
                break

            matches.append(str(candidate.relative_to(SANDBOX_ROOT)))

        if not matches:
            return [types.TextContent(type="text", text="No matching files found")]

        result_text = "\n".join(matches)
        if truncated:
            result_text += "\n\n(results truncated at 100 matches)"

        return [types.TextContent(type="text", text=result_text)]
    raise NotImplementedError(f"Unknown tool: {name}")


async def main():
    async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            InitializationOptions(
                server_name="fs-mcp-server",
                server_version="0.1.0",
                capabilities=server.get_capabilities(
                    notification_options=NotificationOptions(),
                    experimental_capabilities={},
                ),
            ),
        )


if __name__ == "__main__":
    asyncio.run(main())