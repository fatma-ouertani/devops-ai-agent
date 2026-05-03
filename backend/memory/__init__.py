"""
AIDA Memory Module
Mémoire épisodique + Auto-Archéologie + Rapport mensuel.
"""
from backend.memory.episodic_store import (
    save_episode,
    get_similar_episodes,
    get_episode_by_id,
    get_monthly_stats,
    init_memory_table,
)
from backend.memory.semantic_search import (
    save_to_semantic_memory,
    search_similar_deployments,
    get_memory_stats,
)
from backend.memory.narrator import (
    generate_memory_context,
    answer_archaeology_question,
    generate_monthly_report,
)

__all__ = [
    "save_episode",
    "get_similar_episodes",
    "get_episode_by_id",
    "get_monthly_stats",
    "init_memory_table",
    "save_to_semantic_memory",
    "search_similar_deployments",
    "get_memory_stats",
    "generate_memory_context",
    "answer_archaeology_question",
    "generate_monthly_report",
]