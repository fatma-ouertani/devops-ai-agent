<h1 align="center">🧠 AIDEN</h1>
<h3 align="center">Multi-Agent AI System for End-to-End DevOps Automation</h3>

<p align="center">
  From a natural-language request to a running Kubernetes deployment — no YAML, no manual pipeline writing.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/status-PFE_capstone-success"/>
  <img src="https://img.shields.io/badge/mention-Excellent-brightgreen"/>
  <img src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white"/>
  <img src="https://img.shields.io/badge/React-61DAFB?logo=react&logoColor=black"/>
  <img src="https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white"/>
  <img src="https://img.shields.io/badge/Kubernetes-326CE5?logo=kubernetes&logoColor=white"/>
  <img src="https://img.shields.io/badge/Azure-0078D4?logo=microsoftazure&logoColor=white"/>
</p>

---

## What is AIDEN?

AIDEN is a multi-agent AI system that automates the full DevOps pipeline — from a plain-language request to a deployed, monitored application on Kubernetes. It was built as a final-year engineering capstone project (soutenue avec la mention **Excellent**).

Instead of a single AI wrapper around `kubectl`, AIDEN is a coordinated system of **8 specialized agents**, each responsible for one stage of the pipeline: intent analysis, repo analysis, deployment strategy, pipeline generation, Kubernetes deployment, monitoring, debugging, and security auditing.

## Why it's different

Most "AI DevOps" demos either hide everything behind a black box or require constant hand-holding. AIDEN is built around three core ideas:

- **🎯 Intent Compiler** — turns a natural-language request into a structured decision: 12 signals are extracted from the request and repo, reduced to 4 scores, and mapped to one of 5 deployment strategies. No hardcoded rules, no guesswork.
- **🔍 Explainable by design** — every decision the system makes is logged with the reasoning behind it, producing a full audit trail a human can actually read and challenge.
- **🧑‍💻 Human-in-the-loop, deliberately** — the system stops at **5 mandatory checkpoints** before taking any action that touches production. Autonomy where it's safe, a human gate where it isn't.

On top of that, AIDEN has **episodic memory**: past deployments (and their outcomes) are stored in ChromaDB + PostgreSQL, so the system's recommendations improve as it sees more of your infrastructure.

## Architecture

```
Natural language request
        │
        ▼
 ┌─────────────┐     ┌──────────────┐     ┌───────────────────┐
 │   Intent     │────▶│  Repo /      │────▶│  Deployment        │
 │   Compiler   │     │  Strategy    │     │  Strategy Selector  │
 └─────────────┘     │  Agents      │     └───────────────────┘
                      └──────────────┘              │
                                                     ▼
 ┌─────────────┐     ┌──────────────┐     ┌───────────────────┐
 │  Security    │◀────│  Monitoring/ │◀────│  Kubernetes         │
 │  Audit (A8)  │     │  Debug Agents│     │  Deployment (K3s)   │
 └─────────────┘     └──────────────┘     └───────────────────┘
        │
        ▼
  HITL checkpoint (5x across the pipeline)
```

Deployed on a **K3s cluster on Azure** (Sweden Central) rather than managed AKS — a deliberate trade-off for full control over the cluster and lower cost during development, at the price of managing upgrades and HA manually.

## Tech stack

| Layer | Technology |
|---|---|
| Backend | FastAPI |
| Frontend | React + TypeScript |
| Orchestration | Kubernetes (K3s) on Azure VM |
| LLM inference | Ollama (local) |
| Memory | ChromaDB (vector) + PostgreSQL (relational) |
| Security | Trivy, SonarQube, Falco (eBPF runtime security) |

## What it can deploy today

AIDEN has been validated end-to-end against three real application types:
- A **Django** application
- A **FastAPI** application
- **Wagtail CMS** (bakerydemo)

## Security model

Two layers of protection sit alongside the 8-agent pipeline:
- **Guard LLM** — regex filtering + RBAC + semantic verification (qwen3:8b) before any agent action executes
- **Falco** — eBPF-based runtime security monitoring on the cluster itself
- Agent A8 additionally runs a 5-tool audit chain (Trivy, SonarQube, and others) on every deployment

## Status

This is an active capstone project. Core pipeline, 8-agent orchestration, HITL checkpoints, and episodic memory are implemented and validated against real deployments. Ongoing work focuses on refining the frontend (live pipeline visualization, per-agent evaluation dashboards) and extending framework coverage beyond Django/FastAPI/Wagtail.

---

<p align="center"><i>Built solo as a final-year engineering capstone at ESPRIT (2026).</i></p>
