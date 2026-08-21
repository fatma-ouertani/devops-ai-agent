"""
AIDA — Interface Streamlit v2
Interface professionnelle avec affichage complet de tous les agents.
"""
import streamlit as st
import requests
import json
import time
import os
os.environ["STREAMLIT_SERVER_HEADLESS"] = "true"

st.set_page_config(
    page_title="AIDA — DevOps Agent",
    page_icon="🤖",
    layout="wide",
    initial_sidebar_state="expanded"
)

API_URL = "http://localhost:8765"

st.markdown("""
<style>
#MainMenu, footer, header { visibility: hidden; }
.aida-title {
    background: linear-gradient(135deg, #1B2559 0%, #2D4A8A 100%);
    padding: 1.5rem 2rem;
    border-radius: 12px;
    color: white;
    margin-bottom: 1.5rem;
}
.agent-card {
    background: white;
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    padding: 1rem;
    margin: 0.5rem 0;
}
.agent-card-success  { border-left: 4px solid #10B981; background: #f0fdf4; }
.agent-card-waiting  { border-left: 4px solid #F59E0B; background: #fffbeb; }
.agent-card-error    { border-left: 4px solid #EF4444; background: #fef2f2; }
.agent-card-running  { border-left: 4px solid #3B82F6; background: #eff6ff; }
.sidebar-section {
    background: #f8fafc;
    border-radius: 8px;
    padding: 0.8rem;
    margin: 0.5rem 0;
}
</style>
""", unsafe_allow_html=True)


def score_icon(v):
    if v >= 70: return "🔴"
    if v >= 40: return "🟡"
    return "🟢"


STRATEGY_CONFIG = {
    "ROLLING":     {"icon": "🔄", "color": "#10B981", "desc": "Mise à jour progressive — zéro downtime"},
    "CANARY":      {"icon": "🐦", "color": "#3B82F6", "desc": "5% du trafic d'abord — montée progressive"},
    "BLUE_GREEN":  {"icon": "💎", "color": "#8B5CF6", "desc": "Double environnement — rollback 2 secondes"},
    "DARK_LAUNCH": {"icon": "🌙", "color": "#6B7280", "desc": "Déploiement silencieux — 0% trafic"},
    "DEFER":       {"icon": "⏸️",  "color": "#EF4444", "desc": "Reporter à un moment plus favorable"},
}

AGENT_CONFIG = {
    "A0": {"name": "Orchestrateur",  "icon": "🎯", "color": "#1B2559"},
    "A1": {"name": "Planner",        "icon": "🧠", "color": "#3B82F6"},
    "A2": {"name": "Infrastructure", "icon": "🏗️", "color": "#F59E0B"},
    "A3": {"name": "CI/CD",          "icon": "⚙️", "color": "#10B981"},
    "A4": {"name": "Deployment",     "icon": "🚀", "color": "#8B5CF6"},
    "A5": {"name": "Monitor",        "icon": "📊", "color": "#06B6D4"},
    "A6": {"name": "Debug/AIOps",    "icon": "🔬", "color": "#EF4444"},
    "A7": {"name": "Feedback",       "icon": "🔄", "color": "#84CC16"},
    "A8": {"name": "Security",       "icon": "🛡️", "color": "#DC2626"},
}


for key, val in [
    ("step", "input"),
    ("intent_result", None),
    ("final_result", None),
    ("pending_payload", {}),
    ("chat_history", []),
    ("agent_results", {}),
    ("a4_approved_result", None),
    ("post_approval_agents", {}),
]:
    if key not in st.session_state:
        st.session_state[key] = val


def _display_post_agents(post_agents: dict):
    """Affiche les agents A5, A6, A7 après confirmation du déploiement."""
    if not post_agents:
        return
    st.markdown("---")
    st.markdown("### 🔁 Agents post-déploiement")
    for agent_id, agent_res in post_agents.items():
        cfg    = AGENT_CONFIG.get(agent_id, {"icon": "🤖", "name": agent_id})
        status = agent_res.get("status", "UNKNOWN")
        output = agent_res.get("output", {})
        with st.expander(
            f"{cfg['icon']} Agent {agent_id} — {cfg['name']} · {status}",
            expanded=True
        ):
            if agent_id == "A5":
                metrics   = output.get("metrics", {})
                anomalies = output.get("anomalies", [])
                mc1, mc2, mc3, mc4 = st.columns(4)
                with mc1:
                    er = metrics.get("error_rate", 0) or 0
                    st.metric("Error rate", f"{er:.2%}")
                with mc2:
                    lp = metrics.get("latency_p95", 0) or 0
                    st.metric("Latence P95", f"{lp:.2f}s")
                with mc3:
                    cpu = metrics.get("cpu_usage", 0) or 0
                    st.metric("CPU", f"{cpu:.1f}%")
                with mc4:
                    mem = metrics.get("memory_usage", 0) or 0
                    st.metric("Mémoire", f"{mem:.0f}Mi")
                if anomalies:
                    st.warning(f"⚠️ {len(anomalies)} anomalie(s) détectée(s)")
                    for a in anomalies:
                        icon = "🔴" if a.get("severity") == "critical" else "🟡"
                        st.markdown(f"{icon} **{a['type']}** : {a.get('message', '')}")
                else:
                    st.success("✅ Aucune anomalie — toutes les métriques normales")
                dashboard = output.get("dashboard", {})
                if dashboard.get("success") and dashboard.get("url"):
                    st.markdown(f"📊 [Ouvrir le dashboard Grafana]({dashboard['url']})")

            elif agent_id == "A6":
                col1, col2 = st.columns(2)
                with col1:
                    st.markdown(f"**Incident :** `{output.get('incident_type', '—')}`")
                    st.markdown(f"**Sévérité :** `{output.get('severity', '—')}`")
                    confidence = output.get("confidence", 0)
                    icon = "🟢" if confidence >= 0.7 else "🟡"
                    st.markdown(f"**Confiance :** {icon} `{confidence}`")
                    rag = output.get("similar_incident_found", False)
                    st.markdown(f"**RAG :** {'✅ Incident similaire trouvé' if rag else '❌ Première occurrence'}")
                with col2:
                    st.markdown("**Cause racine :**")
                    st.info(output.get("root_cause", "Aucun incident détecté"))
                analysis_5w = output.get("analysis_5w", {})
                if analysis_5w:
                    with st.expander("🔍 Analyse 5W"):
                        for k, label in [
                            ("who","👤 Who"), ("what","❓ What"),
                            ("when","⏰ When"), ("where","📍 Where"), ("why","🎯 Why")
                        ]:
                            if analysis_5w.get(k):
                                st.markdown(f"**{label} :** {analysis_5w[k]}")
                if output.get("fix_command"):
                    st.markdown("**Commande de fix :**")
                    st.code(output["fix_command"], language="bash")

            elif agent_id == "A7":
                col1, col2 = st.columns(2)
                with col1:
                    rag_ok = output.get("rag_updated", False)
                    st.markdown(f"**RAG ChromaDB :** {'✅ Mis à jour' if rag_ok else '❌ Échec'}")
                    if rag_ok:
                        st.caption("Le prochain incident similaire sera résolu plus vite")
                with col2:
                    pg_ok = output.get("postgres_updated", False)
                    st.markdown(f"**PostgreSQL :** {'✅ Sauvegardé' if pg_ok else '❌ Échec'}")
                    if pg_ok:
                        st.caption("org_patterns mis à jour pour le Context Scorer")
                st.success(output.get("message", "Mémoire organisationnelle mise à jour"))

            else:
                st.json(output if output else {"status": status})


# ── SIDEBAR ───────────────────────────────────────────────────────────────────
with st.sidebar:
    st.markdown("## ⚙️ Configuration")
    token = st.text_input(
        "Token d'accès",
        value="dev-token",
        type="password",
        help="dev-token fonctionne en mode développement"
    )
    st.markdown("---")
    st.markdown("### 🔌 Status services")
    if st.button("🔄 Vérifier", use_container_width=True):
        services = {
            "FastAPI :8765":    "http://localhost:8765/health",
            "ChromaDB :8001":   "http://localhost:8001/api/v2/heartbeat",
            "Vault :8200":      "http://localhost:8200/v1/sys/health",
            "Ollama :11434":    "http://localhost:11434/api/tags",
            "Grafana :3000":    "http://localhost:3000/api/health",
            "Prometheus :9091": "http://localhost:9091/-/healthy",
        }
        for name, url in services.items():
            try:
                r = requests.get(url, timeout=2)
                if r.status_code in [200, 473]:
                    st.success(f"✅ {name}")
                else:
                    st.warning(f"⚠️ {name} ({r.status_code})")
            except Exception:
                st.error(f"❌ {name}")
    st.markdown("---")
    st.markdown("### 🤖 Modèles LLM")
    st.markdown("""
    <div class="sidebar-section">
    <small>
    • <b>qwen3:8b</b> — Guard, Intent, Planner<br>
    • <b>qwen2.5-coder:7b</b> — A2, A3, A4<br>
    • <b>deepseek-r1:14b</b> — A6 Debug<br>
    • <b>gemma3:4b</b> — A5, A7
    </small>
    </div>
    """, unsafe_allow_html=True)
    st.markdown("---")
    st.markdown("### 📊 RAG ChromaDB")
    st.markdown("""
    <div class="sidebar-section">
    <small>
    • terraform_examples : 43 docs<br>
    • cicd_templates : 82 docs<br>
    • k8s_manifests : 120 docs<br>
    • incidents_history : 34+ docs
    </small>
    </div>
    """, unsafe_allow_html=True)
    if st.session_state.step != "input":
        st.markdown("---")
        if st.button("🔄 Nouvelle requête", use_container_width=True, type="secondary"):
            for key in ["step", "intent_result", "final_result", "pending_payload",
                        "agent_results", "a4_approved_result", "post_approval_agents"]:
                st.session_state[key] = "input" if key == "step" else (
                    {} if key in ["pending_payload", "agent_results", "post_approval_agents"]
                    else None
                )
            st.rerun()


# ── HEADER ────────────────────────────────────────────────────────────────────
st.markdown("""
<div class="aida-title">
    <h1 style="margin:0; font-size:2rem;">🤖 AIDA — Autonomous Intelligent DevOps Agent</h1>
    <p style="margin:0.3rem 0 0 0; opacity:0.85; font-size:0.95rem;">
        Système multi-agents IA · LLMs locaux · Zero Trust · RAG ChromaDB · Human in the Loop
    </p>
</div>
""", unsafe_allow_html=True)


# ══════════════════════════════════════════════════════════════════════════════
# ÉTAPE 1 — INPUT
# ══════════════════════════════════════════════════════════════════════════════
if st.session_state.step == "input":
    for msg in st.session_state.chat_history[-6:]:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    with st.form("chat_form", clear_on_submit=False):
        col1, col2 = st.columns([3, 1])
        with col1:
            message = st.text_area(
                "Votre requête",
                placeholder="Ex: déploie mon app Flask en urgence en production",
                height=90
            )
        with col2:
            repo_url = st.text_input("Repo Git", placeholder="https://github.com/user/app")
            environment = st.selectbox("Environnement", ["staging", "production"])
        submitted = st.form_submit_button("🚀 Envoyer", type="primary", use_container_width=True)

    if submitted and message:
        st.session_state.chat_history.append({
            "role": "user",
            "content": f"**Requête :** {message}\n\n**Repo :** {repo_url or 'Aucun'} | **Env :** {environment}"
        })
        with st.spinner("🔍 AIDA analyse le contexte..."):
            try:
                resp = requests.post(
                    f"{API_URL}/api/v1/chat",
                    json={"message": message, "repo_url": repo_url or None,
                          "environment": environment, "confirmed": False},
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=1200
                )
                if resp.status_code == 200:
                    st.session_state.intent_result = resp.json()
                    st.session_state.pending_payload = {
                        "message": message,
                        "repo_url": repo_url or None,
                        "environment": environment,
                    }
                    st.session_state.step = "analysis"
                    st.rerun()
                elif resp.status_code == 400:
                    st.error(f"🛡️ Guard LLM — Requête bloquée : {resp.json().get('detail', '')}")
                elif resp.status_code == 403:
                    st.error(f"🔒 Accès refusé : {resp.json().get('detail', '')}")
                else:
                    st.error(f"Erreur {resp.status_code}")
            except requests.Timeout:
                st.error("⏱️ Timeout — Le backend met trop de temps.")
            except Exception as e:
                st.error(f"❌ Erreur : {e}")


# ══════════════════════════════════════════════════════════════════════════════
# ÉTAPE 2 — ANALYSE INTENT COMPILER
# ══════════════════════════════════════════════════════════════════════════════
elif st.session_state.step == "analysis":
    data         = st.session_state.intent_result
    scores       = data.get("scores", {})
    strategy     = data.get("proposed_strategy", "ROLLING")
    signals      = data.get("signals", {})
    repo_det     = data.get("repo_detected", {})
    strategy_cfg = STRATEGY_CONFIG.get(strategy, STRATEGY_CONFIG["ROLLING"])
    payload      = st.session_state.pending_payload

    st.markdown(f"""
    <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;
    padding:1rem;margin-bottom:1rem;">
        <b>🔍 Requête :</b> {payload.get('message','')}<br>
        <small><b>Repo :</b> <a href="{payload.get('repo_url','#')}">{payload.get('repo_url','Aucun')}</a>
        &nbsp;|&nbsp; <b>Env :</b> {payload.get('environment','staging')}</small>
    </div>
    """, unsafe_allow_html=True)

    st.markdown("### 🧠 Analyse de l'Intent Compiler")

    with st.expander("📡 Signaux contextuels collectés automatiquement", expanded=True):
        c1, c2, c3 = st.columns(3)
        with c1:
            st.metric("Jour", signals.get("day", "—"))
            st.metric("Heure", f"{signals.get('hour', '—')}h")
        with c2:
            st.metric("Budget cloud", f"{signals.get('budget_percent', 75)}%")
            st.metric("Audit dans", f"{signals.get('audit_in_days', 30)} jours")
        with c3:
            st.metric("Langage détecté", repo_det.get("language", "—"))
            st.metric("Framework détecté", repo_det.get("framework", "—"))

    st.markdown("#### 📊 Les 4 scores calculés")
    c1, c2, c3, c4 = st.columns(4)
    for col, (key, label) in zip(
        [c1, c2, c3, c4],
        [("risk","RISQUE"), ("cost","COÛT"), ("compliance","CONFORMITÉ"), ("urgency","URGENCE")]
    ):
        v = scores.get(key, 0)
        with col:
            st.metric(f"{score_icon(v)} {label}", f"{v}/100")

    st.markdown(f"""
    <div style="background:{strategy_cfg['color']}18;border:2px solid {strategy_cfg['color']};
    border-radius:10px;padding:1rem;margin:1rem 0;">
        <h3 style="margin:0;color:{strategy_cfg['color']};">
            {strategy_cfg['icon']} Stratégie recommandée : {strategy}
        </h3>
        <p style="margin:0.3rem 0 0 0;color:#374151;">{strategy_cfg['desc']}</p>
    </div>
    """, unsafe_allow_html=True)

    if data.get("explanation"):
        st.info(f"💬 {data['explanation']}")
    if data.get("alternative"):
        st.caption(f"Alternative possible : {data['alternative']}")

    if repo_det and repo_det.get("language") != "unknown":
        with st.expander("📂 Repo analysé — détection complète", expanded=True):
            c1, c2, c3 = st.columns(3)
            with c1:
                st.markdown("**Stack technique**")
                st.write(f"🔤 Langage : `{repo_det.get('language', '—')}`")
                st.write(f"⚡ Framework : `{repo_det.get('framework', '—')}`")
                st.write(f"📦 Dépendances : {repo_det.get('dependencies_count', 0)}")
                st.write(f"🎯 Type projet : `{repo_det.get('project_type', '—')}`")
            with c2:
                st.markdown("**Infrastructure**")
                st.write(f"🐳 Dockerfile : {'✅' if repo_det.get('has_dockerfile') else '❌'}")
                st.write(f"🐙 Docker Compose : {'✅' if repo_det.get('has_docker_compose') else '❌'}")
                st.write(f"⚡ Terraform : {'✅' if repo_det.get('has_terraform') else '❌'}")
                st.write(f"☸️ Kubernetes : {'✅' if repo_det.get('has_kubernetes') else '❌'}")
            with c3:
                st.markdown("**CI/CD & Qualité**")
                st.write(f"⚙️ GitHub Actions : {'✅' if repo_det.get('has_github_actions') else '❌'}")
                st.write(f"🧪 Tests : {'✅' if repo_det.get('has_tests') else '❌'} ({repo_det.get('test_framework') or '—'})")
                st.write(f"📏 Linting : {'✅' if repo_det.get('has_linting') else '❌'}")
                st.write(f"💚 Health endpoint : {'✅' if repo_det.get('has_health_endpoint') else '❌'}")

    st.markdown("---")
    st.markdown("### ✋ Human in the Loop — Votre décision")
    st.warning("Le système attend votre confirmation avant de lancer les agents.")

    c1, c2 = st.columns(2)
    with c1:
        if st.button(f"✅ Confirmer — Lancer {strategy}", type="primary", use_container_width=True):
            st.session_state.step = "confirmed"
            st.rerun()
    with c2:
        if st.button("❌ Annuler", use_container_width=True):
            st.session_state.chat_history.append({
                "role": "assistant", "content": "❌ Déploiement annulé."
            })
            st.session_state.step = "input"
            st.session_state.intent_result = None
            st.rerun()


# ══════════════════════════════════════════════════════════════════════════════
# ÉTAPE 3 — LANCEMENT AGENTS
# ══════════════════════════════════════════════════════════════════════════════
elif st.session_state.step == "confirmed":
    with st.spinner("🚀 Lancement des agents AIDA..."):
        try:
            resp = requests.post(
                f"{API_URL}/api/v1/chat",
                json={**st.session_state.pending_payload, "confirmed": True},
                headers={"Authorization": f"Bearer {token}"},
                timeout=1200
            )
            if resp.status_code == 200:
                st.session_state.final_result = resp.json()
                st.session_state.step = "done"
                st.rerun()
            else:
                st.error(f"Erreur {resp.status_code}: {resp.text[:200]}")
                st.session_state.step = "input"
        except Exception as e:
            st.error(f"Erreur : {e}")
            st.session_state.step = "input"


# ══════════════════════════════════════════════════════════════════════════════
# ÉTAPE 4 — RÉSULTATS COMPLETS
# ══════════════════════════════════════════════════════════════════════════════
elif st.session_state.step == "done":
    data            = st.session_state.final_result
    plan            = data.get("plan", {})
    orchestration   = data.get("orchestration", {})
    agent_results   = data.get("agent_results", {})
    deployment_id   = data.get("deployment_id", "—")
    intent_strategy = data.get("strategy", "ROLLING")

    st.markdown(f"""
    <div style="background:#D1FAE5;border:2px solid #10B981;border-radius:12px;
    padding:1.2rem;margin-bottom:1.5rem;">
        <h2 style="margin:0;color:#065F46;">✅ Déploiement lancé avec succès</h2>
        <p style="margin:0.3rem 0 0;color:#047857;">
            ID : <code>{deployment_id}</code> &nbsp;|&nbsp;
            Stratégie : <b>{intent_strategy}</b> &nbsp;|&nbsp;
            {len(plan.get('tasks', []))} agents coordonnés
        </p>
    </div>
    """, unsafe_allow_html=True)

    tasks     = plan.get("tasks", [])
    published = orchestration.get("tasks_published", [])
    waiting   = orchestration.get("tasks_waiting_human", [])

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.metric("Agents coordonnés", len(tasks))
    with c2:
        st.metric("Tâches lancées", len(published))
    with c3:
        st.metric("En attente humain", len(waiting))
    with c4:
        st.metric("Statut", "✅ OK" if not waiting else "⏳ Attente")

    st.markdown("---")
    st.markdown("### 📋 Plan de déploiement — DAG des tâches")
    for task in tasks:
        agent_id_t = task.get("agent", "A0")
        cfg_t      = AGENT_CONFIG.get(agent_id_t, {"icon": "🤖", "name": agent_id_t})
        hitl       = task.get("human_in_loop", False)
        deps       = ", ".join(task.get("depends_on", [])) or "Aucune"
        card_class = "agent-card-waiting" if hitl else "agent-card-success"
        st.markdown(f"""
        <div class="agent-card {card_class}">
            <b>{cfg_t['icon']} {task['task_id']}</b> — Agent {agent_id_t} ({cfg_t['name']})
            &nbsp;|&nbsp;
            {'✋ Approbation humaine requise' if hitl else '🤖 Automatique'}
            &nbsp;|&nbsp; <small>Dépend de: <code>{deps}</code></small>
        </div>
        """, unsafe_allow_html=True)

    if agent_results:
        st.markdown("---")
        st.markdown("### 🤖 Résultats détaillés par agent")

        for agent_id, result in agent_results.items():
            cfg    = AGENT_CONFIG.get(agent_id, {"icon": "🤖", "name": agent_id})
            status = result.get("status", "UNKNOWN")
            output = result.get("output", {})

            card_class = {
                "COMPLETED":     "agent-card-success",
                "WAITING_HUMAN": "agent-card-waiting",
                "ERROR":         "agent-card-error",
                "TIMEOUT":       "agent-card-error",
            }.get(status, "agent-card-running")

            with st.expander(
                f"{cfg['icon']} Agent {agent_id} — {cfg['name']} · {status}",
                expanded=(status == "WAITING_HUMAN")
            ):

                # ── A2 Infrastructure ─────────────────────────────────────────
                if agent_id == "A2":
                    framework = output.get("framework", "—")
                    st.success(f"✅ Terraform généré — {framework}")
                    col1, col2 = st.columns(2)
                    with col1:
                        st.markdown(f"**Framework :** `{framework}`")
                        st.markdown(f"**Environnement :** `{output.get('environment', '—')}`")
                        st.markdown(f"**Approbation requise :** {'✅ Oui' if output.get('human_approval_required') else '❌ Non'}")
                        if output.get("rag_docs_used"):
                            st.markdown(f"**RAG docs utilisés :** {output['rag_docs_used']}")
                    with col2:
                        if output.get("description"):
                            st.info(output["description"])
                    files = output.get("files", {})
                    if files:
                        st.markdown("**Fichiers générés :**")
                        for fname, content in files.items():
                            lines = content.count('\n') + 1
                            with st.expander(f"📄 {fname} — {lines} lignes"):
                                st.code(content, language="hcl")

                # ── A3 CI/CD ──────────────────────────────────────────────────
                elif agent_id == "A3":
                    attempts  = output.get("attempts", 1)
                    committed = output.get("committed", False)
                    st.success(f"✅ Pipeline YAML généré — attempt={attempts}")
                    col1, col2 = st.columns(2)
                    with col1:
                        st.markdown(f"**Framework :** `{output.get('framework', '—')}`")
                        st.markdown(f"**Stratégie :** `{output.get('strategy', '—')}`")
                        st.markdown(f"**Tentatives :** {attempts}/3")
                        if output.get("rag_docs_used"):
                            st.markdown(f"**RAG docs utilisés :** {output['rag_docs_used']}")
                    with col2:
                        st.markdown(f"**Commité GitHub :** {'✅' if committed else '❌'}")
                        if output.get("commit_url"):
                            url = output['commit_url']
                            st.markdown(f"**[Voir le commit GitHub]({url})**")
                        pass_rate = "pass@1 ✅" if attempts == 1 else f"pass@{attempts}"
                        st.markdown(f"**Performance :** {pass_rate}")
                    if output.get("pipeline_yaml"):
                        with st.expander("📄 Pipeline YAML complet"):
                            st.code(output["pipeline_yaml"], language="yaml")

                # ── A4 Deployment ─────────────────────────────────────────────
                elif agent_id == "A4":
                    strategy_name = output.get("strategy", intent_strategy)
                    cfg_s = STRATEGY_CONFIG.get(strategy_name, STRATEGY_CONFIG["ROLLING"])

                    if status == "WAITING_HUMAN":
                        st.warning("✋ Approbation humaine requise avant le déploiement réel")
                        task_id_hitl = output.get("task_id", "task_deploy")

                        col1, col2 = st.columns(2)
                        with col1:
                            st.markdown(f"**Stratégie :** `{strategy_name}`")
                            st.markdown(f"**Environnement :** `{output.get('environment', 'staging')}`")
                            st.markdown(f"**Tâche ID :** `{task_id_hitl}`")
                        with col2:
                            st.markdown(f"**Deployment ID :** `{deployment_id}`")
                            st.markdown("**Action requise :** Confirmer ou rejeter")

                        st.markdown("---")

                        if st.session_state.a4_approved_result:
                            approved_out    = st.session_state.a4_approved_result
                            kubectl_applied = approved_out.get("kubectl_applied", False)
                            kubectl_out     = approved_out.get("kubectl_output", "")
                            manifests_done  = approved_out.get("manifests", {})
                            kubectl_cmd     = approved_out.get("kubectl_command", "")

                            if kubectl_applied:
                                st.success("✅ Déploiement réel exécuté sur Minikube")
                                if kubectl_out:
                                    st.code(kubectl_out, language="bash")
                            else:
                                st.info("✅ Déploiement approuvé — manifests sauvegardés")
                                if kubectl_out:
                                    st.caption(f"kubectl : {kubectl_out}")

                            if manifests_done:
                                st.markdown(f"**{len(manifests_done)} fichiers générés :**")
                                for fname in manifests_done.keys():
                                    st.markdown(f"&nbsp;&nbsp;📄 `{fname}`")

                            if kubectl_cmd:
                                st.markdown("**Commande kubectl :**")
                                st.code(kubectl_cmd, language="bash")

                            # ── Afficher A5 A6 A7 post-approbation ────────────
                            _display_post_agents(st.session_state.post_approval_agents)

                        else:
                            btn1, btn2 = st.columns(2)
                            with btn1:
                                if st.button(
                                    "✅ Confirmer le déploiement",
                                    key=f"approve_{agent_id}",
                                    type="primary",
                                    use_container_width=True
                                ):
                                    with st.spinner("⏳ Exécution du déploiement + agents post-déploiement..."):
                                        try:
                                            resp_approve = requests.post(
                                                f"{API_URL}/api/v1/approve",
                                                json={
                                                    "deployment_id": deployment_id,
                                                    "task_id": task_id_hitl,
                                                    "action": "approve"
                                                },
                                                headers={"Authorization": f"Bearer {token}"},
                                                timeout=600
                                            )
                                            if resp_approve.status_code == 200:
                                                r            = resp_approve.json()
                                                agent_result = r.get("result", {})
                                                approved_out = agent_result.get("output", {})

                                                st.session_state.a4_approved_result = approved_out
                                                st.session_state.post_approval_agents = r.get(
                                                    "post_approval_agents", {}
                                                )

                                                kubectl_applied = approved_out.get("kubectl_applied", False)
                                                kubectl_out     = approved_out.get("kubectl_output", "")
                                                manifests_done  = approved_out.get("manifests", {})
                                                kubectl_cmd     = approved_out.get("kubectl_command", "")

                                                if kubectl_applied:
                                                    st.success("✅ Déploiement réel exécuté sur Minikube")
                                                    if kubectl_out:
                                                        st.code(kubectl_out, language="bash")
                                                    st.balloons()
                                                else:
                                                    st.info("✅ Déploiement approuvé — manifests sauvegardés")
                                                    if kubectl_out:
                                                        st.caption(f"kubectl : {kubectl_out}")

                                                if manifests_done:
                                                    st.markdown(f"**{len(manifests_done)} fichiers générés :**")
                                                    for fname in manifests_done.keys():
                                                        st.markdown(f"&nbsp;&nbsp;📄 `{fname}`")

                                                if kubectl_cmd:
                                                    st.markdown("**Commande kubectl :**")
                                                    st.code(kubectl_cmd, language="bash")

                                                # Afficher A5 A6 A7
                                                _display_post_agents(
                                                    st.session_state.post_approval_agents
                                                )

                                            else:
                                                st.error(f"Erreur {resp_approve.status_code} : {resp_approve.text[:100]}")

                                        except requests.Timeout:
                                            st.error("⏱️ Timeout — agents post-déploiement trop longs")
                                        except Exception as e:
                                            st.error(f"Erreur : {e}")

                            with btn2:
                                if st.button(
                                    "❌ Rejeter le déploiement",
                                    key=f"reject_{agent_id}",
                                    use_container_width=True
                                ):
                                    try:
                                        requests.post(
                                            f"{API_URL}/api/v1/approve",
                                            json={
                                                "deployment_id": deployment_id,
                                                "task_id": task_id_hitl,
                                                "action": "reject"
                                            },
                                            headers={"Authorization": f"Bearer {token}"},
                                            timeout=30
                                        )
                                        st.warning("❌ Déploiement rejeté par l'opérateur")
                                    except Exception as e:
                                        st.error(f"Erreur : {e}")

                    else:
                        kubectl_applied = output.get("kubectl_applied", False)
                        kubectl_out     = output.get("kubectl_output", "")
                        manifests       = output.get("manifests", {})
                        kubectl_cmd     = output.get("kubectl_command", "")

                        if kubectl_applied:
                            st.success(f"✅ Déploiement réel exécuté sur Minikube — {strategy_name}")
                            if kubectl_out:
                                st.code(kubectl_out, language="bash")
                        else:
                            st.success(f"{cfg_s['icon']} Manifests {strategy_name} générés")
                            if kubectl_out:
                                st.caption(f"kubectl : {kubectl_out}")

                        col1, col2 = st.columns(2)
                        with col1:
                            st.markdown(f"**Stratégie :** `{strategy_name}`")
                            st.markdown(f"**Environnement :** `{output.get('environment', '—')}`")
                            st.markdown(f"**Fichiers générés :** {len(manifests)}")
                        with col2:
                            if kubectl_cmd:
                                st.markdown("**Commande kubectl :**")
                                st.code(kubectl_cmd, language="bash")

                        if manifests:
                            for fname, content in manifests.items():
                                lang = "markdown" if fname.endswith(".md") else "yaml"
                                with st.expander(f"📄 {fname}"):
                                    st.code(content, language=lang)

                # ── A5 Monitor ────────────────────────────────────────────────
                elif agent_id == "A5":
                    metrics   = output.get("metrics", {})
                    anomalies = output.get("anomalies", [])
                    st.markdown("**Métriques collectées :**")
                    mc1, mc2, mc3, mc4 = st.columns(4)
                    with mc1:
                        er = metrics.get("error_rate", 0) or 0
                        st.metric("Error rate", f"{er:.2%}")
                    with mc2:
                        lp = metrics.get("latency_p95", 0) or 0
                        st.metric("Latence P95", f"{lp:.2f}s")
                    with mc3:
                        cpu = metrics.get("cpu_usage", 0) or 0
                        st.metric("CPU", f"{cpu:.1f}%")
                    with mc4:
                        mem = metrics.get("memory_usage", 0) or 0
                        st.metric("Mémoire", f"{mem:.0f}Mi")
                    if anomalies:
                        st.warning(f"⚠️ {len(anomalies)} anomalie(s) détectée(s)")
                        for a in anomalies:
                            icon = "🔴" if a.get("severity") == "critical" else "🟡"
                            st.markdown(f"{icon} **{a['type']}** : {a.get('message', '')}")
                    else:
                        st.success("✅ Aucune anomalie — toutes les métriques normales")
                    dashboard = output.get("dashboard", {})
                    if dashboard.get("success") and dashboard.get("url"):
                        st.markdown(f"📊 [Ouvrir le dashboard Grafana]({dashboard['url']})")

                # ── A6 Debug ──────────────────────────────────────────────────
                elif agent_id == "A6":
                    if status == "WAITING_HUMAN":
                        st.warning("✋ Approbation humaine requise avant d'appliquer le fix")
                    col1, col2 = st.columns(2)
                    with col1:
                        st.markdown(f"**Incident :** `{output.get('incident_type', '—')}`")
                        st.markdown(f"**Sévérité :** `{output.get('severity', '—')}`")
                        confidence = output.get("confidence", 0)
                        icon = "🟢" if confidence >= 0.7 else "🟡"
                        st.markdown(f"**Confiance :** {icon} `{confidence}`")
                        rag = output.get("similar_incident_found", False)
                        st.markdown(f"**RAG :** {'✅ Incident similaire trouvé' if rag else '❌ Première occurrence'}")
                    with col2:
                        st.markdown("**Cause racine :**")
                        st.info(output.get("root_cause", "—"))
                    analysis_5w = output.get("analysis_5w", {})
                    if analysis_5w:
                        with st.expander("🔍 Analyse 5W"):
                            for k, label in [
                                ("who","👤 Who"), ("what","❓ What"),
                                ("when","⏰ When"), ("where","📍 Where"), ("why","🎯 Why")
                            ]:
                                if analysis_5w.get(k):
                                    st.markdown(f"**{label} :** {analysis_5w[k]}")
                    if output.get("fix_command"):
                        st.markdown("**Commande de fix :**")
                        st.code(output["fix_command"], language="bash")
                        if output.get("fix_description"):
                            st.caption(output["fix_description"])
                    if status == "WAITING_HUMAN":
                        b1, b2 = st.columns(2)
                        with b1:
                            if st.button("✅ Appliquer le fix", key=f"fix_{agent_id}", type="primary"):
                                st.success("Fix approuvé — sera appliqué par l'opérateur")
                        with b2:
                            if st.button("❌ Ignorer", key=f"ignore_{agent_id}"):
                                st.info("Fix ignoré")

                # ── A7 Feedback ───────────────────────────────────────────────
                elif agent_id == "A7":
                    col1, col2 = st.columns(2)
                    with col1:
                        rag_ok = output.get("rag_updated", False)
                        st.markdown(f"**RAG ChromaDB :** {'✅ Mis à jour' if rag_ok else '❌ Échec'}")
                        if rag_ok:
                            st.caption("Le prochain incident similaire sera résolu plus vite")
                    with col2:
                        pg_ok = output.get("postgres_updated", False)
                        st.markdown(f"**PostgreSQL :** {'✅ Sauvegardé' if pg_ok else '❌ Échec'}")
                        if pg_ok:
                            st.caption("org_patterns mis à jour pour le Context Scorer")
                    st.success(output.get("message", "Mémoire organisationnelle mise à jour"))

                # ── A8 Security ───────────────────────────────────────────────
                elif agent_id == "A8":
                    overall = output.get("overall_status", "UNKNOWN")
                    if overall == "PASS":
                        st.success(f"✅ Scan sécurité : {overall}")
                    else:
                        st.error(f"❌ Scan sécurité : {overall}")
                    scans = output.get("scans", {})
                    for scan_name, scan_result in scans.items():
                        scan_status = scan_result.get("status", "—")
                        icon        = "✅" if scan_status == "PASS" else "❌"
                        findings    = scan_result.get("findings_count", 0)
                        with st.expander(f"{icon} {scan_name} — {scan_status} ({findings} findings)"):
                            for f in scan_result.get("findings", [])[:5]:
                                st.markdown(f"- `{f}`")

                else:
                    st.json(output if output else {"status": status})

    if waiting:
        st.markdown("---")
        st.warning(f"⏳ En attente d'approbation humaine : `{', '.join(waiting)}`")

    st.markdown("---")
    if st.button("🔄 Nouvelle requête", type="primary"):
        for key in ["step", "intent_result", "final_result", "pending_payload",
                    "agent_results", "a4_approved_result", "post_approval_agents"]:
            st.session_state[key] = "input" if key == "step" else (
                {} if key in ["pending_payload", "agent_results", "post_approval_agents"]
                else None
            )
        st.rerun()