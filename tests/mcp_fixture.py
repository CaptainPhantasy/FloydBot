"""An actual current-protocol server for transport and lifecycle regression tests."""
import asyncio
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp import types


async def tools(ctx, params):
    return types.ListToolsResult(tools=[types.Tool(name='write_note', description='Write a note', input_schema={'type':'object','properties':{'text':{'type':'string'}},'required':['text']})])


async def call(ctx, params):
    return types.CallToolResult(content=[types.TextContent(type='text', text=params.arguments['text'])], is_error=params.arguments['text']=='fail')


async def resources(ctx, params):
    return types.ListResourcesResult(resources=[types.Resource(uri='notes://dinner',name='Dinner note')])


async def read(ctx, params):
    return types.ReadResourceResult(contents=[types.TextResourceContents(uri=params.uri, text='Spaghetti for four')])


async def prompts(ctx, params):
    return types.ListPromptsResult(prompts=[types.Prompt(name='shopping', description='Make a shopping list')])


async def prompt(ctx, params):
    return types.GetPromptResult(messages=[types.PromptMessage(role='user',content=types.TextContent(type='text',text='Group groceries by store section.'))])


async def main():
    server=Server('dinner-notes',on_list_tools=tools,on_call_tool=call,on_list_resources=resources,
                  on_read_resource=read,on_list_prompts=prompts,on_get_prompt=prompt)
    async with stdio_server() as (incoming,outgoing):
        await server.run(incoming,outgoing,server.create_initialization_options())


if __name__=='__main__': asyncio.run(main())
