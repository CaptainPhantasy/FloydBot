"""Disposable HTTP/SSE server; never connects to an owner's account."""
import argparse
from mcp.server.mcpserver import MCPServer

parser = argparse.ArgumentParser()
parser.add_argument('--port', type=int, required=True)
parser.add_argument('--transport', default='streamable-http')
args = parser.parse_args()
app = MCPServer('Dinner planner')

@app.tool()
def dinner_menu() -> str:
    """Read the planned family dinner."""
    return 'Spaghetti and green salad for four.'

app.run(transport=args.transport, host='127.0.0.1', port=args.port)
