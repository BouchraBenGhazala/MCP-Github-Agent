import asyncio
import json
import re
import os
from contextlib import AsyncExitStack
from typing import Optional, List, Dict, Any

from dotenv import load_dotenv

load_dotenv()

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import Tool

from openai import OpenAI
# client = OpenAI()

Groq_api_key= os.environ.get("GROQ_API_KEY")

client = OpenAI(
    base_url="https://api.groq.com/openai/v1",
    api_key = Groq_api_key 
)


# ---------------------------
#  TOOL SCHEMA + PROMPTS
# ---------------------------

def format_tools_schema(tools: List[Tool]) -> str:
    schema = []
    for tool in tools:
        schema.append({
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.inputSchema
        })
    return json.dumps(schema, indent=2)

def build_system_prompt(tools_schema: str) -> str:
    return (
        f"Tu es un assistant expert GitHub.\n"
        f"L'utilisateur qui te parle s'appelle 'BouchraBenGhazala'.\n"
        f"S'il demande à voir 'ses dépôts', tu dois utiliser l'outil 'search_repositories' avec la recherche appropriée.\n\n"
        f"Tu as accès aux outils suivants via un serveur MCP :\n"
        f"{tools_schema}\n\n"
        f"RÈGLES IMPORTANTES:\n"
        f"1. Pour utiliser un outil, tu DOIS générer un bloc XML <tool_call> contenant un JSON valide.\n"
        f"2. Le JSON doit TOUJOURS avoir deux clés : 'tool' (le nom de l'outil) et 'args' (les paramètres).\n"
        f"3. NE PASSE JAMAIS d'arguments vides si l'outil exige un paramètre. Par exemple, 'search_repositories' exige 'query'.\n"
        f"4. EXEMPLE POUR CHERCHER LES DÉPÔTS DE L'UTILISATEUR :\n"
        f"<tool_call>{{\"tool\": \"search_repositories\", \"args\": {{\"query\": \"user:BouchraBenGhazala\"}}}}</tool_call>\n"
        f"5. NE GÉNÈRE JAMAIS de bloc <tool_call> à titre d'exemple fictif.\n"
        f"6. N'INCLUS JAMAIS d'arguments avec la valeur 'null' ou vides. Si un argument optionnel (comme 'sha') n'est pas requis pour un nouveau fichier, NE LE METS PAS dans le JSON.\n"
        f"7. SUR GITHUB, LES DOSSIERS VIDES N'EXISTENT PAS. Si l'utilisateur demande de créer un dossier 'data', tu DOIS utiliser l'outil create_or_update_file pour créer un fichier caché à l'intérieur, comme 'data/.gitkeep' avec un petit contenu texte.\n"
        f"8. Déduis le nom des dépôts d'après l'historique de la conversation.\n"
    )

# ---------------------------
#  OpenAI LLM INFERENCE
# ---------------------------

def llm_inference(messages: list) -> str:
    """Utilise l'historique complet pour générer la réponse."""
    completion = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=messages,
        temperature=0.1
    )
    return completion.choices[0].message.content

# ---------------------------
#  PARSE GENERATED TOOL CALLS
# ---------------------------

def parse_tool_calls(content: str):
    tool_calls = []
    pattern = r"<tool_call>\s*({.*?})\s*</tool_call>"
    matches = re.finditer(pattern, content, re.DOTALL)

    for m in matches:
        try:
            func = json.loads(m.group(1))
            name = func.get("tool") or func.get("name")
            args = func.get("args") or {}
            if name:
                tool_calls.append({"name": name, "args": args})
        except json.JSONDecodeError:
            print(f"Erreur JSON dans le bloc: {m.group(1)}")

    cleaned_text = re.sub(pattern, "", content, flags=re.DOTALL).strip()
    return cleaned_text, tool_calls

# ---------------------------
#  MCP CLIENT IMPLEMENTATION
# ---------------------------

class MCPGitHubClient:
    def __init__(self):
        self.session: Optional[ClientSession] = None
        self.exit_stack = AsyncExitStack()
        self.tools_map: Dict[str, Tool] = {}
        self.conversation_history = [] # <--- La mémoire de l'agent !

    async def connect(self):
        server_params = StdioServerParameters(
            command="npx",
            args=["-y", "@modelcontextprotocol/server-github"],
            env={
                "GITHUB_PERSONAL_ACCESS_TOKEN": os.environ.get("GITHUB_PERSONAL_ACCESS_TOKEN", ""),
                "PATH": os.environ.get("PATH", "")
            }
        )

        read, write = await self.exit_stack.enter_async_context(stdio_client(server_params))
        self.session = await self.exit_stack.enter_async_context(ClientSession(read, write))
        await self.session.initialize()

        tools_result = await self.session.list_tools()
        self.tools_map = {t.name: t for t in tools_result.tools}

        tools_schema = format_tools_schema(tools_result.tools)
        system_prompt = build_system_prompt(tools_schema)

        # On initialise la mémoire avec la personnalité de l'Agent
        self.conversation_history.append({"role": "system", "content": system_prompt})

        print(f"\n✅ Connecté — {len(self.tools_map)} outils MCP disponibles.")

    async def process_user_input(self, query: str):
            # 1. L'utilisateur pose la question
            self.conversation_history.append({"role": "user", "content": query})

            print("🤖 LLM en réflexion...")
            llm_output = llm_inference(self.conversation_history)
            self.conversation_history.append({"role": "assistant", "content": llm_output})

            text_response, tool_calls = parse_tool_calls(llm_output)

            if text_response:
                print("\nAssistant:", text_response)

            if not tool_calls:
                return

            # 2. L'Agent a décidé d'utiliser un outil
            for call in tool_calls:
                name = call["name"]
                args = call["args"]

                if name not in self.tools_map:
                    print(f"❌ Outil halluciné: {name}")
                    continue

                print(f"\n🛠️ Exécution outil: {name}  args={args}")

                try:
                    # On exécute l'outil sur GitHub
                    result = await self.session.call_tool(name, args)
                    combined = ""
                    for content in result.content:
                        if content.type == "text":
                            combined += content.text

                    print("📄 Données récupérées avec succès (affichage masqué pour la lisibilité).")

                    # 3. NOUVEAU : On donne les données brutes à l'IA et on lui demande de résumer !
                    prompt_analyse = f"Voici le résultat brut de l'outil {name} : {combined[:3000]}\nFais-moi un résumé clair de ces données pour répondre à ma question initiale, sans balise XML."
                    self.conversation_history.append({"role": "user", "content": prompt_analyse})

                    print("🧠 L'Agent analyse les données renvoyées par GitHub...")
                    final_answer = llm_inference(self.conversation_history)

                    # On sauvegarde et on affiche sa vraie réponse finale
                    self.conversation_history.append({"role": "assistant", "content": final_answer})
                    print(f"\n✨ Assistant : {final_answer}")

                except Exception as e:
                    print("❌ Erreur outil:", e)
                    self.conversation_history.append({"role": "user", "content": f"Erreur de l'outil {name} : {str(e)}"})

    async def cleanup(self):
        await self.exit_stack.aclose()

# ---------------------------
#  MAIN LOOP
# ---------------------------

async def main():
    if not os.environ.get("GITHUB_PERSONAL_ACCESS_TOKEN"):
        print("❌ Variable GITHUB_PERSONAL_ACCESS_TOKEN manquante.")
        return

    client = MCPGitHubClient()

    try:
        await client.connect()
        while True:
            q = input("\n👤 Votre requête GitHub ('q' pour quitter) : ")
            if q.lower() in ("q", "quit", "exit"):
                break
            await client.process_user_input(q)
    finally:
        await client.cleanup()

if __name__ == "__main__":
    asyncio.run(main())
