"""Génère la présentation de stage AIDA — 3 slides."""
from pptx import Presentation
from pptx.util import Inches, Pt, Emu
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches, Pt
import pptx.oxml.ns as nsmap
from lxml import etree

# ── Palette AIDA (bleu tech + blanc) ─────────────────────────────────────────
NAVY      = RGBColor(0x0D, 0x1B, 0x3E)   # fond principal bleu marine
BLUE      = RGBColor(0x1A, 0x73, 0xE8)   # accent bleu vif
CYAN      = RGBColor(0x00, 0xC8, 0xFF)   # accent cyan
WHITE     = RGBColor(0xFF, 0xFF, 0xFF)
GRAY_LIGHT= RGBColor(0xE8, 0xF0, 0xFE)
GRAY_TEXT = RGBColor(0xB0, 0xBE, 0xC5)
GREEN     = RGBColor(0x34, 0xA8, 0x53)
ORANGE    = RGBColor(0xFF, 0x6D, 0x00)

prs = Presentation()
prs.slide_width  = Inches(13.33)
prs.slide_height = Inches(7.5)

BLANK = prs.slide_layouts[6]  # layout vide


# ══════════════════════════════════════════════════════════════════════════════
# Helpers
# ══════════════════════════════════════════════════════════════════════════════

def bg(slide, color: RGBColor):
    """Remplit le fond de la slide avec une couleur unie."""
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = color


def rect(slide, l, t, w, h, color: RGBColor, alpha=None):
    """Ajoute un rectangle coloré."""
    shape = slide.shapes.add_shape(1, Inches(l), Inches(t), Inches(w), Inches(h))
    shape.line.fill.background()
    shape.fill.solid()
    shape.fill.fore_color.rgb = color
    return shape


def txt(slide, text, l, t, w, h,
        size=18, bold=False, color=WHITE, align=PP_ALIGN.LEFT,
        italic=False, wrap=True):
    """Ajoute une zone de texte."""
    txb = slide.shapes.add_textbox(Inches(l), Inches(t), Inches(w), Inches(h))
    txb.word_wrap = wrap
    tf = txb.text_frame
    tf.word_wrap = wrap
    p = tf.paragraphs[0]
    p.alignment = align
    run = p.add_run()
    run.text = text
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.italic = italic
    run.font.color.rgb = color
    return txb


def add_bullet(tf, text, size=14, color=WHITE, indent=0, bold=False):
    """Ajoute un paragraphe bullet dans un text frame existant."""
    from pptx.util import Pt
    p = tf.add_paragraph()
    p.alignment = PP_ALIGN.LEFT
    p.level = indent
    run = p.add_run()
    run.text = text
    run.font.size = Pt(size)
    run.font.color.rgb = color
    run.font.bold = bold
    return p


def divider(slide, t, color=CYAN):
    """Ligne horizontale décorative."""
    line = slide.shapes.add_connector(1, Inches(0.5), Inches(t), Inches(12.83), Inches(t))
    line.line.color.rgb = color
    line.line.width = Pt(1.5)


# ══════════════════════════════════════════════════════════════════════════════
# SLIDE 1 — Identité
# ══════════════════════════════════════════════════════════════════════════════

s1 = prs.slides.add_slide(BLANK)
bg(s1, NAVY)

# Bande de couleur gauche
rect(s1, 0, 0, 3.5, 7.5, BLUE)

# Accent cyan vertical
rect(s1, 3.5, 0, 0.08, 7.5, CYAN)

# Logo / icône placeholder (cercle décoratif en haut à gauche)
circle = s1.shapes.add_shape(9, Inches(0.6), Inches(0.5), Inches(2.3), Inches(2.3))
circle.fill.solid()
circle.fill.fore_color.rgb = NAVY
circle.line.color.rgb = CYAN
circle.line.width = Pt(2)

txt(s1, "🎓", 0.85, 0.65, 1.8, 1.8, size=52, align=PP_ALIGN.CENTER)

# Nom de l'université
txt(s1, "ESPRIT", 0.3, 3.1, 2.9, 0.55,
    size=22, bold=True, color=CYAN, align=PP_ALIGN.CENTER)
txt(s1, "École Supérieure Privée d'Ingénierie\net de Technologies", 0.2, 3.65, 3.1, 0.9,
    size=11, color=GRAY_LIGHT, align=PP_ALIGN.CENTER, italic=True)

# Année académique
txt(s1, "Année académique  2025 – 2026", 0.2, 6.8, 3.1, 0.45,
    size=10, color=GRAY_TEXT, align=PP_ALIGN.CENTER)

# === Partie droite ===

# Titre de la présentation
txt(s1, "AIDA", 4.0, 0.7, 8.8, 1.1,
    size=72, bold=True, color=WHITE, align=PP_ALIGN.LEFT)
txt(s1, "AI-Driven DevOps Automation Platform", 4.0, 1.75, 8.8, 0.5,
    size=18, color=CYAN, align=PP_ALIGN.LEFT)

divider(s1, 2.5, color=BLUE)

# Photo placeholder
photo_box = s1.shapes.add_shape(1, Inches(4.0), Inches(2.8), Inches(2.0), Inches(2.5))
photo_box.fill.solid()
photo_box.fill.fore_color.rgb = RGBColor(0x1A, 0x32, 0x5A)
photo_box.line.color.rgb = CYAN
photo_box.line.width = Pt(1.5)
txt(s1, "Photo", 4.0, 3.75, 2.0, 0.5, size=13, color=GRAY_TEXT, align=PP_ALIGN.CENTER)

# Infos stagiaire
txt(s1, "Fatma Ouertani", 6.3, 2.8, 6.5, 0.65,
    size=28, bold=True, color=WHITE)
txt(s1, "Stagiaire PFE  —  Génie Informatique", 6.3, 3.45, 6.5, 0.45,
    size=14, color=CYAN, italic=True)

txt(s1, "📧  fatma.ouertani@esprit.tn",   6.3, 4.05, 6.5, 0.4, size=12, color=GRAY_LIGHT)
txt(s1, "🏢  Entreprise d'accueil",        6.3, 4.45, 6.5, 0.4, size=12, color=GRAY_LIGHT)
txt(s1, "📅  Février 2026 – Juillet 2026", 6.3, 4.85, 6.5, 0.4, size=12, color=GRAY_LIGHT)

# Type de stage
rect(s1, 4.0, 6.4, 2.8, 0.55, BLUE)
txt(s1, "Projet de Fin d'Études (PFE)", 4.05, 6.42, 2.7, 0.5,
    size=12, bold=True, color=WHITE, align=PP_ALIGN.CENTER)

# Numéro de slide
txt(s1, "1 / 3", 12.5, 7.1, 0.7, 0.35, size=10, color=GRAY_TEXT, align=PP_ALIGN.RIGHT)


# ══════════════════════════════════════════════════════════════════════════════
# SLIDE 2 — Description du projet
# ══════════════════════════════════════════════════════════════════════════════

s2 = prs.slides.add_slide(BLANK)
bg(s2, NAVY)

# Header band
rect(s2, 0, 0, 13.33, 1.35, BLUE)
rect(s2, 0, 1.35, 13.33, 0.06, CYAN)

txt(s2, "AIDA — Description du Projet", 0.4, 0.15, 10, 0.65,
    size=30, bold=True, color=WHITE)
txt(s2, "Slide 2  |  Idée générale & Plan d'exécution", 0.4, 0.8, 9, 0.45,
    size=13, color=CYAN, italic=True)
txt(s2, "2 / 3", 12.5, 0.2, 0.7, 0.35, size=10, color=GRAY_LIGHT, align=PP_ALIGN.RIGHT)

# ── Colonne gauche : Idée générale ─────────────────────────────────────────
rect(s2, 0.3, 1.6, 5.8, 0.45, BLUE)
txt(s2, "  💡  Idée Générale", 0.3, 1.6, 5.8, 0.45, size=14, bold=True, color=WHITE)

box_left = s2.shapes.add_textbox(Inches(0.35), Inches(2.15), Inches(5.7), Inches(4.8))
box_left.word_wrap = True
tf_l = box_left.text_frame
tf_l.word_wrap = True

items_left = [
    ("🎯  Objectif", True),
    ("Automatiser le cycle DevOps complet (analyse → déploiement → monitoring → debug) grâce à 8 agents IA spécialisés.", False),
    ("", False),
    ("🤖  Les 8 Agents", True),
    ("A0  Orchestrateur & Analyzer — coordonne le pipeline", False),
    ("A1  Planner — génère le DAG d'exécution", False),
    ("A2  Infrastructure — Terraform (IaC)", False),
    ("A3  CI/CD — GitHub Actions pipelines", False),
    ("A4  Deployment — manifests Kubernetes", False),
    ("A5  Monitoring — Prometheus + Grafana", False),
    ("A6  Debug — diagnostic CrashLoopBackOff", False),
    ("A8  Security — Bandit · Checkov · Trivy · OPA", False),
    ("", False),
    ("⚡  Stack Technique", True),
    ("FastAPI · Ollama (LLM local) · LangChain · LangGraph", False),
    ("PostgreSQL · ChromaDB (RAG) · Redis · Kubernetes", False),
    ("React 18 + TypeScript (frontend)", False),
]

first = True
for item, is_title in items_left:
    if first:
        p = tf_l.paragraphs[0]
        first = False
    else:
        p = tf_l.add_paragraph()
    run = p.add_run()
    run.text = item
    run.font.size = Pt(11.5 if not is_title else 13)
    run.font.bold = is_title
    run.font.color.rgb = CYAN if is_title else (GRAY_LIGHT if item else WHITE)

# ── Colonne droite : Plan d'exécution ─────────────────────────────────────
rect(s2, 6.6, 1.6, 6.4, 0.45, RGBColor(0x0A, 0x4A, 0x8A))
txt(s2, "  🗺️  Plan d'Exécution", 6.6, 1.6, 6.4, 0.45, size=14, bold=True, color=WHITE)

phases = [
    ("Phase 1", "Analyse & Architecture",
     "Étude des besoins · conception du DAG multi-agents · choix du stack technique",
     GREEN, "✅ Terminée"),
    ("Phase 2", "Développement Backend",
     "8 agents IA · API FastAPI · RAG hybride · sécurité LLM",
     GREEN, "✅ Terminée"),
    ("Phase 3", "Frontend React",
     "Interface chat SSE · visualisation temps réel · auth JWT",
     BLUE, "🔄 En cours"),
    ("Phase 4", "Tests & Évaluation",
     "Suite pytest (204 tests) · métriques F1 · DeepEval · CI/CD",
     BLUE, "🔄 En cours"),
    ("Phase 5", "Rapport & Soutenance",
     "Rédaction du rapport PFE · préparation de la soutenance",
     ORANGE, "📝 À venir"),
]

y = 2.2
for phase_num, phase_title, phase_desc, color, status in phases:
    # Badge phase
    badge = s2.shapes.add_shape(1, Inches(6.65), Inches(y), Inches(1.1), Inches(0.32))
    badge.fill.solid(); badge.fill.fore_color.rgb = color
    badge.line.fill.background()
    txt(s2, phase_num, 6.65, y, 1.1, 0.32, size=9, bold=True, color=WHITE, align=PP_ALIGN.CENTER)

    txt(s2, phase_title, 7.85, y - 0.02, 3.6, 0.35, size=12, bold=True, color=WHITE)
    txt(s2, status, 11.55, y - 0.02, 1.35, 0.35, size=10, color=color, align=PP_ALIGN.RIGHT)
    txt(s2, phase_desc, 6.65, y + 0.33, 6.3, 0.45, size=10, color=GRAY_LIGHT)

    # Connecteur vertical
    if y < 5.8:
        conn = s2.shapes.add_connector(1,
            Inches(7.18), Inches(y + 0.55), Inches(7.18), Inches(y + 0.82))
        conn.line.color.rgb = color
        conn.line.width = Pt(1.5)
    y += 1.05


# ══════════════════════════════════════════════════════════════════════════════
# SLIDE 3 — Avancement & Dates
# ══════════════════════════════════════════════════════════════════════════════

s3 = prs.slides.add_slide(BLANK)
bg(s3, NAVY)

rect(s3, 0, 0, 13.33, 1.35, RGBColor(0x0A, 0x3A, 0x6E))
rect(s3, 0, 1.35, 13.33, 0.06, CYAN)

txt(s3, "AIDA — Avancement du Projet", 0.4, 0.15, 10, 0.65,
    size=30, bold=True, color=WHITE)
txt(s3, "Slide 3  |  Réalisations · À faire · Dates clés", 0.4, 0.8, 9, 0.45,
    size=13, color=CYAN, italic=True)
txt(s3, "3 / 3", 12.5, 0.2, 0.7, 0.35, size=10, color=GRAY_LIGHT, align=PP_ALIGN.RIGHT)

# ── Colonne gauche : Réalisé ───────────────────────────────────────────────
rect(s3, 0.3, 1.6, 5.9, 0.42, GREEN)
txt(s3, "  ✅  Réalisé", 0.3, 1.6, 5.9, 0.42, size=14, bold=True, color=WHITE)

done_box = s3.shapes.add_textbox(Inches(0.35), Inches(2.1), Inches(5.8), Inches(4.5))
done_box.word_wrap = True
tf_d = done_box.text_frame; tf_d.word_wrap = True

done_items = [
    "8 agents IA backend (A0→A8) fonctionnels",
    "RAG hybride BM25 + ChromaDB (vectoriel)",
    "API FastAPI avec streaming SSE temps réel",
    "Frontend React 18 + TypeScript + Vite",
    "Authentication JWT + sécurité LLM (GuardLLM)",
    "Scan sécurité A8 : Bandit · Checkov · Trivy · OPA",
    "Fast-path A6 : diagnostic sans LLM (F1 = 0.93)",
    "Suite de tests pytest : 204 tests (171 unit passent)",
    "Métriques DeepEval : Hallucination · Relevancy · G-Eval",
    "Pipeline CI/CD GitHub Actions (4 jobs automatisés)",
    "Déploiement Kubernetes : manifests Rolling / Canary / Blue-Green",
    "Dashboard Grafana généré automatiquement par A5",
]

first = True
for item in done_items:
    if first:
        p = tf_d.paragraphs[0]; first = False
    else:
        p = tf_d.add_paragraph()
    run = p.add_run()
    run.text = f"▸  {item}"
    run.font.size = Pt(11)
    run.font.color.rgb = GRAY_LIGHT

# ── Colonne droite : À faire ───────────────────────────────────────────────
rect(s3, 6.6, 1.6, 3.0, 0.42, ORANGE)
txt(s3, "  📝  À faire", 6.6, 1.6, 3.0, 0.42, size=14, bold=True, color=WHITE)

todo_box = s3.shapes.add_textbox(Inches(6.65), Inches(2.1), Inches(2.9), Inches(2.8))
todo_box.word_wrap = True
tf_t = todo_box.text_frame; tf_t.word_wrap = True

todo_items = [
    "Finaliser l'interface React (pages Memory, Report)",
    "Tests E2E Kubernetes (minikube)",
    "Tests LLM complets avec Ollama",
    "Rédaction du rapport PFE",
    "Préparation de la soutenance",
    "Optimisation des prompts LLM",
]

first = True
for item in todo_items:
    if first:
        p = tf_t.paragraphs[0]; first = False
    else:
        p = tf_t.add_paragraph()
    run = p.add_run()
    run.text = f"◦  {item}"
    run.font.size = Pt(11)
    run.font.color.rgb = GRAY_LIGHT

# ── Dates clés (en bas à droite) ──────────────────────────────────────────
rect(s3, 9.8, 1.6, 3.2, 0.42, BLUE)
txt(s3, "  📅  Dates Clés", 9.8, 1.6, 3.2, 0.42, size=14, bold=True, color=WHITE)

dates = [
    ("Début du stage",          "Février 2026",  CYAN),
    ("Dépôt du rapport PFE",    "Juin 2026",     ORANGE),
    ("Fin du stage",            "Juillet 2026",  GREEN),
    ("Soutenance",              "Juillet 2026",  WHITE),
]

y_d = 2.15
for label, date, color in dates:
    d_box = s3.shapes.add_shape(1, Inches(9.85), Inches(y_d), Inches(3.1), Inches(0.52))
    d_box.fill.solid()
    d_box.fill.fore_color.rgb = RGBColor(0x10, 0x25, 0x50)
    d_box.line.color.rgb = color
    d_box.line.width = Pt(1.2)
    txt(s3, label, 9.95, y_d + 0.02, 2.0, 0.27, size=9, color=GRAY_LIGHT)
    txt(s3, date,  9.95, y_d + 0.26, 2.0, 0.27, size=12, bold=True, color=color)
    y_d += 0.62

# ── Barre de progression globale ──────────────────────────────────────────
rect(s3, 0.3, 6.55, 12.73, 0.42, RGBColor(0x0D, 0x25, 0x55))
rect(s3, 0.3, 6.55, 8.91,  0.42, BLUE)   # 70% de 12.73
txt(s3, "Progression globale du projet — 70%", 0.4, 6.57, 6.0, 0.38,
    size=12, bold=True, color=WHITE)
txt(s3, "70%", 12.6, 6.57, 0.6, 0.38,
    size=12, bold=True, color=CYAN, align=PP_ALIGN.RIGHT)

# ── Pied de page ──────────────────────────────────────────────────────────
divider(s3, 7.22, color=RGBColor(0x1A, 0x40, 0x80))
txt(s3, "Fatma Ouertani  •  PFE ESPRIT  •  AIDA — AI-Driven DevOps Automation Platform  •  2025-2026",
    0.3, 7.25, 12.5, 0.3, size=9, color=GRAY_TEXT, align=PP_ALIGN.CENTER)


# ══════════════════════════════════════════════════════════════════════════════
# Sauvegarde
# ══════════════════════════════════════════════════════════════════════════════
OUTPUT = r"C:\Users\Best Pc\aida\AIDA_Presentation_FatmaOuertani.pptx"
prs.save(OUTPUT)
print(f"[OK] Presentation saved: {OUTPUT}")
