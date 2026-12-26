import asyncio,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
config=json.loads((ROOT/'.local/mcp.json').read_text(encoding='utf8'))['mcpServers']
EXPECTED={'poe1-data':('tools/poe-kit/servers/Scripts/poemcp.exe',[]),
          'craft-planner-agent':('tools/poe-kit/craft-planner-agent/craft-planner-agent.exe',['--mcp','--no-auto-update','--no-web-cabin'])}
if set(config)!=set(EXPECTED):raise ValueError('Unknown server')
for name,(exe,args) in EXPECTED.items():
    if config[name]!={'command':str(ROOT/exe),'args':args}:raise ValueError('Unexpected server command')
async def probe():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    for name, (exe, args) in EXPECTED.items():
        server = StdioServerParameters(command=str(ROOT / exe), args=args)
        async with stdio_client(server) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = {t.name for t in (await session.list_tools()).tools}
                required = {"search_gem", "search_item"} if name == "poe1-data" else {"solve_plan", "validate_plan", "get_database_info"}
                if not required <= tools:
                    raise RuntimeError(f"{name}: missing {required - tools}. Available: {sorted(tools)}")
                if name=='craft-planner-agent':
                    info=await session.call_tool('get_database_info',{})
                    if info.isError or not info.content:raise ValueError('Database query failed')
                print(f"{name}: {len(tools)} tools, handshake OK", flush=True)



asyncio.run(asyncio.wait_for(probe(),timeout=90))
