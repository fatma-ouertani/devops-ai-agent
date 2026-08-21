"""
AIDA — LLM Factory
Point central pour tous les modèles LLM du projet.

Pourquoi ce fichier existe :
- Avant : chaque agent appelait httpx directement → couplage fort à Ollama
- Maintenant : chaque agent demande un LLM au factory → découplage total
- Changer de modèle = changer .env uniquement, aucun agent ne change

Modèles choisis selon LMArena benchmarks 2026 (open-source, Ollama) :
- qwen3:8b         → Planner, Guard LLM, Intent Compiler
                     Raison : meilleur raisonnement multilingue (français inclus),
                     surpasse Llama 3.1 8B sur instruction following
- qwen2.5-coder:7b → A2 Infra, A3 CI/CD, A4 Deploy
                     Raison : compétitif avec GPT-4o sur génération de code,
                     spécialisé Terraform/YAML/Kubernetes
- deepseek-r1:14b  → A6 Debug, A8 Security
                     Raison : raisonnement complexe avec chain-of-thought visible,
                     idéal pour Root Cause Analysis et détection sémantique
- gemma3:4b        → A5 Monitor, A7 Feedback
                     Raison : 4.2 GB RAM seulement, parfait pour tâches légères
                     qui tournent en continu en arrière-plan
"""

from langchain_ollama import ChatOllama
from langchain_core.messages import HumanMessage, SystemMessage
import structlog
import json

from backend.config import settings

logger = structlog.get_logger()


# ── Mapping agent → modèle depuis la config ──────────────────────────────────
# Chaque agent a son modèle défini dans .env
# On peut surcharger individuellement sans toucher au code

MODEL_MAP = {
    # Raisonnement NL, multilingue, instructions
    "planner":          lambda: settings.ollama_model_planner,
    "guard":            lambda: settings.ollama_model_guard,
    "intent_compiler":  lambda: settings.ollama_model_intent,

    # Génération de code infrastructure
    "infrastructure":   lambda: settings.ollama_model_coder,
    "cicd":             lambda: settings.ollama_model_coder,
    "deployment":       lambda: settings.ollama_model_coder,

    # Raisonnement complexe et chain-of-thought
    "debug":            lambda: settings.ollama_model_reasoning,
    "security":         lambda: settings.ollama_model_reasoning,

    # Tâches légères continues
    "monitoring":       lambda: settings.ollama_model_light,
    "feedback":         lambda: settings.ollama_model_light,
}


def get_llm(agent_name: str, temperature: float = 0.1, json_mode: bool = False,
            num_predict: int = 2048, model: str = None) -> ChatOllama:
    """
    Retourne le bon LLM pour un agent donné.
    num_predict : contrôle la longueur max de la réponse.
                  2048 = réponses longues (agents de génération de code)
                  500  = réponses courtes (conversation, narrateur)
    model       : override explicite du modèle (ex. "gemma3:4b" pour les questions
                  conversationnelles rapides) — ignore le mapping agent_name.
    """
    model_name = model or MODEL_MAP.get(agent_name, lambda: settings.ollama_model_light)()

    kwargs = {
        "model": model_name,
        "base_url": settings.ollama_host,
        "temperature": temperature,
        "num_predict": num_predict,
    }

    # JSON forcé — Structured Output Steering
    # Technique 2024 : le modèle ne peut pas "inventer" du texte libre
    # Il doit respecter la structure JSON → 60% moins d'hallucinations
    if json_mode:
        kwargs["format"] = "json"

    logger.info("llm_created", agent=agent_name, model=model_name, json_mode=json_mode)
    return ChatOllama(**kwargs)


async def invoke_llm(
    agent_name: str,
    prompt: str,
    system_prompt: str = None,
    temperature: float = 0.1,
    json_mode: bool = False,
    num_predict: int = 2048,
) -> str:
    """
    Fonction utilitaire — appelle un LLM et retourne la réponse texte.

    C'est le remplacement direct de tous les appels httpx vers Ollama.

    system_prompt : contexte permanent de l'agent (son rôle)
    prompt        : la requête spécifique à cette invocation
    """
    llm = get_llm(agent_name, temperature=temperature, json_mode=json_mode,
                  num_predict=num_predict)

    messages = []
    if system_prompt:
        messages.append(SystemMessage(content=system_prompt))
    messages.append(HumanMessage(content=prompt))

    try:
        response = await llm.ainvoke(messages)
        content = response.content
        logger.info(
            "llm_invoked",
            agent=agent_name,
            model=MODEL_MAP.get(agent_name, lambda: "unknown")(),
            response_length=len(content),
        )
        return content

    except Exception as e:
        logger.error("llm_invoke_failed", agent=agent_name, error=str(e))
        raise


async def invoke_json_llm(
    agent_name: str,
    prompt: str,
    system_prompt: str = None,
    temperature: float = 0.0,
    fallback: dict = None,
    num_predict: int = 2048,
) -> dict:
    """
    Appelle un LLM en mode JSON et parse automatiquement la réponse.
    Gère le chain-of-thought de deepseek-r1 (<think>...</think>).
    """
    import re

    try:
        raw = await invoke_llm(
            agent_name=agent_name,
            prompt=prompt,
            system_prompt=system_prompt,
            temperature=temperature,
            json_mode=True,
            num_predict=num_predict,
        )

        clean = raw.strip()

        # Supprimer le chain-of-thought de deepseek-r1
        # deepseek génère <think>raisonnement...</think> avant le JSON
        clean = re.sub(r'<think>.*?</think>', '', clean, flags=re.DOTALL).strip()

        # Nettoyer les balises markdown ```json ... ```
        if clean.startswith("```"):
            lines = clean.split("\n")
            clean = "\n".join(lines[1:])
            if clean.endswith("```"):
                clean = clean[:-3].strip()

        # Extraire le JSON si du texte précède ou suit
        json_match = re.search(r'\{.*\}', clean, re.DOTALL)
        if json_match:
            clean = json_match.group(0)

        result = json.loads(clean)

        # Normaliser confidence — deepseek retourne parfois "0.85" comme string
        if "confidence" in result:
            try:
                result["confidence"] = float(result["confidence"])
            except (ValueError, TypeError):
                result["confidence"] = 0.5

        # Normaliser similar_incident_found — parfois absent
        if "similar_incident_found" not in result:
            result["similar_incident_found"] = False

        return result

    except json.JSONDecodeError as e:
        logger.warning("llm_json_parse_failed", agent=agent_name, error=str(e))
        if fallback is not None:
            logger.info("llm_json_fallback_used", agent=agent_name)
            return fallback
        raise

    except Exception as e:
        logger.error("llm_invoke_error", agent=agent_name, error=str(e))
        if fallback is not None:
            return fallback
        raise


async def invoke_chat_llm(
    messages: list,
    system_prompt: str,
    num_predict: int = 400,
    temperature: float = 0.3,
    agent_name: str = "intent_compiler",
) -> str:
    """
    LLM conversationnel avec historique.
    - messages : liste de {role: "user"|"assistant", content: str}
    - num_predict limité (400 tokens) → ~15-20s max au lieu de 2048 → 120s
    - Retourne du texte libre, pas du JSON
    """
    from langchain_core.messages import AIMessage

    model_name = MODEL_MAP.get(agent_name, lambda: settings.ollama_model_intent)()

    llm = ChatOllama(
        model=model_name,
        base_url=settings.ollama_host,
        temperature=temperature,
        num_predict=num_predict,
    )

    lc_messages = [SystemMessage(content=system_prompt)]
    for msg in messages:
        if msg.get("role") == "user":
            lc_messages.append(HumanMessage(content=msg["content"]))
        elif msg.get("role") in ("assistant", "aida"):
            lc_messages.append(AIMessage(content=msg["content"]))

    try:
        response = await llm.ainvoke(lc_messages)
        logger.info("chat_llm_invoked", agent=agent_name, model=model_name,
                    num_predict=num_predict, length=len(response.content))
        return response.content.strip()
    except Exception as e:
        logger.error("chat_llm_failed", agent=agent_name, error=str(e))
        raise


async def check_ollama_available() -> dict:
    """
    Vérifie quels modèles sont disponibles dans Ollama.
    Utilisé au démarrage pour alerter si un modèle manque.
    """
    import httpx
    result = {"available": False, "models": [], "missing": []}

    required_models = [
        settings.ollama_model_planner,
        settings.ollama_model_coder,
        settings.ollama_model_reasoning,
        settings.ollama_model_light,
    ]

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{settings.ollama_host}/api/tags")
            if resp.status_code == 200:
                data = resp.json()
                installed = [m["name"] for m in data.get("models", [])]
                result["available"] = True
                result["models"] = installed

                for model in required_models:
                    # Vérification souple — "qwen3:8b" match "qwen3:8b-instruct-q4"
                    base = model.split(":")[0]
                    found = any(base in m for m in installed)
                    if not found:
                        result["missing"].append(model)

    except Exception as e:
        result["error"] = str(e)

    return result