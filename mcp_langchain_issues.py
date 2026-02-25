import asyncio
import os
import json

from dotenv import load_dotenv

# Importations correctes pour le SDK MCP
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

load_dotenv()

async def main():
    # Configuration du serveur
    server_params = StdioServerParameters(
        command="npx",
        args=["-y", "@modelcontextprotocol/server-github"],
        env={
            "GITHUB_PERSONAL_ACCESS_TOKEN": os.environ.get("GITHUB_PERSONAL_ACCESS_TOKEN"), 
            "PATH": os.environ.get("PATH", "")
        }
    )

    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            search_query = "repo:langchain-ai/langchain is:issue sort:created-desc" #cherche les issues du repo Langchain, triées par date de création

            print(f"Recherche des issues avec la requête : '{search_query}'...")

            try:
                # Appel de l'outil 'search_issues'
                result = await session.call_tool(
                    name="search_issues",
                    arguments={
                        "q": search_query,
                        "per_page": 5  # Limite aux 5 résultats par page
                    }
                )

                # Le résultat est souvent une chaîne JSON ou une liste d'objets TextContent
                # On parcourt le contenu retourné pour l'afficher proprement
                if result.content:
                    for content in result.content:
                        if content.type == "text":
                            # Parsing du JSON retourné par l'outil pour un affichage lisible
                            data = json.loads(content.text)

                            # Si 'items' existe (structure standard de recherche GitHub), on itère dessus
                            issues = data.get("items", [])

                            print(f"\n--- Les 5 dernières issues pour langchain-ai/langgraph ---\n")
                            for issue in issues[:5]: # Sécurité supplémentaire pour n'en prendre que 5
                                title = issue.get("title", "Sans titre")
                                number = issue.get("number", "?")
                                url = issue.get("html_url", "")
                                author = issue.get("user", {}).get("login", "Inconnu")

                                print(f"#{number} [{author}]: {title}")
                                print(f"Lien: {url}\n")

            except Exception as e:
                print(f"\nErreur lors de l'appel : {e}")
                # En cas d'erreur, on liste les outils disponibles pour déboguer
                tools = await session.list_tools()
                print("Outils disponibles :", [t.name for t in tools.tools])

if __name__ == "__main__":
    asyncio.run(main())
