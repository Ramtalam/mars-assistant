from mcp.server import MCPServer
from mcp.types import ToolAnnotations
app = MCPServer("demo")

@app.tool(annotations=ToolAnnotations(readOnlyHint=True))
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b

@app.tool()
def delete_note(name: str) -> str:
    """Delete a note."""
    return f"deleted {name}"

if __name__ == "__main__":
    app.run()
