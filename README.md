# Rfolio

AI-powered LaTeX Resume Studio with real local Tectonic PDF compilation, SyncTeX inverse search, Overleaf template gallery integration, and multi-provider LLM editing (NVIDIA NIM, Gemini, ChatGPT, Claude, Ollama).

## Quick Start (Local)

1. Install dependencies (`requests`, `pypdf`) and [Tectonic](https://tectonic-typesetting.github.io/).
2. Copy `config.example.json` to `config.local.json` (or export `NVIDIA_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`).
3. Run:

```bash
python3 server.py
```

Open `http://localhost:8765`.

## Deploying Live

Because Rfolio compiles real LaTeX to PDF via the **Tectonic** binary (`~20MB` + CTAN cache) and persists workspaces, a **Docker container host** (Render, Railway, Fly.io, or Google Cloud Run) is recommended over Vercel serverless functions (which have tight binary/timeout/ephemeral filesystem limits).

```bash
docker build -t rfolio .
docker run -p 8765:8765 -e NVIDIA_API_KEY="nvapi-..." rfolio
```
