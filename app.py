import streamlit as st
import asyncio
import json
import re
import os
from contextlib import AsyncExitStack

from dotenv import load_dotenv
load_dotenv()

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from openai import OpenAI

# ---------------------------
#  CONFIGURATION & API
# ---------------------------
st.set_page_config(page_title="Agent GitHub MCP", page_icon="🐙", layout="centered")

Groq_api_key = os.environ.get("GROQ_API_KEY")
if not Groq_api_key:
    st.error("Clé GROQ_API_KEY introuvable dans le fichier .env")
    st.stop()

client = OpenAI(
    base_url="https://api.groq.com/openai/v1",
    api_key=Groq_api_key 
)

# ---------------------------
#  FONCTIONS UTILITAIRES
# ---------------------------
def format_tools_schema(tools) -> str:
    return json.dumps([{"name": t.name, "description": t.description, "parameters": t.inputSchema} for t in tools], indent=2)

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

def llm_inference(messages: list) -> str:
    completion = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=messages,
        temperature=0.1
    )
    return completion.choices[0].message.content

def parse_tool_calls(content: str):
    tool_calls = []
    pattern = r"<tool_call>\s*({.*?})\s*</tool_call>"
    matches = re.finditer(pattern, content, re.DOTALL)
    for m in matches:
        try:
            func = json.loads(m.group(1))
            name = func.get("tool") or func.get("name")
            if name:
                tool_calls.append({"name": name, "args": func.get("args") or {}})
        except json.JSONDecodeError:
            pass
    return re.sub(pattern, "", content, flags=re.DOTALL).strip(), tool_calls

# ---------------------------
#  LOGIQUE ASYNCHRONE DE L'AGENT
# ---------------------------
async def run_agent(query: str, status_container):
    server_params = StdioServerParameters(
        command="npx",
        args=["-y", "@modelcontextprotocol/server-github"],
        env={"GITHUB_PERSONAL_ACCESS_TOKEN": os.environ.get("GITHUB_PERSONAL_ACCESS_TOKEN", ""), "PATH": os.environ.get("PATH", "")}
    )

    async with AsyncExitStack() as stack:
        status_container.write("🔌 Démarrage du serveur GitHub MCP...")
        read, write = await stack.enter_async_context(stdio_client(server_params))
        session = await stack.enter_async_context(ClientSession(read, write))
        await session.initialize()

        tools_result = await session.list_tools()
        tools_map = {t.name: t for t in tools_result.tools}

        # Initialisation de la mémoire si vide
        if not st.session_state.history:
            tools_schema = format_tools_schema(tools_result.tools)
            system_prompt = build_system_prompt(tools_schema)
            st.session_state.history.append({"role": "system", "content": system_prompt})

        st.session_state.history.append({"role": "user", "content": query})
        status_container.write("🧠 L'IA analyse votre demande...")
        
        llm_output = llm_inference(st.session_state.history)
        st.session_state.history.append({"role": "assistant", "content": llm_output})

        text_response, tool_calls = parse_tool_calls(llm_output)

        if not tool_calls:
            return text_response or "Je n'ai pas compris quelle action effectuer."

        final_answers = []
        for call in tool_calls:
            name, args = call["name"], call["args"]
            if name not in tools_map:
                continue

            status_container.write(f"🛠️ Exécution de l'outil : `{name}`...")
            try:
                result = await session.call_tool(name, args)
                combined = "".join(c.text for c in result.content if c.type == "text")
                
                status_container.write("📄 Analyse des résultats renvoyés par GitHub...")
                prompt_analyse = f"Résultat de l'outil {name} : {combined[:3000]}\nFais un résumé clair et direct pour l'utilisateur sans balise XML."
                st.session_state.history.append({"role": "user", "content": prompt_analyse})
                
                final_answer = llm_inference(st.session_state.history)
                st.session_state.history.append({"role": "assistant", "content": final_answer})
                final_answers.append(final_answer)
                
            except Exception as e:
                error_msg = f"❌ Erreur avec {name}: {str(e)}"
                status_container.error(error_msg)
                st.session_state.history.append({"role": "user", "content": error_msg})
                final_answers.append(error_msg)

        return "\n\n".join(final_answers)

# ---------------------------
#  INTERFACE STREAMLIT
# ---------------------------
st.title("🐙 Agent IA GitHub")
st.caption("Piloté par MCP, LLaMA-3 (Groq) & Streamlit")

# Variables de session
if "history" not in st.session_state:
    st.session_state.history = []
if "chat_display" not in st.session_state:
    st.session_state.chat_display = []

# Barre latérale (Sidebar)
with st.sidebar:
    st.header("⚙️ Paramètres")
    st.success("✅ Connecté à GitHub")
    st.success("✅ Connecté à Groq")
    st.divider()
    st.markdown("**Astuce :** Si l'IA plante pour cause de limite de tokens (Rate Limit Groq), effacez la mémoire ci-dessous.")
    if st.button("🗑️ Effacer la mémoire de l'Agent", use_container_width=True):
        st.session_state.history = []
        st.session_state.chat_display = []
        st.rerun()

# Affichage des messages
for msg in st.session_state.chat_display:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

# Zone de saisie utilisateur
if query := st.chat_input("Ex: Quels sont mes dépôts ? Crée un repo..."):
    # Afficher la question
    st.session_state.chat_display.append({"role": "user", "content": query})
    with st.chat_message("user"):
        st.markdown(query)

    # Réflexion de l'assistant
    with st.chat_message("assistant"):
        status = st.status("L'Agent se met au travail...", expanded=True)
        
        # Lancement de l'Agent asynchrone
        try:
            final_response = asyncio.run(run_agent(query, status))
            status.update(label="✅ Tâche terminée !", state="complete", expanded=False)
            st.markdown(final_response)
            st.session_state.chat_display.append({"role": "assistant", "content": final_response})
        except Exception as e:
            status.update(label="❌ Une erreur est survenue", state="error")
            st.error(f"Erreur technique : {str(e)}")