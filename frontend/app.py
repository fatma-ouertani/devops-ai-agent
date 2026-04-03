"""
AIDA — Interface Chat Streamlit
Interface utilisateur pour tester AIDA.
Simule exactement ce que l'utilisateur final verrait.
"""
import streamlit as st
import requests
import json

st.set_page_config(
    page_title="AIDA — DevOps Agent",
    page_icon="🤖",
    layout="wide"
)

API_URL = "http://localhost:8000"

# ── CSS minimal ───────────────────────────────────────────────────────────────
st.markdown("""
<style>
.stTextArea textarea { font-family: monospace; }
.score-box {
    padding: 1rem;
    border-radius: 8px;
    text-align: center;
    margin: 0.25rem;
}
</style>
""", unsafe_allow_html=True)


# ── Sidebar — configuration ───────────────────────────────────────────────────
with st.sidebar:
    st.markdown("## ⚙️ Configuration")

    token = st.text_input(
        "Token d'accès",
        value="dev-token",
        type="password",
        help="dev-token fonctionne en mode développement"
    )

    st.markdown("---")
    st.markdown("### Status services")

    if st.button("🔄 Vérifier", use_container_width=True):
        try:
            r = requests.get(f"{API_URL}/health", timeout=3)
            h = r.json()
            for svc, status in h.get("services", {}).items():
                icon = "✅" if status == "healthy" else "⚠️"
                st.write(f"{icon} **{svc}**")
        except Exception:
            st.error("❌ Backend non connecté")
            st.code("uvicorn backend.main:app --reload")


# ── Page principale ───────────────────────────────────────────────────────────
st.title("🤖 AIDA — Autonomous Intelligent DevOps Agent")
st.caption("Tapez votre requête en langage naturel. AIDA analyse le contexte et choisit la meilleure stratégie.")

# ── Initialisation session state ──────────────────────────────────────────────
if "step" not in st.session_state:
    st.session_state.step = "input"           # input → analysis → confirmed → done
if "intent_result" not in st.session_state:
    st.session_state.intent_result = None
if "chat_history" not in st.session_state:
    st.session_state.chat_history = []


# ── Afficher l'historique du chat ─────────────────────────────────────────────
for msg in st.session_state.chat_history:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])


# ══════════════════════════════════════════════════════════════════════════════
# ÉTAPE 1 — Formulaire d'input
# ══════════════════════════════════════════════════════════════════════════════
if st.session_state.step == "input":

    with st.form("chat_form"):
        col1, col2 = st.columns([3, 1])

        with col1:
            message = st.text_area(
                "Votre requête",
                placeholder="Ex: déploie mon app Flask en staging",
                height=80
            )

        with col2:
            repo_url = st.text_input(
                "Repo Git",
                placeholder="https://github.com/user/app"
            )
            environment = st.selectbox("Environnement", ["staging", "production"])

        submitted = st.form_submit_button(
            "🚀 Envoyer", type="primary", use_container_width=True
        )

    if submitted and message:
        # Ajouter au chat
        st.session_state.chat_history.append({
            "role": "user",
            "content": f"**Requête :** {message}\n\n**Repo :** {repo_url or 'Aucun'}\n**Env :** {environment}"
        })

        # Appel API — Premier appel (confirmed=False)
        with st.spinner("🔍 AIDA analyse le contexte..."):
            try:
                headers = {"Authorization": f"Bearer {token}"}
                payload = {
                    "message": message,
                    "repo_url": repo_url if repo_url else None,
                    "environment": environment,
                    "confirmed": False
                }
                resp = requests.post(
                    f"{API_URL}/api/v1/chat",
                    json=payload,
                    headers=headers,
                    timeout=300
                )

                if resp.status_code == 200:
                    data = resp.json()
                    st.session_state.intent_result = data
                    st.session_state.pending_payload = {
                        "message": message,
                        "repo_url": repo_url if repo_url else None,
                        "environment": environment,
                    }
                    st.session_state.step = "analysis"
                    st.rerun()

                elif resp.status_code == 400:
                    error = resp.json().get("detail", "Requête bloquée")
                    st.session_state.chat_history.append({
                        "role": "assistant",
                        "content": f"🛡️ **Guard LLM — Requête bloquée**\n\n{error}"
                    })
                    st.rerun()

                elif resp.status_code == 401:
                    st.error("❌ Token invalide. Vérifiez votre token dans la sidebar.")

                elif resp.status_code == 403:
                    error = resp.json().get("detail", "Accès refusé")
                    st.session_state.chat_history.append({
                        "role": "assistant",
                        "content": f"🔒 **Accès refusé**\n\n{error}"
                    })
                    st.rerun()

            except requests.Timeout:
                st.error("⏱️ Timeout — Le backend met trop de temps à répondre.")
            except Exception as e:
                st.error(f"❌ Erreur : {e}")


# ══════════════════════════════════════════════════════════════════════════════
# ÉTAPE 2 — Afficher l'analyse de l'Intent Compiler + demander confirmation
# ══════════════════════════════════════════════════════════════════════════════
elif st.session_state.step == "analysis":

    data = st.session_state.intent_result
    scores = data.get("scores", {})
    strategy = data.get("proposed_strategy", "ROLLING")
    explanation = data.get("explanation", "")
    signals = data.get("signals", {})
    repo_detected = data.get("repo_detected", {})

    # Message de l'assistant dans le chat
    with st.chat_message("assistant"):

        st.markdown("### 🧠 Analyse de l'Intent Compiler")
        st.caption("Voici ce que j'ai détecté automatiquement en analysant votre contexte :")

        # ── Signaux détectés ─────────────────────────────────────────────────
        with st.expander("📡 Signaux contextuels collectés automatiquement", expanded=True):
            col1, col2, col3 = st.columns(3)
            with col1:
                st.metric("Jour", signals.get("day", "—"))
                st.metric("Heure", f"{signals.get('hour', '—')}h")
            with col2:
                st.metric("Budget cloud", f"{signals.get('budget_percent', 75)}%")
                st.metric("Audit dans", f"{signals.get('audit_in_days', 30)} jours")
            with col3:
                st.metric("Langage détecté", repo_detected.get("language", "—"))
                st.metric("Framework détecté", repo_detected.get("framework", "—"))

        # ── 4 Scores ─────────────────────────────────────────────────────────
        st.markdown("#### 📊 Les 4 scores calculés")
        col1, col2, col3, col4 = st.columns(4)

        def score_color(v):
            if v >= 70: return "🔴"
            if v >= 40: return "🟡"
            return "🟢"

        with col1:
            v = scores.get("risk", 0)
            st.metric(f"{score_color(v)} RISQUE", f"{v}/100")
        with col2:
            v = scores.get("cost", 0)
            st.metric(f"{score_color(v)} COÛT", f"{v}/100")
        with col3:
            v = scores.get("compliance", 0)
            st.metric(f"{score_color(v)} CONFORMITÉ", f"{v}/100")
        with col4:
            v = scores.get("urgency", 0)
            st.metric(f"{score_color(v)} URGENCE", f"{v}/100")

        # ── Stratégie choisie ─────────────────────────────────────────────────
        strategy_colors = {
            "ROLLING":      "🟢",
            "CANARY":       "🔵",
            "BLUE_GREEN":   "🔷",
            "DARK_LAUNCH":  "🟣",
            "DEFER":        "🔴",
        }
        strategy_desc = {
            "ROLLING":      "Déploiement progressif pod par pod — zéro downtime",
            "CANARY":       "5% du trafic d'abord — montée progressive si OK",
            "BLUE_GREEN":   "Double environnement — rollback en 2 secondes",
            "DARK_LAUNCH":  "Déploiement silencieux — aucun utilisateur exposé",
            "DEFER":        "Reporter à un moment plus favorable",
        }

        icon = strategy_colors.get(strategy, "⚪")
        st.markdown(f"#### {icon} Stratégie recommandée : **{strategy}**")
        st.info(strategy_desc.get(strategy, ""))

        # ── Explication LLM ───────────────────────────────────────────────────
        if explanation:
            st.markdown("**Explication :**")
            st.markdown(f"> {explanation}")

        alternative = data.get("alternative")
        if alternative:
            st.markdown(f"**Alternative possible :** {alternative}")

    # ── Repo détecté ─────────────────────────────────────────────────────────
    if repo_detected and repo_detected.get("language") != "unknown":
        with st.expander("📂 Repo analysé"):
            col1, col2 = st.columns(2)
            with col1:
                st.write(f"**Langage :** {repo_detected.get('language', '—')}")
                st.write(f"**Framework :** {repo_detected.get('framework', '—')}")
                st.write(f"**Dockerfile :** {'✅' if repo_detected.get('has_dockerfile') else '❌'}")
            with col2:
                st.write(f"**requirements.txt :** {'✅' if repo_detected.get('has_requirements') else '❌'}")
                st.write(f"**GitHub Actions :** {'✅' if repo_detected.get('has_github_actions') else '❌'}")
                st.write(f"**Terraform :** {'✅' if repo_detected.get('has_terraform') else '❌'}")

    # ── Boutons confirmation ──────────────────────────────────────────────────
    st.markdown("---")
    st.markdown("### ✋ Human in the Loop — Votre décision")
    st.warning("Le système attend votre confirmation avant de lancer les agents.")

    col1, col2 = st.columns(2)

    with col1:
        if st.button(
            f"✅ Confirmer — Lancer {strategy}",
            type="primary",
            use_container_width=True
        ):
            st.session_state.step = "confirmed"
            st.rerun()

    with col2:
        if st.button(
            "❌ Annuler",
            use_container_width=True
        ):
            st.session_state.chat_history.append({
                "role": "assistant",
                "content": "❌ Déploiement annulé par l'utilisateur."
            })
            st.session_state.step = "input"
            st.session_state.intent_result = None
            st.rerun()


# ══════════════════════════════════════════════════════════════════════════════
# ÉTAPE 3 — L'utilisateur a confirmé → lancer les agents
# ══════════════════════════════════════════════════════════════════════════════
elif st.session_state.step == "confirmed":

    with st.spinner("🚀 Lancement des agents AIDA..."):
        try:
            headers = {"Authorization": f"Bearer {token}"}
            payload = {
                **st.session_state.pending_payload,
                "confirmed": True
            }
            resp = requests.post(
                f"{API_URL}/api/v1/chat",
                json=payload,
                headers=headers,
                timeout=300
            )

            if resp.status_code == 200:
                data = resp.json()
                st.session_state.step = "done"
                st.session_state.final_result = data
                st.rerun()
            else:
                st.error(f"Erreur {resp.status_code}: {resp.json()}")
                st.session_state.step = "input"

        except Exception as e:
            st.error(f"Erreur : {e}")
            st.session_state.step = "input"


# ══════════════════════════════════════════════════════════════════════════════
# ÉTAPE 4 — Résultat final
# ══════════════════════════════════════════════════════════════════════════════
elif st.session_state.step == "done":

    data = st.session_state.final_result

    with st.chat_message("assistant"):
        st.success(f"✅ Déploiement **{data.get('deployment_id')}** lancé avec succès !")

        plan = data.get("plan", {})
        orchestration = data.get("orchestration", {})

        # ── DAG des tâches ────────────────────────────────────────────────────
        st.markdown("#### 📋 Plan de déploiement — DAG des tâches")

        tasks = plan.get("tasks", [])
        for task in tasks:
            hitl = "✋ Humain requis" if task.get("human_in_loop") else "🤖 Automatique"
            deps = ", ".join(task.get("depends_on", [])) or "Aucune"
            icon = {"A8": "🛡️", "A2": "🏗️", "A3": "⚙️",
                    "A4": "🚀", "A5": "📊"}.get(task["agent"], "🤖")

            st.markdown(
                f"{icon} **{task['task_id']}** — Agent {task['agent']} | "
                f"{hitl} | Dépend de: `{deps}`"
            )

        # ── Statut orchestrateur ──────────────────────────────────────────────
        st.markdown("#### 📡 Statut de l'Orchestrateur (A0)")
        st.markdown(orchestration.get("message", ""))

        published = orchestration.get("tasks_published", [])
        waiting = orchestration.get("tasks_waiting_human", [])

        col1, col2 = st.columns(2)
        with col1:
            st.metric("Tâches lancées", len(published))
        with col2:
            st.metric("En attente confirmation", len(waiting))

        if waiting:
            st.warning(
                f"⚠️ Ces tâches attendent votre approbation : {', '.join(waiting)}"
            )

    # Bouton recommencer
    st.markdown("---")
    if st.button("🔄 Nouvelle requête", use_container_width=True):
        st.session_state.step = "input"
        st.session_state.intent_result = None
        st.session_state.final_result = None
        st.rerun()