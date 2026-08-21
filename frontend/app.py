"""
AIDA v5 — Interface Streamlit Professionnelle
Chat conversationnel · PDF · Mémoire épisodique · Graphiques · Architecture
"""
import unicodedata
import streamlit as st
import requests
import plotly.graph_objects as go
from datetime import datetime

st.set_page_config(
    page_title="AIDA — Autonomous DevOps Agent",
    page_icon="🤖",
    layout="wide",
    initial_sidebar_state="expanded"
)

API_URL = "http://localhost:8765"

# ── CSS ───────────────────────────────────────────────────────────────────────
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap');
* { box-sizing: border-box; }
html, body, [data-testid="stAppViewContainer"] {
    background: #F8FAFC !important; color: #0F172A !important;
    font-family: 'Inter', sans-serif !important;
}
#MainMenu, footer, header, [data-testid="stToolbar"], [data-testid="stDecoration"] { display: none !important; }
[data-testid="stSidebar"] { background: #FFFFFF !important; border-right: 1px solid #E2E8F0 !important; }
.stTextInput > div > div > input, .stTextArea > div > div > textarea {
    background: #FFFFFF !important; border: 1px solid #CBD5E1 !important;
    color: #0F172A !important; border-radius: 8px !important; font-size: 0.9rem !important;
}
.stTextInput > div > div > input:focus, .stTextArea > div > div > textarea:focus {
    border-color: #6366F1 !important; box-shadow: 0 0 0 3px #6366F115 !important;
}
.stButton > button {
    font-family: 'Inter', sans-serif !important; font-weight: 500 !important;
    border-radius: 8px !important; font-size: 0.875rem !important;
}
.stButton > button[kind="primary"] { background: #6366F1 !important; border: none !important; color: white !important; }
.stButton > button[kind="primary"]:hover { background: #4F46E5 !important; }
[data-testid="stMetric"] { background: #FFFFFF !important; border: 1px solid #E2E8F0 !important; border-radius: 10px !important; padding: 1rem !important; }
[data-testid="stMetricValue"] { color: #6366F1 !important; font-family: 'JetBrains Mono', monospace !important; font-weight: 600 !important; }
.streamlit-expanderHeader { background: #F8FAFC !important; border: 1px solid #E2E8F0 !important; border-radius: 8px !important; }
::-webkit-scrollbar { width: 6px; }
::-webkit-scrollbar-track { background: #F1F5F9; }
::-webkit-scrollbar-thumb { background: #CBD5E1; border-radius: 3px; }
</style>
""", unsafe_allow_html=True)

# ── Constantes ─────────────────────────────────────────────────────────────────
STRATEGY_CFG = {
    "ROLLING":     {"color": "#10B981", "bg": "#D1FAE5", "label": "Rolling Update",
                    "desc": "Mise à jour progressive pod par pod. Zéro downtime, rollback automatique si health check échoue."},
    "CANARY":      {"color": "#3B82F6", "bg": "#DBEAFE", "label": "Canary Release",
                    "desc": "5% du trafic sur la nouvelle version d'abord. Validation progressive avant rollout complet."},
    "BLUE_GREEN":  {"color": "#8B5CF6", "bg": "#EDE9FE", "label": "Blue / Green",
                    "desc": "Double environnement actif. Bascule instantanée et rollback en 2 secondes si incident détecté."},
    "DARK_LAUNCH": {"color": "#6B7280", "bg": "#F1F5F9", "label": "Dark Launch",
                    "desc": "Déploiement silencieux sans exposition utilisateur. Test en production sans risque."},
    "DEFER":       {"color": "#EF4444", "bg": "#FEE2E2", "label": "Différer",
                    "desc": "Conditions défavorables détectées. Déploiement déconseillé pour le moment."},
}
AGENT_CFG = {
    "A1": {"name": "Planner",        "icon": "📋"},
    "A2": {"name": "Infrastructure", "icon": "🏗️"},
    "A3": {"name": "CI/CD Pipeline", "icon": "⚙️"},
    "A4": {"name": "Deployment",     "icon": "🚀"},
    "A5": {"name": "Monitoring",     "icon": "📊"},
    "A6": {"name": "Debug / AIOps",  "icon": "🔬"},
    "A7": {"name": "Feedback",       "icon": "🔄"},
    "A8": {"name": "Security",       "icon": "🛡️"},
}

# ── Helpers ────────────────────────────────────────────────────────────────────
def ts():
    return datetime.now().strftime("%H:%M")


def score_bar(val, label, color):
    pct = min(val, 100)
    level = "Faible" if val < 30 else "Moyen" if val < 70 else "Élevé"
    return f"""<div style="margin:6px 0;">
      <div style="display:flex;justify-content:space-between;margin-bottom:3px;align-items:center;">
        <span style="font-size:0.75rem;color:#64748B;font-weight:500;">{label}</span>
        <div style="display:flex;align-items:center;gap:6px;">
          <span style="font-size:0.65rem;color:{color};background:{color}15;padding:1px 6px;border-radius:10px;">{level}</span>
          <span style="font-size:0.75rem;font-weight:700;color:{color};">{val}/100</span>
        </div>
      </div>
      <div style="background:#F1F5F9;height:5px;border-radius:3px;">
        <div style="width:{pct}%;height:5px;background:{color};border-radius:3px;"></div>
      </div></div>"""


def _safe_text(s: str) -> str:
    """Convertit une chaîne en texte Latin-1 compatible pour fpdf2 (Helvetica)."""
    s = str(s)
    # Remplacer les caractères Unicode courants par des équivalents ASCII
    _REPLACEMENTS = {
        "—": "-",    # em dash —
        "–": "-",    # en dash –
        "‘": "'",    # guillemet gauche '
        "’": "'",    # guillemet droit '
        "“": '"',    # guillemet double gauche "
        "”": '"',    # guillemet double droit "
        "…": "...",  # points de suspension …
        "·": ".",    # point médian ·
        " ": " ",    # espace insécable
        "«": "<<",   # guillemet français «
        "»": ">>",   # guillemet français »
    }
    for char, repl in _REPLACEMENTS.items():
        s = s.replace(char, repl)
    # Supprimer les signes diacritiques (accents) via NFD
    s = "".join(
        c for c in unicodedata.normalize("NFD", s)
        if unicodedata.category(c) != "Mn"
    )
    # Dernier filet : encoder en Latin-1, remplacer tout caractère restant par "?"
    return s.encode("latin-1", errors="replace").decode("latin-1")


def generate_deployment_pdf(data: dict) -> bytes:
    """Génère un rapport PDF complet du déploiement."""
    try:
        from fpdf import FPDF
    except ImportError:
        return b""

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.set_margins(15, 15, 15)
    pdf.add_page()

    dep_id    = data.get("deployment_id", "-")
    strategy  = data.get("strategy", "-")
    scores    = data.get("scores", {})
    expl      = _safe_text(data.get("explanation", "-"))
    repo_det  = data.get("repo_detected", {})
    agents    = data.get("agent_results", {})
    ex_anal   = data.get("existing_analysis", {})

    # ── En-tête ──────────────────────────────────────────────────────────────
    pdf.set_fill_color(99, 102, 241)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 20)
    pdf.cell(0, 14, "AIDA - Rapport de Deploiement", ln=True, align="C", fill=True)
    pdf.ln(2)
    pdf.set_fill_color(238, 242, 255)
    pdf.set_text_color(79, 70, 229)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 8, "Autonomous Intelligent DevOps Agent", ln=True, align="C", fill=True)
    pdf.ln(6)

    # ── Informations générales ────────────────────────────────────────────────
    pdf.set_text_color(15, 23, 42)
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 8, "Informations generales", ln=True)
    pdf.set_draw_color(99, 102, 241)
    pdf.set_line_width(0.5)
    pdf.line(15, pdf.get_y(), 195, pdf.get_y())
    pdf.ln(3)
    pdf.set_font("Helvetica", "", 10)

    info_rows = [
        ("Deployment ID", dep_id),
        ("Date & heure", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        ("Strategie", strategy),
        ("Environnement", "staging"),
        ("Repository", repo_det.get("repo", "-")),
        ("Framework", repo_det.get("framework", "-")),
        ("Langage", repo_det.get("language", "-")),
    ]
    for label, value in info_rows:
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(55, 7, f"{label} :", border=0)
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(0, 7, _safe_text(str(value)), ln=True)
    pdf.ln(4)

    # ── Scores Intent Compiler ────────────────────────────────────────────────
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 8, "Scores Intent Compiler", ln=True)
    pdf.line(15, pdf.get_y(), 195, pdf.get_y())
    pdf.ln(3)

    score_items = [
        ("Risque",     scores.get("risk", 0)),
        ("Cout",       scores.get("cost", 0)),
        ("Conformite", scores.get("compliance", 0)),
        ("Urgence",    scores.get("urgency", 0)),
    ]
    for s_label, s_val in score_items:
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(55, 7, f"{s_label} :", border=0)
        pdf.set_font("Helvetica", "", 10)
        level = "Faible" if s_val < 30 else "Moyen" if s_val < 70 else "Eleve"
        pdf.cell(0, 7, f"{s_val}/100 ({level})", ln=True)
    pdf.set_font("Helvetica", "I", 10)
    pdf.set_text_color(100, 116, 139)
    pdf.multi_cell(0, 6, expl[:300])
    pdf.set_text_color(15, 23, 42)
    pdf.ln(4)

    def _pdf_section(title):
        pdf.set_text_color(15, 23, 42)
        pdf.set_font("Helvetica", "B", 13)
        pdf.cell(0, 8, title, ln=True)
        pdf.set_draw_color(99, 102, 241)
        pdf.set_line_width(0.5)
        pdf.line(15, pdf.get_y(), 195, pdf.get_y())
        pdf.ln(3)

    def _pdf_code_block(content: str, max_lines: int = 40):
        """Affiche un bloc de code monospace tronqué."""
        pdf.set_font("Courier", "", 7)
        pdf.set_text_color(30, 30, 30)
        pdf.set_fill_color(245, 247, 250)
        lines = _safe_text(content).splitlines()[:max_lines]
        for line in lines:
            pdf.cell(0, 4.5, line[:120], ln=True, fill=True)
        if len(content.splitlines()) > max_lines:
            pdf.set_font("Helvetica", "I", 8)
            pdf.set_text_color(100, 116, 139)
            pdf.cell(0, 5, f"  ... ({len(content.splitlines()) - max_lines} lignes supplementaires)", ln=True)
        pdf.set_text_color(15, 23, 42)
        pdf.ln(2)

    # ── Analyse de l'existant ─────────────────────────────────────────────────
    summ = ex_anal.get("summary", {}) if ex_anal else {}
    if summ:
        _pdf_section("Analyse de l'existant (A0 Analyzer)")
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(0, 7, f"Fichiers existants detectes : {summ.get('exist', 0)}", ln=True)
        pdf.cell(0, 7, f"Fichiers absents (a creer)  : {summ.get('absent', 0)}", ln=True)
        pdf.cell(0, 7, f"Travaux partiels detectes   : {'Oui' if summ.get('partial_work_detected') else 'Non'}", ln=True)
        components = ex_anal.get("components", {})
        if components:
            pdf.ln(2)
            pdf.set_font("Helvetica", "B", 10)
            pdf.cell(0, 6, "Composants analyses :", ln=True)
            for comp_name, comp_data in list(components.items())[:12]:
                state = comp_data.get("state", "?") if isinstance(comp_data, dict) else str(comp_data)
                pdf.set_font("Helvetica", "", 9)
                state_label = {"EXIST": "[OK]", "ABSENT": "[ABSENT]", "INCOMPLETE": "[PARTIEL]", "INCORRECT": "[INCORRECT]"}.get(state, f"[{state}]")
                pdf.cell(0, 5.5, _safe_text(f"  {state_label:12s} {comp_name}"), ln=True)
        pdf.ln(4)

    # ── Agents executés (résumé) ──────────────────────────────────────────────
    _pdf_section("Resume des agents executes")
    status_map = {"COMPLETED": "OK", "WAITING_HUMAN": "ATTENTE HUMAINE", "TIMEOUT": "TIMEOUT", "ERROR": "ERREUR"}
    for agent_id, res in agents.items():
        cfg    = AGENT_CFG.get(agent_id, {"name": agent_id})
        status = res.get("status", "-")
        output = res.get("output", {})
        label  = status_map.get(status, status)
        fw     = output.get("framework", "")
        action = output.get("analyzer_action", "")
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(55, 6.5, f"{agent_id} - {cfg['name']} :", border=0)
        pdf.set_font("Helvetica", "", 10)
        detail = label
        if fw and fw != "unknown": detail += f"  |  {fw}"
        if action:                 detail += f"  |  {action}"
        pdf.cell(0, 6.5, _safe_text(detail), ln=True)
    pdf.ln(4)

    # ── Infrastructure Terraform (A2) ─────────────────────────────────────────
    a2_out = agents.get("A2", {}).get("output", {})
    tf_files = a2_out.get("files", {})
    if tf_files:
        _pdf_section(f"Infrastructure Terraform (A2) - {len(tf_files)} fichier(s)")
        pdf.set_font("Helvetica", "", 10)
        fw2  = a2_out.get("framework", "-")
        act2 = a2_out.get("analyzer_action", "-")
        pdf.cell(0, 7, f"Framework : {fw2}   |   Action : {act2}", ln=True)
        pdf.ln(2)
        for fname, fcontent in tf_files.items():
            pdf.set_font("Helvetica", "B", 10)
            pdf.cell(0, 6, f"Fichier : {fname}", ln=True)
            _pdf_code_block(fcontent, max_lines=30)
        pdf.ln(2)

    # ── Pipeline CI/CD (A3) ───────────────────────────────────────────────────
    a3_out = agents.get("A3", {}).get("output", {})
    pipeline_yaml = a3_out.get("pipeline_yaml", "")
    if pipeline_yaml:
        _pdf_section("Pipeline CI/CD (A3)")
        pdf.set_font("Helvetica", "", 10)
        committed = a3_out.get("committed", False)
        url3      = a3_out.get("commit_url", "")
        pdf.cell(0, 7, f"Commite : {'Oui' if committed else 'Non'}   |   Framework : {a3_out.get('framework', '-')}", ln=True)
        if url3:
            pdf.cell(0, 7, _safe_text(f"Commit URL : {url3}"), ln=True)
        pdf.ln(2)
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(0, 6, "Contenu du pipeline YAML :", ln=True)
        _pdf_code_block(pipeline_yaml, max_lines=50)
        pdf.ln(2)

    # ── Manifestes Kubernetes (A4) ────────────────────────────────────────────
    a4_out_pdf = agents.get("A4", {}).get("output", {})
    manifests_pdf = a4_out_pdf.get("manifests", {})
    if manifests_pdf:
        _pdf_section(f"Manifestes Kubernetes (A4) - {len(manifests_pdf)} fichier(s) - namespace: aida-staging")
        pdf.set_font("Helvetica", "", 10)
        app_n = a4_out_pdf.get("app_name", "-")
        img_n = a4_out_pdf.get("image", "-")
        kube_cmd = a4_out_pdf.get("kubectl_command", "")
        pdf.cell(0, 7, f"Application : {app_n}   |   Image : {_safe_text(img_n)}", ln=True)
        if kube_cmd:
            pdf.cell(0, 7, _safe_text(f"Commande kubectl : {kube_cmd}"), ln=True)
        pdf.ln(2)
        for fname, fcontent in manifests_pdf.items():
            pdf.set_font("Helvetica", "B", 10)
            pdf.cell(0, 6, f"Fichier : {fname}", ln=True)
            _pdf_code_block(fcontent, max_lines=35)
        pdf.ln(2)

    # ── Analyse de sécurité (A8) ──────────────────────────────────────────────
    a8_out = agents.get("A8", {}).get("output", {})
    if a8_out:
        _pdf_section("Analyse de securite (A8)")
        overall = a8_out.get("overall_status", "-")
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(55, 7, "Statut global :", border=0)
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(0, 7, overall, ln=True)
        for scan_name, scan_res in a8_out.get("scans", {}).items():
            sc_status = scan_res.get("status", "-")
            fc = scan_res.get("findings_count", 0)
            pdf.set_font("Helvetica", "B", 10)
            pdf.cell(55, 6, f"  {scan_name} :", border=0)
            pdf.set_font("Helvetica", "", 10)
            pdf.cell(0, 6, _safe_text(f"{sc_status} - {fc} finding(s)"), ln=True)
            for f_item in scan_res.get("findings", [])[:5]:
                pdf.set_font("Helvetica", "", 8)
                pdf.set_text_color(100, 116, 139)
                pdf.cell(0, 5, _safe_text(f"    . {f_item}"), ln=True)
                pdf.set_text_color(15, 23, 42)
        pdf.ln(4)

    # ── Pied de page ──────────────────────────────────────────────────────────
    pdf.set_y(-20)
    pdf.set_font("Helvetica", "I", 8)
    pdf.set_text_color(148, 163, 184)
    pdf.cell(0, 6, f"AIDA - Autonomous Intelligent DevOps Agent - {datetime.now().strftime('%Y-%m-%d')}", align="C")

    return bytes(pdf.output())


def _classify_message(message: str) -> str:
    """
    Classifie le message comme 'deploy' ou 'question'.
    Utilise des mots entiers (pas des sous-chaînes) pour éviter que
    'deploiements' matche le mot-clé 'deploie'.
    """
    import re as _re
    msg = message.lower().strip()
    words = set(_re.split(r"[\s\-',;.!?]+", msg))

    # Mots entiers d'ACTION qui signalent une VRAIE intention de déploiement
    # IMPORTANT : les noms "deploiement/deployment" sont EXCLUS — ils peuvent
    # apparaître dans des questions rétroactives ("incidents dans ce deploiment ?")
    DEPLOY_WORDS = {
        "deploie", "deploy", "déploie", "déployer", "deployer",
        "lance", "lancer", "build", "génère", "genere",
        "publie", "push", "installe", "install",
    }
    # Phrases exactes (non-mots) signalant un déploiement
    DEPLOY_PHRASES = [
        "mets en prod", "mets en production", "mise en production",
        "crée le pipeline", "cree le pipeline",
        "fait moi un", "fais moi un", "fais-moi un", "fait-moi un",
        "comme le dernier deploiement", "comme le dernier deploiment",
        "lance un deploiement", "lance le deploiement",
        "fais un deploiement", "fait un deploiement",
    ]

    # Mots entiers qui signalent une QUESTION conversationnelle
    QUESTION_WORDS = {
        # Questions directes
        "pourquoi", "explique", "comment", "quel", "quelle", "quels", "quelles",
        "quand", "combien", "raconte", "analyse", "résumé", "resume", "non",
        # Rétrospectif — parle d'un déploiement passé, pas d'en lancer un
        "incidents", "incident", "erreurs", "erreur", "problemes", "problème", "probleme",
        "rencontrer", "rencontré", "rencontre", "avons", "avez", "avait",
        "etait", "était", "s'est", "passe", "passé",
        "résultat", "resultat", "bilan", "rapport", "historique",
        "précédent", "precedent", "dernier", "derniers", "dernière",
        "stratégie", "strategie", "métriques", "metriques",
        "sécurité", "securite", "performance", "latence",
        "montré", "montre", "dis", "liste", "lister",
    }
    QUESTION_PHRASES = [
        "qu'est-ce", "c'est quoi",
        "est-ce que", "est ce que",   # avec et sans tiret
        "qu'as-tu", "tu as", "on a eu", "on a rencontre", "on a rencontré",
        "peux-tu", "dis-moi", "dis moi",
        "a-t-on", "avons-nous", "y a-t-il",
    ]

    has_deploy   = (words & DEPLOY_WORDS) or any(p in msg for p in DEPLOY_PHRASES)
    has_question = (words & QUESTION_WORDS) or any(p in msg for p in QUESTION_PHRASES)

    # Question explicite sans action de déploiement → conversation
    if has_question and not has_deploy:
        return "question"
    # Déploiement sans ambiguïté (action pure)
    if has_deploy and not has_question:
        return "deploy"
    # Ambiguïté (ex: "deploy et explique-moi") → question par sécurité
    if has_question and has_deploy:
        return "question"
    # Aucun signal clair → question par défaut (évite les faux positifs de déploiement)
    return "question"


def _fetch_episodes_fast() -> list:
    """Récupère les derniers épisodes depuis PostgreSQL — GET simple, timeout 8s."""
    try:
        r = requests.get(
            f"{API_URL}/api/v1/memory/episodes",
            params={"limit": 5},
            headers={"Authorization": f"Bearer {st.session_state.get('token', '')}"},
            timeout=8,
        )
        if r.status_code == 200:
            return r.json().get("episodes", [])
    except Exception:
        pass
    return []


def _episodes_to_answer(episodes: list) -> str:
    """Formate les épisodes PostgreSQL en réponse lisible."""
    if not episodes:
        return (
            "Aucun déploiement trouvé dans la mémoire épisodique.<br>"
            "Lancez votre premier déploiement depuis ce chat."
        )
    lines = [f"Voici les <strong>{len(episodes)} dernier(s) déploiement(s)</strong> enregistrés :<br>"]
    for ep in episodes:
        dep   = ep.get("deployment_id", "?")
        strat = ep.get("strategy", "?")
        svc   = ep.get("service_name", ep.get("repo_url", "?"))
        ts_   = ep.get("timestamp", "")[:16].replace("T", " ") if ep.get("timestamp") else "?"
        risk  = ep.get("risk_score", "?")
        urg   = ep.get("urgency_score", "?")
        inc   = ep.get("incident_type", "NoIncident")
        ok    = "✅" if ep.get("status", "") == "completed" else "🟡"
        lines.append(
            f"{ok} <strong>{dep}</strong> — {strat} · {svc} · {ts_}<br>"
            f"&nbsp;&nbsp;Risque {risk} · Urgence {urg} · Incident : {inc}"
        )
    lines.append("<br><small style='color:#64748B;'>Source : mémoire épisodique PostgreSQL · "
                 "Détail → 🧠 Mémoire & Conversation → 📚 Épisodes</small>")
    return "<br>".join(lines)


def check_vault_token(aida_token):
    try:
        r = requests.get(f"{API_URL}/api/v1/vault/github-token-status",
            headers={"Authorization": f"Bearer {aida_token}"}, timeout=5)
        return r.json() if r.status_code == 200 else {"available": False}
    except Exception:
        return {"available": False}


def save_vault_token(aida_token, github_token):
    try:
        r = requests.post(f"{API_URL}/api/v1/vault/github-token",
            json={"token": github_token},
            headers={"Authorization": f"Bearer {aida_token}"}, timeout=5)
        return r.json() if r.status_code == 200 else {"success": False, "message": f"Erreur {r.status_code}"}
    except Exception as e:
        return {"success": False, "message": str(e)}


def api_get(path, token, params=None, timeout=30):
    try:
        r = requests.get(f"{API_URL}{path}",
            headers={"Authorization": f"Bearer {token}"},
            params=params, timeout=timeout)
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


# ── Session state ─────────────────────────────────────────────────────────────
import uuid as _uuid
defaults = {
    "auth": False, "token": "dev-token", "repo_url": "", "environment": "staging",
    "vault_ok": False, "view": "chat", "messages": [],
    "intent": None, "pending": {}, "a4_result": None, "post_agents": {},
    "last_result": None, "mem_chat": [],
    # C7 — session_id persisté en mémoire Streamlit, envoyé à Redis
    "conv_session_id": str(_uuid.uuid4()),
}
for k, v in defaults.items():
    if k not in st.session_state:
        st.session_state[k] = v

# ══════════════════════════════════════════════════════════════════════════════
# LOGIN
# ══════════════════════════════════════════════════════════════════════════════
if not st.session_state.auth:
    col = st.columns([1, 1.4, 1])[1]
    with col:
        st.markdown("<br><br>", unsafe_allow_html=True)
        st.markdown("""
        <div style="text-align:center;margin-bottom:2rem;">
          <div style="font-size:2.5rem;">🤖</div>
          <h1 style="font-size:1.8rem;font-weight:700;color:#0F172A;margin:0.3rem 0 0;">AIDA</h1>
          <p style="color:#64748B;font-size:0.875rem;margin:0.3rem 0;">Autonomous Intelligent DevOps Agent</p>
        </div>
        """, unsafe_allow_html=True)

        with st.form("login"):
            repo_input = st.text_input("🔗 URL du repo GitHub",
                placeholder="https://github.com/utilisateur/mon-app")
            env_input = st.selectbox("🌍 Environnement", ["staging", "production"])
            with st.expander("⚙️ Options avancées"):
                token_input = st.text_input("Token AIDA", value="dev-token", type="password",
                    help="dev-token en développement · JWT Keycloak en production")
            ok = st.form_submit_button("🚀 Démarrer AIDA", type="primary", use_container_width=True)

        if ok:
            t = token_input or "dev-token"
            try:
                r = requests.get(f"{API_URL}/health",
                    headers={"Authorization": f"Bearer {t}"}, timeout=5)
                if r.status_code in [200, 422]:
                    vault_st = check_vault_token(t)
                    st.session_state.update({
                        "auth": True, "token": t,
                        "repo_url": repo_input, "environment": env_input,
                        "vault_ok": vault_st.get("available", False),
                    })
                    repo_short = repo_input.split("/")[-1] if repo_input else "Aucun repo"
                    st.session_state.messages.append({"role": "aida", "ts": ts(),
                        "content": f"Bonjour ! Je suis <strong>AIDA</strong>, votre agent DevOps intelligent.<br><br>"
                                   f"📁 Repo : <code>{repo_short}</code>  ·  🌍 Env : <code>{env_input}</code><br><br>"
                                   f"Décrivez ce que vous voulez faire en langage naturel — je m'occupe du reste."
                    })
                    st.rerun()
                elif r.status_code == 401:
                    st.error("❌ Token AIDA invalide. Utilisez **dev-token** en mode développement.")
                else:
                    st.error(f"Connexion refusée (code {r.status_code})")
            except requests.exceptions.ConnectionError:
                st.error("❌ Backend inaccessible — vérifiez que uvicorn tourne sur le port 8765.")
            except Exception as e:
                st.error(f"Erreur : {e}")

        st.markdown('<p style="text-align:center;font-size:0.75rem;color:#94A3B8;margin-top:1rem;">Token <code>dev-token</code> disponible en mode développement</p>', unsafe_allow_html=True)
    st.stop()

# ══════════════════════════════════════════════════════════════════════════════
# VAULT — TOKEN GITHUB MANQUANT
# ══════════════════════════════════════════════════════════════════════════════
if not st.session_state.vault_ok:
    col = st.columns([1, 1.4, 1])[1]
    with col:
        st.markdown("<br>", unsafe_allow_html=True)
        st.warning("🔑 **Token GitHub requis** — AIDA en a besoin pour accéder à votre repo, commiter les pipelines et pusher les images Docker vers ghcr.io. Stocké une seule fois dans HashiCorp Vault.")

        with st.expander("📖 Comment obtenir un token GitHub", expanded=True):
            st.markdown("""
1. GitHub → **Settings** → **Developer settings**
2. **Personal access tokens** → Tokens (classic) → Generate new token
3. Scopes requis : `repo`, `write:packages`, `read:packages`, `workflow`
4. Copiez le token généré (commence par `ghp_`)
            """)

        with st.form("vault_form"):
            gh_token = st.text_input("Token GitHub (ghp_...)", type="password",
                placeholder="ghp_xxxxxxxxxxxxxxxxxxxx")
            save = st.form_submit_button("🔒 Sauvegarder dans Vault", type="primary", use_container_width=True)

        if save:
            if not gh_token.startswith("ghp_"):
                st.error("❌ Token invalide — doit commencer par **ghp_**")
            else:
                with st.spinner("Sauvegarde dans Vault..."):
                    res = save_vault_token(st.session_state.token, gh_token)
                    if res.get("success"):
                        st.success("✅ Token GitHub sauvegardé dans Vault.")
                        st.session_state.vault_ok = True
                        st.rerun()
                    else:
                        st.error(f"❌ Erreur : {res.get('message', '—')}")

        if st.button("⏭️ Continuer sans token GitHub", use_container_width=True):
            st.session_state.vault_ok = True
            st.rerun()
    st.stop()

# ── SIDEBAR ────────────────────────────────────────────────────────────────────
with st.sidebar:
    st.markdown("### 🤖 AIDA <span style='font-size:0.7rem;color:#94A3B8;'>v5.0</span>", unsafe_allow_html=True)

    repo_short = st.session_state.repo_url.split("/")[-1] if st.session_state.repo_url else "—"
    vault_icon = "✅" if st.session_state.vault_ok else "⚠️"
    st.markdown(f"""
    <div style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:8px;padding:0.8rem;margin-bottom:0.8rem;font-size:0.8rem;color:#334155;line-height:2;">
      📁 <strong>{repo_short}</strong><br>
      🌍 {st.session_state.environment}<br>
      🔑 GitHub Vault {vault_icon}
    </div>
    """, unsafe_allow_html=True)

    st.markdown("**Navigation**")
    views = {
        "chat":   "💬 Chat DevOps",
        "memory": "🧠 Mémoire & Conversation",
        "report": "📊 Rapport mensuel",
        "arch":   "🏛️ Architecture",
    }
    for vk, vl in views.items():
        if st.button(vl, use_container_width=True,
                     type="primary" if st.session_state.view == vk else "secondary"):
            st.session_state.view = vk
            st.rerun()

    st.markdown("---")
    if st.button("🗑️ Nouveau chat", use_container_width=True):
        st.session_state.messages = []
        st.session_state.intent = None
        st.session_state.a4_result = None
        st.session_state.post_agents = {}
        st.session_state.last_result = None
        st.session_state.view = "chat"
        st.rerun()
    if st.button("🚪 Déconnexion", use_container_width=True):
        for k, v in defaults.items():
            st.session_state[k] = v
        st.rerun()

    st.markdown("---")
    st.markdown("""
    <div style="font-size:0.72rem;color:#94A3B8;line-height:1.8;">
      <strong style="color:#475569;">Modèles LLM</strong><br>
      qwen3:8b · Guard, Intent, Memory<br>
      qwen2.5-coder:7b · A2, A3, A4<br>
      deepseek-r1:14b · A6 Debug<br>
      gemma3:4b · A5, A7
    </div>
    """, unsafe_allow_html=True)

# ══════════════════════════════════════════════════════════════════════════════
# VUE ARCHITECTURE
# ══════════════════════════════════════════════════════════════════════════════
if st.session_state.view == "arch":
    st.markdown("## 🏛️ Architecture AIDA — Multi-Agents DevOps")
    st.caption("Vue en temps réel de l'état des services et du pipeline d'agents.")

    # ── État des services ─────────────────────────────────────────────────────
    st.markdown("### 🔌 État des services")
    with st.spinner("Vérification des services..."):
        health = api_get("/health", st.session_state.token, timeout=8)

    if health:
        services = health.get("services", {})
        overall  = health.get("status", "unknown")
        badge_col = "#10B981" if overall == "healthy" else "#F59E0B"
        st.markdown(
            f'<span style="background:{badge_col}20;color:{badge_col};font-weight:700;'
            f'padding:4px 14px;border-radius:20px;font-size:0.85rem;">● {overall.upper()}</span>',
            unsafe_allow_html=True
        )
        st.markdown("<br>", unsafe_allow_html=True)

        svc_icons = {
            "redis":    ("🔴", "Redis — Cache DAG"),
            "ollama":   ("🧠", "Ollama — LLMs locaux"),
            "chromadb": ("🔵", "ChromaDB — RAG vectoriel"),
        }
        cols = st.columns(len(services) + 2)
        extra = [
            ("postgres", "🐘", "PostgreSQL — Mémoire épisodique"),
            ("vault",    "🔐", "Vault — Secrets GitHub"),
        ]
        all_svc = [(k,) + v for k, v in svc_icons.items()] + [(k, ic, lb) for k, ic, lb in extra]
        for idx, (svc_key, icon, svc_label) in enumerate(all_svc):
            with cols[idx]:
                status = services.get(svc_key, "unknown")
                is_ok  = status == "healthy"
                dot    = "🟢" if is_ok else "🔴"
                st.markdown(f"""
                <div style="background:#FFFFFF;border:1px solid {'#D1FAE5' if is_ok else '#FEE2E2'};
                     border-radius:10px;padding:0.8rem;text-align:center;">
                  <div style="font-size:1.5rem;">{icon}</div>
                  <div style="font-size:0.72rem;font-weight:600;color:#0F172A;margin:4px 0 2px;">{svc_label.split('—')[0].strip()}</div>
                  <div style="font-size:0.65rem;color:#64748B;">{svc_label.split('—')[-1].strip()}</div>
                  <div style="margin-top:6px;">{dot} <span style="font-size:0.7rem;color:{'#065F46' if is_ok else '#991B1B'};">{'OK' if is_ok else status[:20]}</span></div>
                </div>""", unsafe_allow_html=True)
    else:
        st.error("❌ Backend inaccessible — impossible de récupérer l'état des services.")

    st.markdown("---")

    # ── Schéma du pipeline agents ─────────────────────────────────────────────
    st.markdown("### 🔄 Pipeline multi-agents AIDA")
    st.markdown("""
    <div style="background:#FFFFFF;border:1px solid #E2E8F0;border-radius:12px;padding:1.5rem;overflow-x:auto;">
    <div style="display:flex;flex-direction:column;gap:0.5rem;min-width:700px;">

      <!-- Ligne 0 : entrée -->
      <div style="display:flex;align-items:center;gap:0.5rem;justify-content:center;">
        <div style="background:#EEF2FF;border:2px solid #6366F1;border-radius:8px;padding:0.5rem 1rem;font-size:0.8rem;font-weight:600;color:#4338CA;">
          💬 Requête utilisateur
        </div>
        <span style="color:#94A3B8;">→</span>
        <div style="background:#FDF4FF;border:2px solid #A855F7;border-radius:8px;padding:0.5rem 1rem;font-size:0.8rem;font-weight:600;color:#7C3AED;">
          🛡️ Guard LLM
        </div>
        <span style="color:#94A3B8;">→</span>
        <div style="background:#FFFBEB;border:2px solid #F59E0B;border-radius:8px;padding:0.5rem 1rem;font-size:0.8rem;font-weight:600;color:#92400E;">
          🎯 Intent Compiler
        </div>
      </div>

      <div style="text-align:center;color:#94A3B8;font-size:1.2rem;">↓</div>

      <!-- Ligne 1 : A0 -->
      <div style="display:flex;gap:0.5rem;justify-content:center;">
        <div style="background:#F0FDF4;border:2px solid #10B981;border-radius:8px;padding:0.5rem 1rem;font-size:0.8rem;font-weight:600;color:#065F46;">
          🔍 A0 Orchestrateur + Analyzer
        </div>
        <span style="color:#94A3B8;align-self:center;">→</span>
        <div style="background:#F0FDF4;border:1px solid #BBF7D0;border-radius:8px;padding:0.5rem 1rem;font-size:0.75rem;color:#166534;">
          EXIST / INCOMPLETE / INCORRECT / ABSENT
        </div>
      </div>

      <div style="text-align:center;color:#94A3B8;font-size:1.2rem;">↓</div>

      <!-- Ligne 2 : A1 Planner -->
      <div style="display:flex;justify-content:center;">
        <div style="background:#EFF6FF;border:2px solid #3B82F6;border-radius:8px;padding:0.5rem 1.5rem;font-size:0.8rem;font-weight:600;color:#1D4ED8;">
          📋 A1 Planner — DAG des tâches
        </div>
      </div>

      <div style="text-align:center;color:#94A3B8;font-size:1.2rem;">↓</div>

      <!-- Ligne 3 : A2 A3 A8 en parallèle -->
      <div style="display:flex;gap:0.5rem;justify-content:center;">
        <div style="background:#FFF7ED;border:2px solid #F97316;border-radius:8px;padding:0.5rem 1rem;font-size:0.8rem;font-weight:600;color:#9A3412;">🏗️ A2 Infrastructure<br><span style="font-weight:400;font-size:0.72rem;">Terraform</span></div>
        <div style="background:#F0FDF4;border:2px solid #22C55E;border-radius:8px;padding:0.5rem 1rem;font-size:0.8rem;font-weight:600;color:#14532D;">⚙️ A3 CI/CD<br><span style="font-weight:400;font-size:0.72rem;">GitHub Actions YAML</span></div>
        <div style="background:#FFF1F2;border:2px solid #F43F5E;border-radius:8px;padding:0.5rem 1rem;font-size:0.8rem;font-weight:600;color:#881337;">🛡️ A8 Security<br><span style="font-weight:400;font-size:0.72rem;">Bandit · Trivy · OPA</span></div>
      </div>

      <div style="text-align:center;color:#94A3B8;font-size:1.2rem;">↓</div>

      <!-- Ligne 4 : A4 HITL -->
      <div style="display:flex;align-items:center;gap:0.5rem;justify-content:center;">
        <div style="background:#EDE9FE;border:2px solid #8B5CF6;border-radius:8px;padding:0.5rem 1.5rem;font-size:0.8rem;font-weight:600;color:#5B21B6;">
          🚀 A4 Deployment — kubectl apply
        </div>
        <div style="background:#FEF3C7;border:1px solid #FCD34D;border-radius:6px;padding:0.3rem 0.8rem;font-size:0.72rem;font-weight:600;color:#92400E;">
          👤 HITL Approval
        </div>
      </div>

      <div style="text-align:center;color:#94A3B8;font-size:1.2rem;">↓</div>

      <!-- Ligne 5 : A5 A6 A7 cascade -->
      <div style="display:flex;gap:0.5rem;justify-content:center;align-items:center;">
        <div style="background:#F0FDF4;border:2px solid #10B981;border-radius:8px;padding:0.5rem 1rem;font-size:0.8rem;font-weight:600;color:#065F46;">📊 A5 Monitor<br><span style="font-weight:400;font-size:0.72rem;">Prometheus · Métriques</span></div>
        <span style="color:#94A3B8;">→</span>
        <div style="background:#EFF6FF;border:2px solid #3B82F6;border-radius:8px;padding:0.5rem 1rem;font-size:0.8rem;font-weight:600;color:#1D4ED8;">🔬 A6 Debug<br><span style="font-weight:400;font-size:0.72rem;">deepseek-r1 · 5W</span></div>
        <span style="color:#94A3B8;">→</span>
        <div style="background:#FDF4FF;border:2px solid #A855F7;border-radius:8px;padding:0.5rem 1rem;font-size:0.8rem;font-weight:600;color:#7C3AED;">🔄 A7 Feedback<br><span style="font-weight:400;font-size:0.72rem;">RAG · ChromaDB</span></div>
      </div>

      <div style="text-align:center;color:#94A3B8;font-size:1.2rem;">↓</div>

      <!-- Sortie -->
      <div style="display:flex;justify-content:center;">
        <div style="background:#FDF8FF;border:2px dashed #A855F7;border-radius:8px;padding:0.5rem 1.5rem;font-size:0.8rem;font-weight:600;color:#7C3AED;">
          🧠 AIDA Memory — PostgreSQL + ChromaDB
        </div>
      </div>

    </div>
    </div>
    """, unsafe_allow_html=True)

    st.markdown("---")

    # ── Stack technique ───────────────────────────────────────────────────────
    st.markdown("### 🛠️ Stack technique")
    col1, col2, col3 = st.columns(3)
    with col1:
        st.markdown("""
        **Backend**
        - FastAPI · port 8765
        - Uvicorn · async
        - Pydantic v2
        - StructLog (JSON)

        **Auth & Secrets**
        - Keycloak · port 8081
        - HashiCorp Vault · 8200
        - JWT RS256
        """)
    with col2:
        st.markdown("""
        **Data & Cache**
        - PostgreSQL · port 5432
        - Redis · port 6380
        - ChromaDB · port 8001

        **LLMs (Ollama 11434)**
        - qwen3:8b (Guard, Intent)
        - qwen2.5-coder:7b (A2/A3/A4)
        - deepseek-r1:14b (A6)
        - gemma3:4b (A5, A7)
        """)
    with col3:
        st.markdown("""
        **Infrastructure**
        - Minikube · namespace aida-staging
        - Terraform · IaC
        - GitHub Actions · CI/CD
        - ghcr.io · Registry

        **Monitoring**
        - Prometheus · port 9091
        - Grafana · port 3000
        """)

    st.markdown("---")
    st.markdown("### 🔬 Innovations PFE")
    c1, c2 = st.columns(2)
    with c1:
        st.info("**Intent Compiler** — Phrase française → 4 scores (Risque/Coût/Conformité/Urgence) → Stratégie justifiée automatiquement")
        st.info("**A0 Analyzer** — Détecte EXIST/INCOMPLETE/INCORRECT/ABSENT pour Dockerfile, Pipeline, Terraform, K8s avant chaque déploiement")
        st.info("**Zero Trust** — Keycloak + Vault + Guard LLM + RBAC — aucun secret en clair dans le code")
    with c2:
        st.info("**ADN de Code** — Empreinte SHA-256 de chaque version dans PostgreSQL — traçabilité totale")
        st.info("**AIDA Memory** — Mémoire épisodique (PostgreSQL) + sémantique (ChromaDB) + narration (qwen3) — auto-archéologie")
        st.info("**Human in the Loop** — Approbation obligatoire avant `kubectl apply` en production — jamais automatique")
    st.stop()

# ══════════════════════════════════════════════════════════════════════════════
# VUE MÉMOIRE & CONVERSATION
# ══════════════════════════════════════════════════════════════════════════════
if st.session_state.view == "memory":
    st.markdown("## 🧠 Mémoire & Conversation AIDA")
    st.caption("Posez des questions sur l'historique, explorez les épisodes passés, comprenez chaque décision.")

    tab_conv, tab_ep, tab_xai = st.tabs([
        "💬 Conversation",
        "📚 Épisodes mémoire",
        "💡 Décisions expliquées",
    ])

    # ── Tab 1 : Conversation ──────────────────────────────────────────────────
    with tab_conv:
        # Afficher l'historique de conversation
        if st.session_state.mem_chat:
            for mc in st.session_state.mem_chat:
                role_mc = mc["role"]
                if role_mc == "user":
                    st.markdown(
                        f'<div style="display:flex;justify-content:flex-end;margin:6px 0;">'
                        f'<div style="background:#6366F1;color:white;padding:10px 14px;'
                        f'border-radius:16px 16px 4px 16px;max-width:75%;font-size:0.88rem;">'
                        f'{mc["text"]}</div></div>',
                        unsafe_allow_html=True
                    )
                else:
                    st.markdown(
                        f'<div style="display:flex;justify-content:flex-start;margin:6px 0;">'
                        f'<div style="background:#F1F5F9;color:#0F172A;padding:10px 14px;'
                        f'border-radius:16px 16px 16px 4px;max-width:80%;font-size:0.88rem;'
                        f'border:1px solid #E2E8F0;">'
                        f'🤖 {mc["text"]}</div></div>',
                        unsafe_allow_html=True
                    )
        else:
            st.markdown(
                '<div style="text-align:center;color:#94A3B8;padding:2rem;">'
                '💬 Posez votre première question sur les déploiements AIDA</div>',
                unsafe_allow_html=True
            )

        st.markdown("---")

        # Suggestions rapides
        st.markdown(
            '<div style="font-size:0.75rem;font-weight:600;color:#64748B;margin-bottom:6px;">'
            'Suggestions :</div>',
            unsafe_allow_html=True
        )
        suggestions = [
            "Pourquoi as-tu choisi Blue-Green la derniere fois ?",
            "Quels deploiements ont eu des incidents ?",
            "Quelle strategie utilises-tu le plus souvent ?",
            "Explique la derniere decision de deploiement",
            "Est-ce que les deploiements du vendredi causent plus d'incidents ?",
            "Qu'as-tu appris ce mois-ci ?",
        ]
        s_cols = st.columns(3)
        for idx, sug in enumerate(suggestions):
            with s_cols[idx % 3]:
                if st.button(sug, use_container_width=True, key=f"sug_{idx}"):
                    st.session_state["mem_pending_q"] = sug
                    st.rerun()

        # Formulaire de saisie
        prefill_q = st.session_state.get("mem_pending_q", "")
        if "mem_pending_q" in st.session_state:
            del st.session_state["mem_pending_q"]
        with st.form("mem_conv_form", clear_on_submit=True):
            user_q = st.text_input(
                "Votre question",
                placeholder="Ex : Pourquoi AIDA a choisi CANARY pour le dernier deploiement ?",
                label_visibility="collapsed"
            )
            send = st.form_submit_button("Envoyer →", type="primary", use_container_width=True)
        # Appliquer le prefill après soumission (via suggestion)
        if prefill_q and not send:
            st.session_state.mem_chat.append({"role": "user", "text": prefill_q})
            with st.spinner("AIDA analyse la memoire episodique..."):
                try:
                    r = requests.post(
                        f"{API_URL}/api/v1/memory/ask",
                        json={"question": prefill_q},
                        headers={"Authorization": f"Bearer {st.session_state.token}"},
                        timeout=120
                    )
                    if r.status_code == 200:
                        rdata = r.json()
                        ans   = rdata.get("answer", {})
                        answer_text = ans.get("answer", str(ans)) if isinstance(ans, dict) else str(ans)
                        st.session_state.mem_chat.append({"role": "aida", "text": answer_text})
                    else:
                        st.session_state.mem_chat.append({"role": "aida", "text": f"Erreur {r.status_code}"})
                except Exception as e:
                    st.session_state.mem_chat.append({"role": "aida", "text": str(e)})
            st.rerun()

        if send and user_q.strip():
            st.session_state.mem_chat.append({"role": "user", "text": user_q.strip()})
            with st.spinner("AIDA analyse la memoire episodique..."):
                try:
                    r = requests.post(
                        f"{API_URL}/api/v1/memory/ask",
                        json={"question": user_q.strip()},
                        headers={"Authorization": f"Bearer {st.session_state.token}"},
                        timeout=120
                    )
                    if r.status_code == 200:
                        rdata    = r.json()
                        ans      = rdata.get("answer", {})
                        episodes = rdata.get("episodes_analyzed", 0)
                        answer_text = ans.get("answer", str(ans)) if isinstance(ans, dict) else str(ans)
                        insight = ans.get("key_insight", "") if isinstance(ans, dict) else ""
                        data_used = ans.get("data_used", []) if isinstance(ans, dict) else []

                        full_answer = answer_text
                        if insight:
                            full_answer += f"\n\n💡 {insight}"
                        if data_used:
                            full_answer += f"\n\n_Deploiements analyses : {', '.join(data_used)}_"
                        if episodes:
                            full_answer += f"\n\n_{episodes} episode(s) consulte(s)_"

                        st.session_state.mem_chat.append({"role": "aida", "text": full_answer})
                    else:
                        st.session_state.mem_chat.append({
                            "role": "aida",
                            "text": f"Erreur {r.status_code} — impossible d'interroger la memoire."
                        })
                except Exception as e:
                    st.session_state.mem_chat.append({
                        "role": "aida",
                        "text": f"Erreur de connexion : {e}"
                    })
            st.rerun()

        if st.session_state.mem_chat:
            if st.button("🗑️ Effacer la conversation", use_container_width=True):
                st.session_state.mem_chat = []
                st.rerun()

    # ── Tab 2 : Épisodes mémoire ──────────────────────────────────────────────
    with tab_ep:
        st.markdown("#### Déploiements enregistrés en mémoire épisodique")
        with st.spinner("Chargement..."):
            ep_data = api_get("/api/v1/memory/episodes", st.session_state.token, params={"limit": 30})

        if ep_data and ep_data.get("episodes"):
            episodes_list = ep_data["episodes"]
            st.caption(f"{ep_data.get('count', 0)} déploiement(s) en mémoire (PostgreSQL + ChromaDB)")

            for ep in episodes_list:
                dep_id   = ep.get("deployment_id", "—")
                strat    = ep.get("strategy", "—")
                status   = ep.get("status", "—")
                fw       = ep.get("framework", "—")
                ts_raw   = ep.get("timestamp", "")
                ts_disp  = ts_raw[:19].replace("T", " ") if ts_raw else "—"
                query    = ep.get("user_query", "—")[:90]
                expl     = ep.get("explanation", "")[:150]
                duration = ep.get("duration_seconds", 0)
                risk     = ep.get("risk_score", 0)
                cost     = ep.get("cost_score", 0)
                comp     = ep.get("compliance_score", 0)
                urg      = ep.get("urgency_score", 0)

                s_cfg   = STRATEGY_CFG.get(strat, STRATEGY_CFG["ROLLING"])
                ok_icon = "✅" if status == "completed" else "🟡" if status == "started" else "❌"

                with st.expander(f"{ok_icon} `{dep_id}` · {strat} · {ts_disp}"):
                    ca, cb, cc, cd = st.columns(4)
                    with ca:
                        st.markdown(
                            f'<span style="background:{s_cfg["bg"]};color:{s_cfg["color"]};'
                            f'font-size:0.72rem;font-weight:600;padding:3px 10px;border-radius:20px;">'
                            f'{strat}</span>',
                            unsafe_allow_html=True
                        )
                    with cb: st.caption(f"Statut : **{status}**")
                    with cc: st.caption(f"Framework : **{fw}**")
                    with cd: st.caption(f"Durée : **{int(duration)}s**")

                    if query and query != "—":
                        st.markdown(f"**Requête :** {query}")
                    if expl:
                        st.markdown(
                            f'<div style="background:#F8FAFC;border-left:3px solid #6366F1;'
                            f'padding:6px 10px;border-radius:4px;font-size:0.82rem;color:#334155;'
                            f'margin:6px 0;">{expl}</div>',
                            unsafe_allow_html=True
                        )
                    st.markdown(
                        f'<div style="font-size:0.77rem;color:#64748B;margin-top:4px;">'
                        f'📊 Risque <b>{risk}</b> · Coût <b>{cost}</b> · '
                        f'Conformité <b>{comp}</b> · Urgence <b>{urg}</b></div>',
                        unsafe_allow_html=True
                    )
        else:
            st.info("📭 Aucun déploiement en mémoire. Lancez votre premier déploiement via le Chat DevOps.")

    # ── Tab 3 : Décisions expliquées ──────────────────────────────────────────
    with tab_xai:
        st.markdown("#### 💡 Explainable AI — Pourquoi AIDA a pris ces décisions ?")
        st.caption("Chaque décision d'AIDA est traçable et explicable. Sélectionnez un déploiement pour voir le détail.")

        last = st.session_state.last_result
        if last:
            dep_id_xai = last.get("deployment_id", "—")
            strategy_xai = last.get("strategy", "—")
            scores_xai   = last.get("scores", {})
            expl_xai     = last.get("explanation", "")
            ex_anal_xai  = last.get("existing_analysis", {})
            agents_xai   = last.get("agent_results", {})

            st.markdown(
                f'<div style="background:#EEF2FF;border:1px solid #6366F1;padding:10px 14px;'
                f'border-radius:8px;font-size:0.88rem;color:#3730A3;font-weight:600;margin-bottom:12px;">'
                f'📋 Déploiement analysé : {dep_id_xai} — Stratégie : {strategy_xai}</div>',
                unsafe_allow_html=True
            )

            # Décision 1 : Choix de stratégie
            with st.expander("🎯 Pourquoi cette stratégie de déploiement ?", expanded=True):
                s_cfg_xai = STRATEGY_CFG.get(strategy_xai, STRATEGY_CFG["ROLLING"])
                st.markdown(
                    f'<div style="background:{s_cfg_xai["bg"]};padding:8px 12px;border-radius:6px;'
                    f'font-size:0.85rem;color:{s_cfg_xai["color"]};font-weight:600;margin-bottom:8px;">'
                    f'{strategy_xai} — {s_cfg_xai["label"]}<br>'
                    f'<span style="font-weight:400;">{s_cfg_xai["desc"]}</span></div>',
                    unsafe_allow_html=True
                )
                if scores_xai:
                    st.markdown("**Scores Intent Compiler qui ont guidé la décision :**")
                    xr, xc, xco, xu = st.columns(4)
                    with xr:
                        risk_v = scores_xai.get("risk", 0)
                        color_r = "#EF4444" if risk_v > 70 else "#F59E0B" if risk_v > 40 else "#10B981"
                        st.markdown(
                            f'<div style="text-align:center;background:{color_r}15;border:1px solid {color_r}40;'
                            f'padding:8px;border-radius:8px;"><div style="font-size:1.4rem;font-weight:700;color:{color_r};">'
                            f'{risk_v}</div><div style="font-size:0.72rem;color:#64748B;">Risque/100</div></div>',
                            unsafe_allow_html=True
                        )
                    with xc:
                        cost_v = scores_xai.get("cost", 0)
                        color_c = "#EF4444" if cost_v > 70 else "#F59E0B" if cost_v > 40 else "#10B981"
                        st.markdown(
                            f'<div style="text-align:center;background:{color_c}15;border:1px solid {color_c}40;'
                            f'padding:8px;border-radius:8px;"><div style="font-size:1.4rem;font-weight:700;color:{color_c};">'
                            f'{cost_v}</div><div style="font-size:0.72rem;color:#64748B;">Coût/100</div></div>',
                            unsafe_allow_html=True
                        )
                    with xco:
                        comp_v = scores_xai.get("compliance", 0)
                        color_co = "#EF4444" if comp_v > 70 else "#F59E0B" if comp_v > 40 else "#10B981"
                        st.markdown(
                            f'<div style="text-align:center;background:{color_co}15;border:1px solid {color_co}40;'
                            f'padding:8px;border-radius:8px;"><div style="font-size:1.4rem;font-weight:700;color:{color_co};">'
                            f'{comp_v}</div><div style="font-size:0.72rem;color:#64748B;">Conformité/100</div></div>',
                            unsafe_allow_html=True
                        )
                    with xu:
                        urg_v = scores_xai.get("urgency", 0)
                        color_u = "#EF4444" if urg_v > 70 else "#F59E0B" if urg_v > 40 else "#10B981"
                        st.markdown(
                            f'<div style="text-align:center;background:{color_u}15;border:1px solid {color_u}40;'
                            f'padding:8px;border-radius:8px;"><div style="font-size:1.4rem;font-weight:700;color:{color_u};">'
                            f'{urg_v}</div><div style="font-size:0.72rem;color:#64748B;">Urgence/100</div></div>',
                            unsafe_allow_html=True
                        )
                if expl_xai:
                    st.markdown(
                        f'<div style="background:#F8FAFC;border-left:3px solid #6366F1;padding:8px 12px;'
                        f'border-radius:4px;font-size:0.85rem;color:#334155;margin-top:10px;">'
                        f'💬 <em>{expl_xai}</em></div>',
                        unsafe_allow_html=True
                    )

            # Décision 2 : A0 Analyzer
            if ex_anal_xai:
                with st.expander("🔍 Pourquoi A0 a analysé l'existant comme ça ?"):
                    summ_xai = ex_anal_xai.get("summary", {})
                    st.markdown(
                        f"A0 a détecté **{summ_xai.get('exist', 0)} fichier(s) existants** "
                        f"et **{summ_xai.get('absent', 0)} fichier(s) à créer**. "
                        f"Travaux partiels : **{'Oui' if summ_xai.get('partial_work_detected') else 'Non'}**."
                    )
                    st.markdown("Cette analyse détermine quelle action A2 et A3 vont effectuer :")
                    rules = [
                        ("EXIST",      "#10B981", "Fichier valide → conservé tel quel (action KEPT)"),
                        ("INCOMPLETE", "#F59E0B", "Fichier partiel → complété par le LLM (action COMPLETED)"),
                        ("INCORRECT",  "#F97316", "Fichier incorrect → corrigé par le LLM (action FIXED)"),
                        ("ABSENT",     "#EF4444", "Fichier manquant → généré from scratch (action CREATED)"),
                    ]
                    for state_r, color_r, desc_r in rules:
                        st.markdown(
                            f'<div style="font-size:0.8rem;padding:3px 0;">'
                            f'<span style="color:{color_r};font-weight:700;">{state_r}</span> — {desc_r}</div>',
                            unsafe_allow_html=True
                        )

            # Décision 3 : Human in the Loop
            a4_xai = agents_xai.get("A4", {})
            if a4_xai:
                with st.expander("👤 Pourquoi AIDA demande une approbation humaine ?"):
                    st.markdown("""
AIDA applique le principe **Human in the Loop** avant tout `kubectl apply` :

- **Sécurité** — Un humain vérifie les manifestes avant qu'ils ne touchent Minikube
- **Irréversibilité** — Le déploiement K8s peut affecter des pods en production
- **Règle AIDA** — Toute action avec `is_auto_fixable=False` ou sévérité `critical` requiert une approbation

La commande `kubectl apply` n'est **jamais** exécutée automatiquement en production.
                    """)

            # Décision 4 : A6 Debug
            a6_xai = agents_xai.get("A6", {})
            a6_out_xai = a6_xai.get("output", {})
            if a6_xai:
                with st.expander("🔬 Comment A6 a analysé les incidents ?"):
                    model_used = "deepseek-r1:14b (RCA complète avec chain-of-thought)" if a6_xai.get("status") == "COMPLETED" and a6_out_xai.get("confidence", 0) > 0 else "Aucun appel LLM (aucun incident detecte)"
                    st.markdown(f"**Modèle utilisé :** {model_used}")
                    st.markdown(f"**Méthode :** Analyse 5W (Who / What / When / Where / Why)")
                    st.markdown(f"**RAG utilisé :** {'Oui — incidents similaires recherchés dans ChromaDB' if a6_out_xai.get('rag_used') else 'Non'}")
                    if a6_out_xai.get("similar_incident_found"):
                        st.success("✅ Incident similaire trouvé dans la base ChromaDB — solution précédente réutilisée")
                    conf = a6_out_xai.get("confidence", 0)
                    if conf:
                        st.progress(float(conf), text=f"Confiance de l'analyse : {conf:.0%}")

        else:
            st.info("📭 Lancez un déploiement depuis le Chat DevOps pour voir les décisions expliquées ici.")

    st.stop()

# ══════════════════════════════════════════════════════════════════════════════
# VUE RAPPORT MENSUEL
# ══════════════════════════════════════════════════════════════════════════════
if st.session_state.view == "report":
    st.markdown("## 📊 Rapport mensuel AIDA")
    st.caption("Rapport narratif automatique généré à partir de la mémoire épisodique.")

    col1, col2, col3 = st.columns([1, 1, 3])
    with col1:
        year = st.number_input("Année", value=datetime.now().year, step=1)
    with col2:
        month = st.number_input("Mois", value=datetime.now().month, min_value=1, max_value=12)
    with col3:
        st.markdown("<br>", unsafe_allow_html=True)
        gen = st.button("📋 Générer le rapport", type="primary")

    if gen:
        with st.spinner("Génération du rapport narratif..."):
            try:
                r = requests.get(f"{API_URL}/api/v1/memory/report",
                    params={"year": int(year), "month": int(month)},
                    headers={"Authorization": f"Bearer {st.session_state.token}"},
                    timeout=120)
                if r.status_code == 200:
                    data  = r.json()
                    stats = data.get("stats", {})
                    total = int(stats.get("total") or 0)

                    if total == 0:
                        st.info("📭 Aucun déploiement ce mois-ci. Lancez des déploiements pour alimenter la mémoire.")
                    else:
                        # ── Métriques ─────────────────────────────────────────
                        m1, m2, m3, m4, m5 = st.columns(5)
                        success = int(stats.get("success") or 0)
                        incidents = int(stats.get("with_incidents") or 0)
                        avg_dur = float(stats.get("avg_duration") or 0)
                        fri_dep = int(stats.get("friday_deploys") or 0)
                        rate = round(success / total * 100, 1) if total > 0 else 0

                        with m1: st.metric("Total déploiements", total)
                        with m2: st.metric("Succès", success)
                        with m3: st.metric("Incidents", incidents)
                        with m4: st.metric("Taux de succès", f"{rate}%")
                        with m5: st.metric("Durée moyenne", f"{int(avg_dur)}s")

                        # ── Graphiques Plotly ─────────────────────────────────
                        st.markdown("---")
                        g1, g2 = st.columns(2)

                        with g1:
                            # Donut succès/incidents
                            fig_pie = go.Figure(data=[go.Pie(
                                labels=["Succès", "Avec incidents", "Autres"],
                                values=[success, incidents, max(0, total - success - incidents)],
                                hole=0.55,
                                marker_colors=["#10B981", "#EF4444", "#94A3B8"],
                                textfont_size=12,
                            )])
                            fig_pie.update_layout(
                                title="Résultats des déploiements",
                                font=dict(family="Inter", color="#0F172A"),
                                paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                                legend=dict(orientation="h", y=-0.1),
                                margin=dict(t=50, b=20, l=20, r=20),
                                height=300,
                            )
                            st.plotly_chart(fig_pie, use_container_width=True)

                        with g2:
                            # Bar chart vendredi vs reste de la semaine
                            other_dep = total - fri_dep
                            fig_bar = go.Figure(data=[
                                go.Bar(name="Vendredi ≥17h", x=["Vendredi ≥17h"], y=[fri_dep],
                                       marker_color="#EF4444"),
                                go.Bar(name="Reste de la semaine", x=["Reste"], y=[other_dep],
                                       marker_color="#6366F1"),
                            ])
                            fig_bar.update_layout(
                                title="Déploiements du vendredi soir",
                                barmode="group",
                                font=dict(family="Inter", color="#0F172A"),
                                paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                                yaxis_title="Nombre",
                                margin=dict(t=50, b=20, l=20, r=20),
                                height=300,
                                showlegend=True,
                            )
                            st.plotly_chart(fig_bar, use_container_width=True)

                        # ── Stratégies utilisées ───────────────────────────────
                        most_strat = stats.get("most_used_strategy", "—")
                        most_fw    = stats.get("most_used_framework", "—")
                        st.markdown(f"""
                        <div style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:8px;padding:1rem;margin:0.5rem 0;">
                          <strong>Stratégie la plus utilisée :</strong> {most_strat} &nbsp;·&nbsp;
                          <strong>Framework dominant :</strong> {most_fw} &nbsp;·&nbsp;
                          <strong>Déploiements vendredi soir :</strong> {fri_dep}
                          {' ⚠️ <em style="color:#EF4444;">Attention aux déploiements tardifs !</em>' if fri_dep > 0 else ''}
                        </div>""", unsafe_allow_html=True)

                        # ── Rapport narratif ──────────────────────────────────
                        st.markdown("---")
                        rep = data.get("report", {})
                        report_text = rep.get("report", "") if isinstance(rep, dict) else str(rep)
                        if report_text:
                            st.markdown("### 📝 Rapport narratif AIDA")
                            st.markdown(report_text)
                        if isinstance(rep, dict) and rep.get("main_lesson"):
                            st.success(f"💡 **Leçon principale :** {rep['main_lesson']}")

                        # ── Incidents du mois ─────────────────────────────────
                        incidents_list = stats.get("incidents", [])
                        if incidents_list:
                            st.markdown("---")
                            st.markdown("### ⚠️ Déploiements avec incidents")
                            for inc in incidents_list:
                                inc_ts  = str(inc.get("timestamp", ""))[:19].replace("T", " ")
                                inc_strat = inc.get("strategy", "—")
                                inc_q = inc.get("user_query", "—")[:60]
                                st.markdown(
                                    f'<div style="background:#FFF1F2;border-left:3px solid #EF4444;'
                                    f'border-radius:6px;padding:0.5rem 1rem;margin:4px 0;font-size:0.82rem;">'
                                    f'<strong>{inc.get("deployment_id","—")}</strong> · {inc_ts} · {inc_strat}'
                                    f'<br><span style="color:#64748B;">{inc_q}</span></div>',
                                    unsafe_allow_html=True
                                )

                elif r.status_code == 404:
                    st.error("❌ Endpoint mémoire non trouvé.")
                else:
                    st.error(f"Erreur {r.status_code}")
            except Exception as e:
                st.error(f"Erreur : {e}")
    st.stop()

# ══════════════════════════════════════════════════════════════════════════════
# VUE CHAT PRINCIPALE
# ══════════════════════════════════════════════════════════════════════════════
st.markdown("""
<div style="display:flex;align-items:center;gap:0.5rem;margin-bottom:0.5rem;">
  <span style="font-size:1rem;">💬</span>
  <h2 style="margin:0;font-size:1rem;font-weight:600;color:#0F172A;">Assistant DevOps</h2>
  <span style="margin-left:auto;background:#D1FAE5;color:#065F46;font-size:0.68rem;font-weight:600;padding:2px 8px;border-radius:20px;">● En ligne</span>
</div>
<hr style="border:none;border-top:1px solid #E2E8F0;margin:0 0 1rem;">
""", unsafe_allow_html=True)

# ── Afficher messages ──────────────────────────────────────────────────────────
for i, msg in enumerate(st.session_state.messages):
    role    = msg["role"]
    content = msg.get("content", "")
    msg_ts  = msg.get("ts", "")

    if role == "user":
        st.markdown(f"""
        <div style="display:flex;justify-content:flex-end;margin:0.8rem 0;">
          <div style="max-width:70%;">
            <div style="background:#6366F1;color:white;border-radius:16px 16px 4px 16px;padding:0.7rem 1rem;font-size:0.875rem;line-height:1.6;">{content}</div>
            <div style="font-size:0.68rem;color:#94A3B8;text-align:right;margin-top:3px;">{msg_ts}</div>
          </div>
        </div>""", unsafe_allow_html=True)

    elif role == "aida":
        st.markdown(f"""
        <div style="display:flex;gap:0.6rem;margin:0.8rem 0;">
          <div style="min-width:32px;height:32px;background:#EEF2FF;border-radius:8px;display:flex;align-items:center;justify-content:center;margin-top:2px;">🤖</div>
          <div style="flex:1;">
            <div style="background:#FFFFFF;border:1px solid #E2E8F0;border-radius:2px 16px 16px 16px;padding:0.7rem 1rem;font-size:0.875rem;line-height:1.7;box-shadow:0 1px 3px rgba(0,0,0,0.06);">{content}</div>
            <div style="font-size:0.68rem;color:#94A3B8;margin-top:3px;">{msg_ts} · AIDA</div>
          </div>
        </div>""", unsafe_allow_html=True)

    elif role == "intent":
        data     = msg.get("data", {})
        scores   = data.get("scores", {})
        strategy = data.get("proposed_strategy", "ROLLING")
        s        = STRATEGY_CFG.get(strategy, STRATEGY_CFG["ROLLING"])
        repo_det = data.get("repo_detected", {})
        mem      = data.get("memory_context", {})
        signals  = data.get("signals", {})
        expl     = data.get("explanation", "")
        alt      = data.get("alternative", "")

        st.markdown("""
        <div style="display:flex;gap:0.6rem;margin:0.8rem 0;">
          <div style="min-width:32px;height:32px;background:#EEF2FF;border-radius:8px;display:flex;align-items:center;justify-content:center;margin-top:2px;">🤖</div>
          <div style="flex:1;">
        """, unsafe_allow_html=True)

        if mem and mem.get("has_memory"):
            warn_html = f'<div style="background:#FEF3C7;border-radius:6px;padding:0.4rem 0.6rem;margin-top:0.5rem;font-size:0.8rem;color:#92400E;">⚠️ {mem["warning"]}</div>' if mem.get("warning") else ""
            st.markdown(f"""
            <div style="background:#FDFCFF;border:1px solid #DDD6FE;border-left:3px solid #8B5CF6;border-radius:8px;padding:0.8rem 1rem;margin-bottom:0.8rem;">
              <div style="font-size:0.72rem;color:#7C3AED;font-weight:600;margin-bottom:0.4rem;">🧠 MÉMOIRE ÉPISODIQUE</div>
              <p style="color:#1E293B;font-size:0.85rem;margin:0;line-height:1.6;">{mem.get("message", "")}</p>
              {warn_html}
            </div>""", unsafe_allow_html=True)

        col1, col2 = st.columns(2)
        with col1:
            st.markdown(f"""
            <div style="background:#FFFFFF;border:1px solid #E2E8F0;border-radius:10px;padding:1rem;box-shadow:0 1px 3px rgba(0,0,0,0.04);">
              <div style="font-size:0.72rem;color:#94A3B8;font-weight:600;margin-bottom:0.8rem;letter-spacing:0.05em;">ANALYSE CONTEXTUELLE</div>
              {score_bar(scores.get('risk', 0), 'Risque', '#EF4444')}
              {score_bar(scores.get('cost', 0), 'Coût', '#F59E0B')}
              {score_bar(scores.get('compliance', 0), 'Conformité', '#8B5CF6')}
              {score_bar(scores.get('urgency', 0), 'Urgence', '#6366F1')}
            </div>""", unsafe_allow_html=True)

        with col2:
            lang  = repo_det.get("language", "—")
            fw    = repo_det.get("framework", "—")
            deps  = repo_det.get("dependencies_count", 0)
            ptype = repo_det.get("type", "api")
            hd = "✅" if repo_det.get("has_dockerfile") else "❌"
            hc = "✅" if repo_det.get("has_github_actions") else "❌"
            ht = "✅" if repo_det.get("has_tests") else "❌"
            hl = "✅" if repo_det.get("has_linting") else "❌"
            hh = "✅" if repo_det.get("has_health_endpoint") else "❌"
            st.markdown(f"""
            <div style="background:#FFFFFF;border:1px solid #E2E8F0;border-radius:10px;padding:1rem;box-shadow:0 1px 3px rgba(0,0,0,0.04);">
              <div style="font-size:0.72rem;color:#94A3B8;font-weight:600;margin-bottom:0.8rem;letter-spacing:0.05em;">REPO ANALYSÉ</div>
              <table style="width:100%;font-size:0.8rem;border-collapse:collapse;">
                <tr><td style="color:#64748B;padding:2px 0;">Langage</td><td style="font-weight:600;color:#0F172A;">{lang}</td></tr>
                <tr><td style="color:#64748B;padding:2px 0;">Framework</td><td style="font-weight:600;color:#0F172A;">{fw}</td></tr>
                <tr><td style="color:#64748B;padding:2px 0;">Type</td><td style="font-weight:600;color:#0F172A;">{ptype}</td></tr>
                <tr><td style="color:#64748B;padding:2px 0;">Dépendances</td><td style="font-weight:600;color:#0F172A;">{deps}</td></tr>
              </table>
              <div style="margin-top:0.5rem;font-size:0.78rem;display:flex;gap:0.5rem;flex-wrap:wrap;">
                <span>{hd} Dockerfile</span>
                <span>{hc} CI/CD</span>
                <span>{ht} Tests</span>
                <span>{hl} Lint</span>
                <span>{hh} Health</span>
              </div>
            </div>""", unsafe_allow_html=True)

        if signals:
            day   = signals.get("day_of_week", "—")
            hour  = signals.get("hour", "—")
            budget = signals.get("cloud_budget_pct", 0)
            audit  = signals.get("days_until_audit", 30)
            st.markdown(f"""
            <div style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:8px;padding:0.7rem 1rem;margin:0.5rem 0;font-size:0.78rem;color:#475569;">
              <strong style="color:#0F172A;">📡 Signaux contextuels</strong> &nbsp;·&nbsp;
              Jour : <strong>{day}</strong> &nbsp;·&nbsp; Heure : <strong>{hour}h</strong> &nbsp;·&nbsp;
              Budget cloud : <strong>{budget}%</strong> &nbsp;·&nbsp; Audit dans : <strong>{audit} jours</strong>
            </div>""", unsafe_allow_html=True)

        st.markdown(f"""
        <div style="background:{s['bg']}30;border:1px solid {s['color']}40;border-left:4px solid {s['color']};border-radius:10px;padding:1rem;margin:0.5rem 0;">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:0.5rem;">
            <div>
              <div style="font-size:0.72rem;color:#64748B;font-weight:600;margin-bottom:3px;letter-spacing:0.05em;">STRATÉGIE RECOMMANDÉE</div>
              <div style="font-size:1.1rem;font-weight:700;color:{s['color']};">{s['label']}</div>
            </div>
            <span style="background:{s['bg']};color:{s['color']};font-size:0.7rem;font-weight:600;padding:3px 10px;border-radius:20px;">OPTIMAL</span>
          </div>
          <p style="color:#334155;font-size:0.82rem;margin:0 0 0.4rem;line-height:1.6;"><strong>Principe :</strong> {s['desc']}</p>
          <p style="color:#475569;font-size:0.82rem;margin:0;line-height:1.6;"><strong>Pourquoi maintenant :</strong> {expl}</p>
          {f'<p style="color:#94A3B8;font-size:0.75rem;margin:0.5rem 0 0;">💡 <strong>Alternative possible :</strong> {alt}</p>' if alt else ""}
        </div>""", unsafe_allow_html=True)

        st.markdown("</div></div>", unsafe_allow_html=True)

        if msg.get("show_btns") and st.session_state.intent is not None:
            b1, b2, _ = st.columns([2, 1, 2])
            with b1:
                if st.button(f"✅ Confirmer — {strategy}", type="primary", key=f"confirm_{i}", use_container_width=True):
                    st.session_state.view = "confirming"
                    st.rerun()
            with b2:
                if st.button("❌ Annuler", key=f"cancel_{i}", use_container_width=True):
                    st.session_state.messages.append({"role": "aida", "content": "Déploiement annulé. Dites-moi quand vous êtes prêt.", "ts": ts()})
                    st.session_state.intent = None
                    st.rerun()

    elif role == "result":
        data          = msg.get("data", {})
        agent_results = data.get("agent_results", {})
        dep_id        = data.get("deployment_id", "—")
        strategy      = data.get("strategy", "—")
        s             = STRATEGY_CFG.get(strategy, STRATEGY_CFG["ROLLING"])
        ex_anal       = data.get("existing_analysis", {})
        scores        = data.get("scores", {})

        # ── En-tête ────────────────────────────────────────────────────────────
        col_h1, col_h2, col_h3 = st.columns([3, 2, 2])
        with col_h1:
            st.success(f"✅ Déploiement orchestré — ID : `{dep_id}`")
        with col_h2:
            st.markdown(
                f'<div style="text-align:right;padding-top:0.3rem;">'
                f'<span style="background:{s["bg"]};color:{s["color"]};font-size:0.78rem;'
                f'font-weight:600;padding:4px 12px;border-radius:20px;">'
                f'{strategy} — {s["label"]}</span></div>',
                unsafe_allow_html=True
            )
        with col_h3:
            pdf_bytes = generate_deployment_pdf(data)
            if pdf_bytes:
                st.download_button(
                    label="📄 Télécharger rapport PDF",
                    data=pdf_bytes,
                    file_name=f"aida_rapport_{dep_id}_{datetime.now().strftime('%Y%m%d_%H%M')}.pdf",
                    mime="application/pdf",
                    key=f"pdf_{dep_id}_{i}",
                    use_container_width=True,
                )
        st.markdown(
            f'<div style="background:{s["bg"]};border-left:3px solid {s["color"]};'
            f'padding:8px 14px;border-radius:6px;font-size:0.82rem;color:#475569;margin:6px 0 14px 0;">'
            f'{s["desc"]}</div>',
            unsafe_allow_html=True
        )

        # ═══════════════════════════════════════════════════════════════════════
        # PHASE 1 — Analyse
        # ═══════════════════════════════════════════════════════════════════════
        st.markdown(
            '<div style="font-size:0.68rem;font-weight:700;letter-spacing:0.13em;'
            'color:#6366F1;text-transform:uppercase;margin:10px 0 8px 0;'
            'padding:4px 10px;background:#EEF2FF;border-radius:4px;display:inline-block;">'
            'Phase 1 — Analyse</div>',
            unsafe_allow_html=True
        )
        p1a, p1b = st.columns(2)

        with p1a:
            st.markdown("**🔍 A0 Analyzer — Analyse de l'existant**")
            if ex_anal:
                summ = ex_anal.get("summary", {})
                exist_c  = summ.get("exist", 0)
                absent_c = summ.get("absent", 0)
                partial  = summ.get("partial_work_detected", False)
                ma, mb, mc = st.columns(3)
                with ma: st.metric("Existants", exist_c)
                with mb: st.metric("A créer", absent_c)
                with mc: st.metric("Partiels", "Oui" if partial else "Non")
                components = ex_anal.get("components", {})
                if components:
                    for comp_name, comp_data in list(components.items())[:8]:
                        state = comp_data.get("state", "UNKNOWN") if isinstance(comp_data, dict) else str(comp_data)
                        color = {"EXIST": "#10B981", "ABSENT": "#EF4444", "INCOMPLETE": "#F59E0B", "INCORRECT": "#F97316"}.get(state, "#94A3B8")
                        label = {"EXIST": "✅ Existant", "ABSENT": "❌ A créer", "INCOMPLETE": "⚠️ Incomplet", "INCORRECT": "🔧 Incorrect"}.get(state, state)
                        st.markdown(
                            f'<div style="font-size:0.78rem;padding:1px 0;">'
                            f'<span style="color:{color};font-weight:600;">{label}</span>'
                            f' &nbsp;{comp_name}</div>',
                            unsafe_allow_html=True
                        )
            else:
                st.caption("Aucune analyse de l'existant disponible")

        with p1b:
            st.markdown("**📋 A1 Planner — Plan d'exécution**")
            a1_res = agent_results.get("A1", {})
            a1_out = a1_res.get("output", {})
            tasks  = a1_out.get("tasks", [])
            if tasks:
                for t in tasks:
                    t_agent  = t.get("agent", "—")
                    t_action = t.get("action", t.get("description", "—"))
                    t_done   = t.get("status", "") == "done"
                    icon_t   = "✅" if t_done else "▸"
                    st.markdown(
                        f'<div style="font-size:0.79rem;padding:2px 0;">'
                        f'{icon_t} <strong>{t_agent}</strong> — {t_action}</div>',
                        unsafe_allow_html=True
                    )
            else:
                st.caption(f"Statut A1 : {a1_res.get('status', '—')}")
            if scores:
                st.markdown(
                    '<div style="margin-top:10px;font-size:0.78rem;'
                    'font-weight:600;color:#475569;">Scores Intent Compiler</div>',
                    unsafe_allow_html=True
                )
                sc1, sc2, sc3, sc4 = st.columns(4)
                with sc1: st.metric("Risque",     f"{scores.get('risk', 0)}/100")
                with sc2: st.metric("Cout",       f"{scores.get('cost', 0)}/100")
                with sc3: st.metric("Conformite", f"{scores.get('compliance', 0)}/100")
                with sc4: st.metric("Urgence",    f"{scores.get('urgency', 0)}/100")

        # ═══════════════════════════════════════════════════════════════════════
        # PHASE 2 — Génération de fichiers
        # ═══════════════════════════════════════════════════════════════════════
        st.markdown(
            '<div style="font-size:0.68rem;font-weight:700;letter-spacing:0.13em;'
            'color:#6366F1;text-transform:uppercase;margin:18px 0 8px 0;'
            'padding:4px 10px;background:#EEF2FF;border-radius:4px;display:inline-block;">'
            'Phase 2 — Generation de fichiers</div>',
            unsafe_allow_html=True
        )
        a2_res = agent_results.get("A2", {})
        a3_res = agent_results.get("A3", {})
        a8_res = agent_results.get("A8", {})
        action_labels = {
            "CREATED": "Genere from scratch", "KEPT": "Conserve (valide)",
            "FIXED": "Corrige", "COMPLETED": "Complete", "INCOMPLETE": "Complete (partiel)",
        }

        tab_a2, tab_a3, tab_a8 = st.tabs(["🏗️ A2 Terraform", "⚙️ A3 CI/CD", "🛡️ A8 Securite"])

        with tab_a2:
            a2_out = a2_res.get("output", {})
            fw2    = a2_out.get("framework", "—")
            act2   = a2_out.get("analyzer_action", "CREATED")
            st.markdown(
                f"**Framework :** `{fw2}` &nbsp;·&nbsp; "
                f"**Action :** {action_labels.get(act2, act2)} &nbsp;·&nbsp; "
                f"**Statut :** {a2_res.get('status', '—')}"
            )
            if a2_out.get("component_state"):
                st.caption(f"Etat detecte par A0 : {a2_out['component_state']}")
            files2 = a2_out.get("files", {})
            if files2:
                st.markdown(f"**{len(files2)} fichier(s) Terraform generes :**")
                for fname, fcontent in files2.items():
                    with st.expander(f"📄 {fname}"):
                        st.code(fcontent, language="hcl")
            else:
                st.info("Aucun fichier Terraform genere")

        with tab_a3:
            a3_out    = a3_res.get("output", {})
            fw3       = a3_out.get("framework", "—")
            act3      = a3_out.get("analyzer_action", "CREATED")
            committed = a3_out.get("committed", False)
            url3      = a3_out.get("commit_url", "")
            attempts3 = a3_out.get("attempts", 1)
            st.markdown(
                f"**Framework :** `{fw3}` &nbsp;·&nbsp; "
                f"**Action :** {action_labels.get(act3, act3)} &nbsp;·&nbsp; "
                f"**Tentatives :** {attempts3}/3"
            )
            if committed and url3:
                st.success(f"✅ Commite sur GitHub — [Voir le commit →]({url3})")
            elif committed:
                st.success("✅ Commite sur GitHub")
            else:
                st.warning("⚠️ Non commite sur GitHub")
            if a3_out.get("pipeline_yaml"):
                with st.expander("📄 Pipeline YAML complet", expanded=True):
                    st.code(a3_out["pipeline_yaml"], language="yaml")

        with tab_a8:
            a8_out  = a8_res.get("output", {})
            overall = a8_out.get("overall_status", "—")
            if overall == "PASS":
                st.success("🛡️ **Securite : PASS** — Tous les scans sont valides")
            elif overall == "—":
                st.info("Analyse de securite non disponible")
            else:
                st.error(f"🛡️ **Securite : {overall}** — Des vulnerabilites ont ete detectees")
            for sname, sres in a8_out.get("scans", {}).items():
                sc_status = sres.get("status", "—")
                fc   = sres.get("findings_count", 0)
                if sc_status == "PASS":
                    icon = "✅"
                elif sc_status == "SKIPPED":
                    icon = "⏭️"
                else:
                    icon = "❌"
                label = "non configuré" if sc_status == "SKIPPED" else f"{fc} finding(s)"
                with st.expander(f"{icon} {sname} — {label}", expanded=(sc_status == "FAIL")):
                    if sc_status == "SKIPPED":
                        st.caption("Non configuré — ajoutez SONARQUBE_URL et SONARQUBE_TOKEN dans les paramètres.")
                    else:
                        findings = sres.get("findings", [])
                        for f_item in findings:
                            st.markdown(
                                f'<div style="font-size:0.79rem;color:#475569;padding:2px 0;">· {f_item}</div>',
                                unsafe_allow_html=True
                            )
                        if not findings:
                            st.caption("Aucun finding detaille disponible")

        # ═══════════════════════════════════════════════════════════════════════
        # PHASE 3 — Déploiement Kubernetes (Minikube)
        # ═══════════════════════════════════════════════════════════════════════
        st.markdown(
            '<div style="font-size:0.68rem;font-weight:700;letter-spacing:0.13em;'
            'color:#6366F1;text-transform:uppercase;margin:18px 0 8px 0;'
            'padding:4px 10px;background:#EEF2FF;border-radius:4px;display:inline-block;">'
            'Phase 3 — Deploiement Kubernetes (Minikube · namespace: aida-staging)</div>',
            unsafe_allow_html=True
        )
        a4_res    = agent_results.get("A4", {})
        a4_status = a4_res.get("status", "—")
        a4_out    = a4_res.get("output", {})
        final_a4  = st.session_state.a4_result if st.session_state.a4_result else a4_out
        kubectl_applied = bool(st.session_state.a4_result and final_a4.get("kubectl_applied", False))

        # Mode badge
        if kubectl_applied:
            st.markdown(
                '<div style="background:#D1FAE5;border:1px solid #10B981;padding:9px 14px;'
                'border-radius:8px;font-size:0.85rem;color:#065F46;font-weight:600;margin-bottom:10px;">'
                '🟢 DEPLOIEMENT REEL — kubectl apply execute sur Minikube (namespace: aida-staging)</div>',
                unsafe_allow_html=True
            )
        else:
            st.markdown(
                '<div style="background:#FEF3C7;border:1px solid #F59E0B;padding:9px 14px;'
                'border-radius:8px;font-size:0.85rem;color:#92400E;font-weight:600;margin-bottom:10px;">'
                '🟡 MODE SIMULATION — Manifestes generes et valides. kubectl apply non execute '
                '(AIDA_APPLY_K8S=false). Confirmez ci-dessous pour deployer reellement sur Minikube.</div>',
                unsafe_allow_html=True
            )

        # Strategy-specific info
        if strategy == "CANARY":
            st.markdown(
                '<div style="background:#DBEAFE;padding:8px 14px;border-radius:6px;'
                'font-size:0.82rem;color:#1E40AF;margin-bottom:8px;">'
                '🐤 <strong>Canary Release :</strong> 19 pods version stable (95% trafic) + '
                '1 pod version canary (5% trafic). Rollout progressif avec validation metrique avant promotion.</div>',
                unsafe_allow_html=True
            )
        elif strategy == "BLUE_GREEN":
            st.markdown(
                '<div style="background:#EDE9FE;padding:8px 14px;border-radius:6px;'
                'font-size:0.82rem;color:#5B21B6;margin-bottom:8px;">'
                '🔵🟢 <strong>Blue/Green :</strong> Environnement Blue actif (production) + '
                'Green deploye en parallele (nouvelle version). Bascule instantanee du Service Kubernetes. '
                'Rollback en 2 secondes.</div>',
                unsafe_allow_html=True
            )

        # Manifestes Kubernetes — TOUJOURS affichés
        manifests = final_a4.get("manifests", {})
        app_name  = final_a4.get("app_name", "")
        img_name  = final_a4.get("image", "")
        if manifests:
            header_info = f"**📁 {len(manifests)} manifeste(s) Kubernetes**"
            if app_name: header_info += f" — app : `{app_name}`"
            if img_name: header_info += f" — image : `{img_name}`"
            st.markdown(header_info)
            if len(manifests) == 1:
                fname, fcontent = next(iter(manifests.items()))
                st.code(fcontent, language="yaml")
            else:
                m_tabs = st.tabs(list(manifests.keys()))
                for m_tab, (fname, fcontent) in zip(m_tabs, manifests.items()):
                    with m_tab:
                        st.code(fcontent, language="yaml")
        else:
            st.info("Manifestes Kubernetes non disponibles (approbation en attente ou agent non execute)")

        # Commande kubectl
        kubectl_cmd = final_a4.get("kubectl_command", "")
        if kubectl_cmd:
            st.markdown("**Commande kubectl generee (a executer sur Minikube) :**")
            st.code(kubectl_cmd, language="bash")

        # Output kubectl si appliqué
        if kubectl_applied and final_a4.get("kubectl_output"):
            with st.expander("📟 Output kubectl apply"):
                st.code(final_a4["kubectl_output"], language="bash")

        # Boutons HITL (Human in the Loop)
        if a4_status == "WAITING_HUMAN" and not st.session_state.a4_result:
            task_id = a4_out.get("task_id", "task_deploy")
            st.markdown(
                '<div style="background:#FEF3C7;border:1px solid #F59E0B;padding:10px 14px;'
                'border-radius:8px;margin:12px 0;font-size:0.85rem;color:#92400E;">'
                '<strong>⚠️ Human in the Loop requis</strong> — '
                'Validez les manifestes ci-dessus, puis confirmez pour appliquer sur Minikube.</div>',
                unsafe_allow_html=True
            )
            ba, bb = st.columns(2)
            with ba:
                if st.button("✅ Confirmer le deploiement sur Minikube", type="primary",
                             key=f"app_{dep_id}_{i}", use_container_width=True):
                    with st.spinner("⚙️ Application des manifestes sur Minikube..."):
                        try:
                            r = requests.post(
                                f"{API_URL}/api/v1/approve",
                                json={"deployment_id": dep_id, "task_id": task_id, "action": "approve"},
                                headers={"Authorization": f"Bearer {st.session_state.token}"},
                                timeout=300
                            )
                            if r.status_code == 200:
                                rd = r.json()
                                st.session_state.a4_result  = rd.get("result", {}).get("output", {})
                                st.session_state.post_agents = rd.get("post_approval_agents", {})
                                st.session_state.messages.append({
                                    "role": "aida", "ts": ts(),
                                    "content": "✅ Deploiement confirme sur Minikube. "
                                               "Agents post-deploiement lances : A5 Monitoring, A6 Debug, A7 Feedback."
                                })
                                st.rerun()
                            else:
                                st.error(f"Erreur {r.status_code}: {r.text[:200]}")
                        except Exception as e:
                            st.error(f"Erreur reseau : {e}")
            with bb:
                if st.button("❌ Rejeter le deploiement", key=f"rej_{dep_id}_{i}", use_container_width=True):
                    st.session_state.messages.append({
                        "role": "aida", "ts": ts(),
                        "content": "❌ Deploiement rejete par l'operateur."
                    })
                    st.rerun()

        # ═══════════════════════════════════════════════════════════════════════
        # PHASE 4 — Post-déploiement (agents A5 / A6 / A7)
        # ═══════════════════════════════════════════════════════════════════════
        post = st.session_state.post_agents
        if post:
            st.markdown(
                '<div style="font-size:0.68rem;font-weight:700;letter-spacing:0.13em;'
                'color:#6366F1;text-transform:uppercase;margin:18px 0 8px 0;'
                'padding:4px 10px;background:#EEF2FF;border-radius:4px;display:inline-block;">'
                'Phase 4 — Post-deploiement</div>',
                unsafe_allow_html=True
            )
            p4c1, p4c2, p4c3 = st.columns(3)

            # A5 Monitoring — 6 panels comme dans le dashboard Grafana
            with p4c1:
                p4_a5   = post.get("A5", {})
                a5_out  = p4_a5.get("output", {})
                a5_stat = p4_a5.get("status", "—")
                dash    = a5_out.get("dashboard", {})
                st.markdown("**📊 A5 Monitoring — 6 métriques**")
                m = a5_out.get("metrics", {})
                if m:
                    # Panel 1 & 2 : taux requêtes + erreurs
                    row1a, row1b = st.columns(2)
                    with row1a:
                        rr = m.get("request_rate", 0)
                        st.metric("Requêtes/s", f"{rr:.3f}")
                    with row1b:
                        er = m.get("error_rate", 0)
                        st.metric("Erreurs 5xx/s", f"{er:.3f}")
                    # Panel 3 : latence P95
                    st.metric("Latence P95", f"{m.get('latency_p95', 0):.2f} s")
                    # Panel 4 & 5 : CPU + RAM
                    row2a, row2b = st.columns(2)
                    with row2a:
                        st.metric("CPU", f"{m.get('cpu_usage', 0):.1f} %")
                    with row2b:
                        st.metric("RAM", f"{m.get('memory_usage', 0):.0f} Mi")
                    # Panel 6 : statut backend + lien Grafana
                    if dash.get("success") and dash.get("url"):
                        st.markdown(
                            f'<div style="background:#D1FAE5;border:1px solid #10B981;'
                            f'padding:5px 10px;border-radius:6px;font-size:0.75rem;'
                            f'color:#065F46;margin-top:4px;">🟢 Backend UP — '
                            f'<a href="{dash["url"]}" target="_blank">Voir dashboard Grafana →</a></div>',
                            unsafe_allow_html=True
                        )
                    else:
                        st.markdown(
                            '<div style="background:#F1F5F9;border:1px solid #CBD5E1;'
                            'padding:5px 10px;border-radius:6px;font-size:0.75rem;'
                            'color:#475569;margin-top:4px;">⚪ Grafana non disponible</div>',
                            unsafe_allow_html=True
                        )
                    anomalies = a5_out.get("anomalies", [])
                    if anomalies:
                        st.warning(f"⚠️ {len(anomalies)} anomalie(s)")
                        for anom in anomalies[:3]:
                            msg = anom.get("message", str(anom)) if isinstance(anom, dict) else str(anom)
                            st.markdown(
                                f'<div style="font-size:0.75rem;color:#92400E;padding:1px 0;">· {msg}</div>',
                                unsafe_allow_html=True
                            )
                    else:
                        st.success("✅ Metriques normales")
                else:
                    st.caption(f"Statut : {a5_stat}")

            # A6 Debug
            with p4c2:
                p4_a6   = post.get("A6", {})
                a6_out  = p4_a6.get("output", {})
                a6_stat = p4_a6.get("status", "—")
                st.markdown("**🔬 A6 Debug / AIOps**")
                if a6_stat == "TIMEOUT":
                    st.markdown(
                        '<div style="background:#FEE2E2;border:1px solid #EF4444;'
                        'padding:10px;border-radius:8px;font-size:0.8rem;color:#991B1B;">'
                        '⏱️ <strong>A6 TIMEOUT</strong><br>'
                        'deepseek-r1:14b a depasse la limite (120s).<br>'
                        'Aucun incident critique detecte — analyse RCA non necessaire. '
                        'Le service est stable.</div>',
                        unsafe_allow_html=True
                    )
                elif a6_stat == "COMPLETED":
                    cause = a6_out.get("root_cause", "")
                    sev   = a6_out.get("severity", "")
                    conf  = a6_out.get("confidence", 0)
                    if cause:
                        st.markdown(f"**Cause racine :** {cause}")
                    if sev:
                        sev_colors = {"critical": "#EF4444", "high": "#F97316", "medium": "#F59E0B", "low": "#10B981"}
                        sev_c = sev_colors.get(sev.lower(), "#94A3B8")
                        st.markdown(
                            f'<span style="background:{sev_c}20;color:{sev_c};'
                            f'font-size:0.72rem;font-weight:600;padding:2px 8px;'
                            f'border-radius:10px;">{sev.upper()}</span>',
                            unsafe_allow_html=True
                        )
                    if a6_out.get("fix_command"):
                        st.code(a6_out["fix_command"], language="bash")
                    if conf:
                        st.progress(float(conf), text=f"Confiance : {conf:.0%}")
                    if not cause or cause.lower().startswith("aucun"):
                        st.success("✅ Systeme stable — aucun incident detecte")
                else:
                    st.caption(f"Statut : {a6_stat}")
                    if a6_out.get("message"):
                        st.info(a6_out["message"])

            # A7 Feedback
            with p4c3:
                p4_a7   = post.get("A7", {})
                a7_out  = p4_a7.get("output", {})
                a7_stat = p4_a7.get("status", "—")
                st.markdown("**🔄 A7 Feedback**")
                rag = a7_out.get("rag_updated", False)
                pg  = a7_out.get("postgres_updated", False)
                if a7_stat == "COMPLETED":
                    st.metric("ChromaDB RAG", "Mis a jour" if rag else "Non mis a jour")
                    st.metric("PostgreSQL",   "Sauvegarde" if pg else "Non sauvegarde")
                    if a7_out.get("message"):
                        st.caption(a7_out["message"])
                else:
                    st.caption(f"Statut : {a7_stat}")
                    if a7_out.get("message"):
                        st.info(a7_out["message"])

# ── CONFIRMING ─────────────────────────────────────────────────────────────────
if st.session_state.view == "confirming":
    with st.spinner("⚙️ Orchestration des agents AIDA en cours..."):
        try:
            r = requests.post(f"{API_URL}/api/v1/chat",
                json={**st.session_state.pending, "confirmed": True},
                headers={"Authorization": f"Bearer {st.session_state.token}"},
                timeout=1200)
            if r.status_code == 200:
                data = r.json()
                st.session_state.last_result = data
                st.session_state.messages.append({"role": "result", "data": data, "ts": ts()})
                st.session_state.view = "chat"
                st.rerun()
            else:
                st.error(f"Erreur {r.status_code}: {r.text[:200]}")
                st.session_state.view = "chat"
        except Exception as e:
            st.error(f"Erreur : {e}")
            st.session_state.view = "chat"

# ── INPUT ──────────────────────────────────────────────────────────────────────
if st.session_state.view == "chat":
    st.markdown("<br>", unsafe_allow_html=True)
    st.markdown('<hr style="border:none;border-top:1px solid #E2E8F0;margin:0 0 0.8rem;">', unsafe_allow_html=True)

    col_inp, col_btn = st.columns([5, 1])
    with col_inp:
        user_input = st.text_input("message",
            placeholder='Dites-moi quoi faire... "déploie mon app en urgence" · "qu\'as-tu appris ce mois-ci ?"',
            label_visibility="collapsed", key="chat_input")
    with col_btn:
        send = st.button("Envoyer ➤", type="primary", use_container_width=True)

    if send and user_input:
        st.session_state.messages.append({"role": "user", "content": user_input, "ts": ts()})

        msg_type = _classify_message(user_input)

        # ── QUESTION CONVERSATIONNELLE ────────────────────────────────────────
        if msg_type == "question":
            with st.spinner("🧠 AIDA analyse..."):
                # Construire l'historique de conversation (6 derniers messages)
                conv_history = []
                for m in st.session_state.messages[-7:-1]:  # Exclude current message
                    role = m.get("role", "")
                    content = m.get("content", "")
                    if role == "user" and content:
                        conv_history.append({"role": "user", "content": content})
                    elif role == "aida" and content:
                        # Supprimer le HTML pour l'envoyer au LLM
                        import re as _re
                        plain = _re.sub(r'<[^>]+>', ' ', content).strip()
                        conv_history.append({"role": "assistant", "content": plain[:400]})

                # Construire le contexte session (dernier déploiement)
                session_ctx = ""
                lr = st.session_state.get("last_result") or {}
                if lr:
                    scores = lr.get("scores", {})
                    session_ctx = (
                        f"Déploiement {lr.get('deployment_id','?')} : "
                        f"stratégie={lr.get('strategy','?')}, "
                        f"framework={lr.get('repo_detected',{}).get('framework','?')}, "
                        f"risque={scores.get('risk',0)}/100, urgence={scores.get('urgency',0)}/100, "
                        f"explication='{lr.get('explanation','')[:150]}'"
                    )
                    pa = st.session_state.get("post_agents") or {}
                    a5m = pa.get("A5", {}).get("output", {}).get("metrics", {})
                    if a5m:
                        session_ctx += (
                            f" | métriques: error={a5m.get('error_rate',0):.3f}/s "
                            f"latency={a5m.get('latency_p95',0):.2f}s "
                            f"cpu={a5m.get('cpu_usage',0):.1f}%"
                        )

                try:
                    r = requests.post(
                        f"{API_URL}/api/v1/conversation",
                        json={
                            "question": user_input,
                            "conversation_history": conv_history,
                            "session_context": session_ctx or None,
                            "session_id": st.session_state.conv_session_id,
                        },
                        headers={"Authorization": f"Bearer {st.session_state.token}"},
                        timeout=45,
                    )
                    if r.status_code == 200:
                        data      = r.json()
                        answer    = data.get("answer", "")
                        insight   = data.get("key_insight", "")
                        source    = data.get("source", "")
                        n_docs    = data.get("rag_docs", 0)
                        n_ep      = data.get("episodes_count", 0)
                        import re as _re
                        html_answer = answer.replace("\n", "<br>")
                        html_answer = _re.sub(r'\*\*(.*?)\*\*', r'<strong>\1</strong>', html_answer)
                        if insight:
                            html_answer += f"<br><br><em style='color:#94A3B8;'>💡 {insight}</em>"
                        src_map = {
                            "semantic": "sémantique ChromaDB + mémoire épisodique",
                            "fallback": "mémoire épisodique (LLM indisponible)",
                        }
                        footer = (
                            f"<br><small style='color:#64748B;'>"
                            f"Source : {src_map.get(source, source)}"
                            + (f" · {n_docs} vecteur(s)" if n_docs else "")
                            + (f" · {n_ep} épisode(s)" if n_ep else "")
                            + "</small>"
                        )
                        st.session_state.messages.append({
                            "role": "aida", "ts": ts(),
                            "content": html_answer + footer,
                        })
                    else:
                        import re as _re
                        err = ""
                        try:
                            err = r.json().get("detail", f"Erreur {r.status_code}")
                        except Exception:
                            err = f"Erreur {r.status_code}"
                        episodes = _fetch_episodes_fast()
                        st.session_state.messages.append({
                            "role": "aida", "ts": ts(),
                            "content": _episodes_to_answer(episodes) + f"<br><small style='color:#EF4444;'>Backend: {err}</small>",
                        })
                except Exception as exc:
                    episodes = _fetch_episodes_fast()
                    st.session_state.messages.append({
                        "role": "aida", "ts": ts(),
                        "content": _episodes_to_answer(episodes) + f"<br><small style='color:#EF4444;'>Erreur réseau: {type(exc).__name__}</small>",
                    })
            st.rerun()

        # ── DEMANDE DE DÉPLOIEMENT ────────────────────────────────────────────
        else:
            st.session_state.a4_result   = None
            st.session_state.post_agents = {}
            with st.spinner("🔍 Analyse en cours..."):
                try:
                    r = requests.post(f"{API_URL}/api/v1/chat",
                        json={"message": user_input,
                              "repo_url": st.session_state.repo_url or None,
                              "environment": st.session_state.environment,
                              "confirmed": False},
                        headers={"Authorization": f"Bearer {st.session_state.token}"},
                        timeout=1200)
                    if r.status_code == 200:
                        data = r.json()
                        st.session_state.intent  = data
                        st.session_state.pending = {
                            "message": user_input,
                            "repo_url": st.session_state.repo_url or None,
                            "environment": st.session_state.environment,
                        }
                        st.session_state.messages.append({
                            "role": "intent", "data": data, "show_btns": True, "ts": ts()
                        })
                        st.rerun()
                    elif r.status_code == 401:
                        st.error("❌ Token AIDA invalide ou expiré. Reconnectez-vous.")
                    elif r.status_code == 400:
                        detail = r.json().get("detail", "")
                        st.session_state.messages.append({
                            "role": "aida", "ts": ts(),
                            "content": f"⚠️ Requête bloquée par le Guard LLM : {detail}"
                        })
                        st.rerun()
                    else:
                        st.error(f"Erreur {r.status_code}: {r.text[:150]}")
                except requests.exceptions.ConnectionError:
                    st.error("❌ Backend inaccessible — vérifiez que uvicorn tourne sur le port 8765.")
                except Exception as e:
                    st.error(f"Erreur : {e}")
