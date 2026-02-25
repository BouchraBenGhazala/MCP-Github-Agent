import asyncio
import os
from dotenv import load_dotenv

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


load_dotenv()

async def main():
    # 1. Token
    github_token = os.environ.get("GITHUB_PERSONAL_ACCESS_TOKEN")

    # 2. LA CORRECTION EST ICI : On utilise "npx" et "-y @modelcontextprotocol/server-github"
    server_params = StdioServerParameters(
        command="npx",
        args=["-y", "@modelcontextprotocol/server-github"],
        env={
            "GITHUB_PERSONAL_ACCESS_TOKEN": github_token, 
            "PATH": os.environ.get("PATH", "")
        }
    )

    print("Démarrage du serveur via npx... (cela peut prendre quelques secondes)")

    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            # Initialisation de la session
            await session.initialize()

            # On liste les tools disponibles
            tools = await session.list_tools()
            print(f"Connecté au MCP GitHub. {len(tools.tools)} tools disponibles.\n")

            for tool in tools.tools:
                print(f"  • {tool.name}")

if __name__ == "__main__":
    asyncio.run(main())
