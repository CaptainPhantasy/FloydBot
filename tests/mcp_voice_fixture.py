"""A stand-in voice MCP server: read-aloud returns a tiny audio clip, dictation returns fixed text."""
import asyncio
import base64
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp import types

CLIP = base64.b64encode(b'RIFF$\x00\x00\x00WAVEfmt ' + bytes(28)).decode()


async def tools(ctx, params):
    return types.ListToolsResult(tools=[
        types.Tool(name='text_to_speech', description='Speak text aloud',
                   input_schema={'type': 'object', 'properties': {'text': {'type': 'string'}, 'voice': {'type': 'string'}}, 'required': ['text']}),
        types.Tool(name='transcribe_audio', description='Turn a recording into text',
                   input_schema={'type': 'object', 'properties': {'file_path': {'type': 'string'}}, 'required': ['file_path']})])


async def call(ctx, params):
    if params.name == 'text_to_speech':
        return types.CallToolResult(content=[types.AudioContent(type='audio', data=CLIP, mime_type='audio/wav'),
                                             types.TextContent(type='text', text='spoke ' + str(len(params.arguments['text'])) + ' characters')])
    with open(params.arguments['file_path'], 'rb') as f:
        size = len(f.read())
    return types.CallToolResult(content=[types.TextContent(type='text', text='dictated words from ' + str(size) + ' bytes')])


async def main():
    server = Server('voice-fixture', on_list_tools=tools, on_call_tool=call)
    async with stdio_server() as (incoming, outgoing):
        await server.run(incoming, outgoing, server.create_initialization_options())


if __name__ == '__main__': asyncio.run(main())
