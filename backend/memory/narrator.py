"""
AIDA Memory — Narrator
Génère des réponses narratives en langage naturel à partir des épisodes.

C'est le coeur de l'Explainable AI — AIDA explique ses propres décisions
avec les données exactes de l'époque, en français, de façon compréhensible.

Utilise qwen3:8b — excellent en français et en raisonnement narratif.
"""
import json
import structlog
from datetime import datetime
from backend.config import settings
from backend.llm_factory import invoke_json_llm

logger = structlog.get_logger()

NARRATOR_SYSTEM = """Tu es AIDA, un agent DevOps intelligent avec une mémoire parfaite.
Tu te souviens de tous les déploiements passés et tu peux expliquer chaque décision.
Tu réponds en français, de façon claire, précise et narrative — pas technique.
Tu utilises "je" pour parler de tes propres décisions passées.
Réponds toujours en JSON."""


async def generate_memory_context(
    similar_episodes: list,
    current_query: str,
    current_strategy: str,
    current_scores: dict
) -> dict:
    """
    Génère le contexte mémoriel avant un déploiement.
    Affiche à l'opérateur ce qu'AIDA se souvient de situations similaires.
    
    Exemple de sortie :
    "Je me souviens de 3 déploiements similaires. Le plus récent était 
    le 15 mars — stratégie CANARY, 0 incident, durée 8 minutes."
    """
    if not similar_episodes:
        return {
            "has_memory": False,
            "message": "Premier déploiement de ce type — aucun historique disponible.",
            "recommendations": []
        }

    # Formater les épisodes pour le LLM
    episodes_summary = []
    for ep in similar_episodes[:3]:
        meta = ep.get("metadata", {})
        episodes_summary.append({
            "id": ep["deployment_id"],
            "strategy": meta.get("strategy", "—"),
            "framework": meta.get("framework", "—"),
            "result": meta.get("result", "—"),
            "similarity": ep["similarity"],
            "text": ep["text"][:200]
        })

    prompt = f"""Tu es AIDA. L'opérateur veut déployer maintenant.
    
Requête actuelle : "{current_query}"
Stratégie proposée : {current_strategy}
Scores actuels : risque={current_scores.get('risk', 0)}, urgence={current_scores.get('urgency', 0)}

Voici les déploiements similaires dans ta mémoire :
{json.dumps(episodes_summary, indent=2, ensure_ascii=False)}

Génère un message de mémoire contextuelle pour l'opérateur.
Réponds en JSON :
{{
  "has_memory": true,
  "message": "message narratif en français — ce que tu te rappelles",
  "most_relevant_deployment": "id du déploiement le plus pertinent",
  "recommendations": ["recommandation 1", "recommandation 2"],
  "warning": "avertissement si tu as détecté un pattern risqué ou null"
}}"""

    result = await invoke_json_llm(
        agent_name="memory_narrator",
        prompt=prompt,
        system_prompt=NARRATOR_SYSTEM,
        temperature=0.3,
        fallback={
            "has_memory": True,
            "message": (
                f"Je me souviens de {len(similar_episodes)} déploiement(s) similaire(s). "
                f"Le plus récent utilisait la stratégie "
                f"{similar_episodes[0].get('metadata', {}).get('strategy', '—')}."
            ),
            "most_relevant_deployment": similar_episodes[0]["deployment_id"] if similar_episodes else None,
            "recommendations": [],
            "warning": None
        }
    )

    return result


async def answer_archaeology_question(
    question: str,
    episodes: list,
    stats: dict = None,
    conversation_history: list = None,
    semantic_results: list = None,
) -> dict:
    """
    Répond à une question conversationnelle avec mémoire et historique de conversation.
    - episodes : PostgreSQL — épisodes récents avec user_query, explanation, scores
    - semantic_results : ChromaDB — résultats de recherche sémantique
    - conversation_history : [{role, content}] — questions précédentes pour le chaînage
    """
    if not episodes and not stats and not semantic_results:
        return {
            "answer": "Je n'ai pas encore de déploiements enregistrés dans ma mémoire. "
                      "Lance un premier déploiement et je pourrai expliquer mes décisions.",
            "data_used": [],
            "confidence": "low"
        }

    # ── Contexte épisodique PostgreSQL ────────────────────────────────────────
    context_episodes = []
    for ep in (episodes or [])[:5]:
        if isinstance(ep, dict):
            context_episodes.append({
                "id": ep.get("deployment_id", "—"),
                "date": str(ep.get("timestamp", "—"))[:16],
                "requete_originale": ep.get("user_query", "—")[:120],
                "strategie": ep.get("strategy", "—"),
                "framework": ep.get("framework", "—"),
                "risque": ep.get("risk_score", 0),
                "urgence": ep.get("urgency_score", 0),
                "explication": ep.get("explanation", "—")[:300],
                "statut": ep.get("status", "—"),
            })

    # ── Contexte sémantique ChromaDB ─────────────────────────────────────────
    semantic_ctx = ""
    if semantic_results:
        sem_lines = []
        for sr in semantic_results[:3]:
            sim = sr.get("similarity", 0)
            if sim > 0.3:
                sem_lines.append(
                    f"[similarité {sim:.0%}] {sr.get('text', '')[:250]}"
                )
        if sem_lines:
            semantic_ctx = "Résultats de recherche sémantique :\n" + "\n".join(sem_lines)

    # ── Historique de conversation ────────────────────────────────────────────
    history_ctx = ""
    if conversation_history:
        lines = []
        for msg in (conversation_history or [])[-6:]:
            role = "Opérateur" if msg.get("role") == "user" else "AIDA"
            content = msg.get("content", "")[:250]
            if content:
                lines.append(f"{role} : {content}")
        if lines:
            history_ctx = "Historique récent de la conversation :\n" + "\n".join(lines)

    prompt = f"""Tu es AIDA. L'opérateur te pose cette question sur tes déploiements passés.

{history_ctx}

Question actuelle : "{question}"

DONNÉES RÉELLES DE TES DÉPLOIEMENTS (PostgreSQL) :
{json.dumps(context_episodes, indent=2, ensure_ascii=False)}

{semantic_ctx}

Statistiques : {json.dumps({k: v for k, v in (stats or {}).items() if k not in ("incidents",)}, ensure_ascii=False)}

Instructions :
- Réponds directement à la question posée, en 3-5 phrases maximum.
- Si la question fait suite à une précédente (historique), tiens-en compte.
- Utilise les données exactes ci-dessus — ne fabrique rien.
- Explique le POURQUOI de chaque stratégie en utilisant les scores (risque, urgence).
- Si une info manque, dis-le clairement.

Réponds en JSON :
{{
  "answer": "réponse précise en français",
  "data_used": ["id1", "id2"],
  "key_insight": "insight en une phrase",
  "confidence": "high|medium|low"
}}"""

    result = await invoke_json_llm(
        agent_name="archaeologist",
        prompt=prompt,
        system_prompt=NARRATOR_SYSTEM,
        temperature=0.2,
        num_predict=600,
        fallback={
            "answer": _fallback_answer(context_episodes),
            "data_used": [ep.get("id", "") for ep in context_episodes],
            "key_insight": "Réponse directe depuis la mémoire épisodique.",
            "confidence": "medium"
        }
    )

    return result


def _fallback_answer(episodes: list) -> str:
    """Réponse de fallback structurée quand le LLM est indisponible."""
    if not episodes:
        return "Aucun déploiement trouvé dans la mémoire épisodique."
    lines = [f"D'après ma mémoire ({len(episodes)} déploiement(s) analysé(s)) :"]
    for ep in episodes[:3]:
        strat = ep.get("strategie", "?")
        risk  = ep.get("risque", "?")
        urg   = ep.get("urgence", "?")
        expl  = ep.get("explication", "")[:150]
        lines.append(
            f"• {ep.get('id','?')} — {strat} (risque {risk}, urgence {urg}) : {expl}"
        )
    return "\n".join(lines)


async def generate_monthly_report(stats: dict) -> str:
    """
    Génère le rapport narratif mensuel automatique.
    
    Format :
    "Ce mois-ci j'ai coordonné X déploiements. Y ont réussi.
    Ce qui s'est bien passé : ...
    Ce qui ne s'est pas bien passé : ...
    Ce que j'ai appris : ..."
    """
    month_names = [
        "", "janvier", "février", "mars", "avril", "mai", "juin",
        "juillet", "août", "septembre", "octobre", "novembre", "décembre"
    ]
    month_name = month_names[stats.get("month", 1)]
    year = stats.get("year", datetime.now().year)

    total = stats.get("total", 0)
    success = stats.get("success", 0)
    with_incidents = stats.get("with_incidents", 0)
    avg_duration = stats.get("avg_duration", 0) or 0
    most_strategy = stats.get("most_used_strategy", "ROLLING")
    friday_deploys = stats.get("friday_deploys", 0)
    incidents = stats.get("incidents", [])

    if total == 0:
        return (
            f"Rapport AIDA — {month_name} {year}\n\n"
            f"Aucun déploiement ce mois-ci."
        )

    prompt = f"""Tu es AIDA. Génère le rapport narratif mensuel de {month_name} {year}.

Données du mois :
- Total déploiements : {total}
- Succès : {success}/{total}
- Avec incidents : {with_incidents}
- Durée moyenne : {int(avg_duration)}s
- Stratégie la plus utilisée : {most_strategy}
- Déploiements vendredi soir : {friday_deploys}
- Incidents détaillés : {json.dumps(incidents, default=str, ensure_ascii=False)}

Génère un rapport narratif en français, en 4 sections :
1. Résumé du mois
2. Ce qui s'est bien passé
3. Ce qui ne s'est pas bien passé (avec les causes)
4. Ce que j'ai appris et mes nouvelles règles

Écris à la première personne ("je"), de façon claire et professionnelle.
Cite les données réelles. Sois honnête sur les erreurs.
Réponds en JSON :
{{
  "report": "le rapport complet en markdown",
  "key_metric": "la métrique principale du mois",
  "main_lesson": "la leçon principale apprise"
}}"""

    result = await invoke_json_llm(
        agent_name="monthly_reporter",
        prompt=prompt,
        system_prompt=NARRATOR_SYSTEM,
        temperature=0.4,
        fallback={
            "report": (
                f"## Rapport AIDA — {month_name} {year}\n\n"
                f"Ce mois-ci, j'ai coordonné **{total} déploiements**.\n\n"
                f"**Succès :** {success}/{total} ({int(success/total*100) if total else 0}%)\n"
                f"**Incidents :** {with_incidents}\n"
                f"**Stratégie principale :** {most_strategy}\n"
                f"**Durée moyenne :** {int(avg_duration)} secondes\n"
            ),
            "key_metric": f"{success}/{total} déploiements réussis",
            "main_lesson": "Analyse disponible après accumulation d'historique."
        }
    )

    return result