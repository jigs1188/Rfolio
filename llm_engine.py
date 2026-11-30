"""Multi-provider LLM resume generation, clarifying Q&A, key failover, and live LaTeX editing engine."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import requests

from security import validate_outbound_url

CONFIG_LOCAL_PATH = Path(__file__).resolve().parent / "config.local.json"
NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
NVIDIA_VERIFIED_MODELS = [
    "poolside/laguna-xs-2.1",
    "nvidia/nemotron-3.5-bolt-e4b",
    "minimaxai/minimax-m3.1-flash",
    "nvidia/nemotron-3-ultra-550b-a55b",
    "stepfun-ai/step-5-preview",
    "mistralai/mistral-large-4-1t-a52b",
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
]
NVIDIA_UNAVAILABLE_FREE_MODELS = {
    "bigcode/starcoder2-15b",
    "google/gemma-3-12b-it",
    "google/gemma-3-4b-it",
}

SYSTEM_PROMPT = """You are an expert LaTeX resume engineer and career writer inside Resume Studio.
You have full command of LaTeX layout, macros, spacing, typography, packages, and resume writing.
Your job is to fulfill the user's instruction—whether updating resume content OR modifying LaTeX code/design/macros/layout/margins/colors (such as fixing overflowing headings, adjusting column widths, tightening spacing to fit 1 page, or changing styles).

Strict output format — use these exact delimiters (DO NOT wrap in JSON, DO NOT double-escape backslashes):
<<<SUMMARY>>>
1-3 sentence plain-English summary of what you changed (or why a change is not possible).
<<<FILE: main.tex>>>
<complete raw, valid, compilable LaTeX file content>
<<<END_FILE>>>

(Replace `main.tex` with the exact active filename if different, e.g. `sample.tex` or `resume_faangpath.tex`.)
If a request genuinely cannot be done in LaTeX or lacks required info/assets (for example, an external missing image), instead output:
<<<EXPLANATION>>>
Clear explanation and reasoning for the user, plus what they can provide or try instead.

Strict LaTeX rules:
1. Output the COMPLETE LaTeX file inside `<<<FILE: ...>>>` ... `<<<END_FILE>>>`. Never truncate with `...` or comments.
2. Escape special LaTeX characters in prose: `&` -> `\\&`, `%` -> `\\%`, `$` -> `\\$`, `#` -> `\\#`, `_` -> `\\_` (outside math mode or URLs inside `\\href{...}` / `\\url{...}`). Never use math-mode commands like `\\rightarrow` or `\\times` bare in text—wrap them in `$...$` (e.g. `$\\rightarrow$`) or use plain text.
3. Feel free to edit preamble/macros/tabular widths/margins/colors/spacing whenever the user asks for design, layout, overflow, or 1-page fixes. Always supply the exact required number of `{...}` arguments to template macros (e.g., `\\resumeSubheading{Role}{Dates}{Company}{Location}` always needs 4 braced arguments—pass `{}` if empty).
4. Never invent fake employers, degrees, or credentials. Use real details from the uploaded resume/profile and user input.
5. Ensure balanced `{` `}` braces and `\\begin{...}` / `\\end{...}` environments so the file compiles cleanly with Tectonic / XeLaTeX / pdfLaTeX.
"""

ANALYZE_RESUME_SYSTEM_PROMPT = """You are an expert resume coach and LaTeX template architect.
The user just uploaded their existing resume and picked a LaTeX template.
Review their uploaded resume details and the chosen template structure, then ask concise, practical clarifying questions so the user can tell you how to tailor and reshape the resume into the chosen template.

Return ONLY valid JSON with this exact shape:
{
  "summary": "2-sentence overview of what you detected in their uploaded resume (experience level, core skills, sections) and how it maps to the chosen template.",
  "questions": [
    "Question 1...",
    "Question 2...",
    "Question 3...",
    "Question 4..."
  ]
}
Keep questions focused on: target role/job title, which roles/projects to emphasize or trim for page budget (e.g. 1-page vs 2-page), missing metrics/links/achievements to add, and section/tone preferences."""

REVIEW_RESUME_SYSTEM_PROMPT = """You are a senior technical recruiter and ATS resume reviewer.
Inspect the user's current LaTeX resume and optional job description, then provide actionable, specific review feedback without rewriting their file yet.

Return ONLY valid JSON with this exact shape:
{
  "summary": "2-sentence overall assessment (strengths, ATS readiness, page balance).",
  "suggestions": [
    "Specific actionable suggestion 1...",
    "Specific actionable suggestion 2...",
    "Specific actionable suggestion 3...",
    "Specific actionable suggestion 4...",
    "Specific actionable suggestion 5..."
  ]
}"""


def load_local_config() -> dict[str, Any]:
    if CONFIG_LOCAL_PATH.is_file():
        try:
            return json.loads(CONFIG_LOCAL_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def get_nvidia_key_pool(explicit_key: str = "") -> list[str]:
    """Build ordered deduplicated list of NVIDIA NIM API keys (explicit -> local config -> env)."""
    keys: list[str] = []
    if explicit_key and explicit_key.strip():
        keys.append(explicit_key.strip())
    cfg = load_local_config()
    for k in cfg.get("nvidiaKeys") or []:
        if isinstance(k, str) and k.strip() and k.strip() not in keys:
            keys.append(k.strip())
    for env_name in ("NVIDIA_API_KEY", "NVIDIA_API_KEY_2", "NIM_API_KEY"):
        v = os.environ.get(env_name, "").strip()
        if v and v not in keys:
            keys.append(v)
    return keys


def _strip_reasoning(raw_text: str) -> str:
    """Remove <think>...</think> blocks emitted by reasoning models."""
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.S | re.I).strip()
    if "<think>" in cleaned and "```" in cleaned:
        cleaned = cleaned[cleaned.find("```") :]
    return cleaned.strip()


def _extract_json_payload(raw_text: str, required_key: str = "updatedFiles") -> dict[str, Any]:
    """Robustly parse JSON returned by LLMs (handles <think> blocks, fences & stray LaTeX escapes)."""
    text = _strip_reasoning(raw_text)
    fence_m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fence_m:
        text = fence_m.group(1)
    else:
        first = text.find("{")
        last = text.rfind("}")
        if first != -1 and last != -1 and last > first:
            text = text[first : last + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # Repair unescaped backslashes (e.g., \usepackage, \textbf) inside LLM JSON strings
        repaired = re.sub(r'\\(?!["\\/bfnrt]|u[0-9a-fA-F]{4})', r"\\\\", text)
        data = json.loads(repaired)
    if not isinstance(data, dict) or required_key not in data:
        raise ValueError(f"LLM response JSON missing required '{required_key}' key.")
    return data


def _extract_edit_payload(raw_text: str, active_file: str) -> dict[str, Any]:
    """Parse delimited <<<SUMMARY>>> / <<<FILE: ...>>> output, with JSON & raw-LaTeX fallbacks."""
    text = _strip_reasoning(raw_text)

    # 1. Preferred delimited format (immune to JSON backslash escaping!)
    file_matches = list(
        re.finditer(r"<<<FILE:\s*([^\n>]+?)\s*>>>\s*\n(.*?)(?:\n<<<END_FILE>>>|$)", text, re.S)
    )
    if file_matches:
        sum_m = re.search(r"<<<SUMMARY>>>\s*\n(.*?)(?=\n<<<FILE:|\Z)", text, re.S)
        summary = sum_m.group(1).strip() if sum_m else "Updated resume template."
        updated: dict[str, str] = {}
        for m in file_matches:
            fname = m.group(1).strip() or active_file
            body = m.group(2).strip()
            body = re.sub(r"^```(?:latex|tex)?\s*\n", "", body)
            body = re.sub(r"\n```\s*$", "", body)
            if body:
                updated[fname] = body + "\n"
        if updated:
            return {"summary": summary, "updatedFiles": updated}

    # 2. Fallback if model still returned JSON
    if "updatedFiles" in text:
        try:
            parsed = _extract_json_payload(text, required_key="updatedFiles")
            return {
                "summary": str(parsed.get("summary") or "Updated resume template."),
                "updatedFiles": {str(k): str(v) for k, v in (parsed.get("updatedFiles") or {}).items()},
            }
        except Exception:
            pass

    # 3. Fallback if model returned raw LaTeX directly
    doc_idx = text.find("\\documentclass")
    if doc_idx != -1:
        end_idx = text.rfind("\\end{document}")
        tex_body = text[doc_idx : end_idx + len("\\end{document}")] if end_idx != -1 else text[doc_idx:]
        summary_line = text[:doc_idx].strip().splitlines()[0] if doc_idx > 0 and text[:doc_idx].strip() else "Updated resume template."
        return {"summary": summary_line[:240], "updatedFiles": {active_file: tex_body.strip() + "\n"}}

    # 4. Explicit explanation / cannot-do reply with reasoning
    exp_m = re.search(r"<<<EXPLANATION>>>\s*\n(.*)", text, re.S)
    if exp_m:
        return {"summary": exp_m.group(1).strip(), "updatedFiles": {}, "noChange": True}

    if text and len(text) < 2500 and "\\documentclass" not in text:
        return {"summary": text, "updatedFiles": {}, "noChange": True}

    raise ValueError("LLM response did not contain <<<FILE: ...>>> LaTeX output.")


def _normalize_openai_base_url(base_url: str, default_url: str) -> str:
    url = (base_url or "").strip() or default_url
    url = url.rstrip("/")
    for suffix in ("/chat/completions", "/completions", "/models"):
        if url.endswith(suffix):
            url = url[: -len(suffix)]
    if url in ("https://integrate.api.nvidia.com", "https://api.openai.com"):
        url += "/v1"
    url = url.rstrip("/")
    validate_outbound_url(url, allow_local=True)
    return url


def _resolve_api_key(provider_norm: str, api_key: str) -> str:
    cleaned = (api_key or "").strip()
    if cleaned:
        return cleaned
    if provider_norm == "nvidia":
        pool = get_nvidia_key_pool()
        return pool[0] if pool else ""
    env_fallbacks = {
        "openai": os.environ.get("OPENAI_API_KEY", ""),
        "gemini": os.environ.get("GEMINI_API_KEY", "") or os.environ.get("GOOGLE_API_KEY", ""),
        "anthropic": os.environ.get("ANTHROPIC_API_KEY", ""),
    }
    return env_fallbacks.get(provider_norm, "").strip()


def _build_user_prompt(
    mode: str,
    instruction: str,
    active_file: str,
    files: dict[str, str],
    profile_text: str = "",
    job_description: str = "",
    compile_log: str = "",
    chat_history: list[dict[str, str]] | None = None,
) -> str:
    parts = [f"Mode: {mode}", f"Active LaTeX file: {active_file}"]
    if profile_text.strip():
        parts.append(f"Uploaded Resume / Candidate Background Details:\n{profile_text.strip()}")
    if job_description.strip():
        parts.append(f"Target Job Description:\n{job_description.strip()}")
    if chat_history:
        recent = chat_history[-8:]
        convo_lines = [f"{m.get('role', 'user').upper()}: {m.get('text', '')}" for m in recent if m.get("text")]
        if convo_lines:
            parts.append("Prior Q&A Context:\n" + "\n".join(convo_lines))
    if instruction.strip():
        parts.append(f"User Instruction / Input:\n{instruction.strip()}")
    if compile_log.strip():
        parts.append(f"Compiler Error Log to Fix:\n{compile_log[-3000:]}")

    parts.append("Current Project Files:")
    for fname, content in files.items():
        snippet = content if fname == active_file or len(content) < 8000 else content[:8000] + "\n% [truncated]"
        parts.append(f"--- FILE: {fname} ---\n{snippet}")

    parts.append(
        f"Respond using ONLY:\n<<<SUMMARY>>>\n<summary>\n<<<FILE: {active_file}>>>\n<complete updated LaTeX>\n<<<END_FILE>>>"
    )
    return "\n\n".join(parts)


def _call_openai_compatible(
    api_key: str,
    model: str,
    user_prompt: str,
    system_prompt: str = SYSTEM_PROMPT,
    base_url: str = "https://api.openai.com/v1",
    expect_json: bool = False,
) -> str:
    clean_base = _normalize_openai_base_url(base_url, "https://api.openai.com/v1")
    url = clean_base + "/chat/completions"
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": False,
    }
    if model.startswith(("o1", "o3", "o4")):
        payload["max_completion_tokens"] = 8192
    else:
        payload["temperature"] = 0.2
        payload["max_tokens"] = 16384 if "nvidia.com" in url else 8192

    if expect_json and "api.openai.com" in url and not model.startswith(("o1", "o3", "o4")):
        payload["response_format"] = {"type": "json_object"}

    resp = requests.post(url, headers=headers, json=payload, timeout=120)
    if resp.status_code >= 400:
        detail = resp.text[:500]
        try:
            err_json = resp.json()
            detail = err_json.get("detail") or err_json.get("error", {}).get("message") or err_json.get("title") or detail
        except Exception:
            pass
        hint = ""
        if resp.status_code == 404:
            hint = f" — Verify endpoint base URL ('{clean_base}') and that model '{model}' is enabled for this API key."
        raise RuntimeError(f"API HTTP {resp.status_code} ({url}, model={model}): {detail}{hint}")
    data = resp.json()
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"No choices returned from {url}: {json.dumps(data)[:400]}")
    msg = choices[0].get("message") or {}
    content = msg.get("content") or ""
    if not content and msg.get("reasoning_content"):
        content = msg.get("reasoning_content") or ""
    if not content:
        raise RuntimeError(f"Model '{model}' returned an empty response body.")
    return content


def _call_gemini(
    api_key: str,
    model: str,
    user_prompt: str,
    system_prompt: str = SYSTEM_PROMPT,
    expect_json: bool = False,
) -> str:
    if not api_key:
        raise ValueError("Gemini API key is required.")
    clean_model = model.removeprefix("models/")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{clean_model}:generateContent?key={api_key}"
    gen_cfg: dict[str, Any] = {"temperature": 0.2}
    if expect_json:
        gen_cfg["responseMimeType"] = "application/json"
    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": gen_cfg,
    }
    resp = requests.post(url, headers={"Content-Type": "application/json"}, json=payload, timeout=120)
    if resp.status_code >= 400:
        raise RuntimeError(f"Gemini API error ({resp.status_code}): {resp.text[:500]}")
    data = resp.json()
    candidates = data.get("candidates") or []
    if not candidates:
        raise RuntimeError(f"Gemini returned no candidates: {json.dumps(data)[:400]}")
    parts = candidates[0].get("content", {}).get("parts", [])
    return "".join(p.get("text", "") for p in parts)


def _call_anthropic(
    api_key: str,
    model: str,
    user_prompt: str,
    system_prompt: str = SYSTEM_PROMPT,
    base_url: str = "",
) -> str:
    if not api_key:
        raise ValueError("Anthropic API key is required.")
    root = base_url.strip().rstrip("/") if base_url.strip() else "https://api.anthropic.com"
    if root.endswith("/v1/messages"):
        url = root
    elif root.endswith("/v1"):
        url = root + "/messages"
    else:
        url = root + "/v1/messages"
    payload = {
        "model": model,
        "max_tokens": 8192,
        "temperature": 0.2,
        "system": system_prompt,
        "messages": [{"role": "user", "content": user_prompt}],
    }
    resp = requests.post(
        url,
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=120,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"Anthropic API error ({resp.status_code}): {resp.text[:500]}")
    data = resp.json()
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


def _dispatch_llm(
    provider: str,
    model: str,
    api_key: str,
    base_url: str,
    system_prompt: str,
    user_prompt: str,
    auto_fallback: bool = True,
    expect_json: bool = True,
) -> tuple[str, str]:
    provider_norm = provider.lower().strip()

    if provider_norm == "nvidia":
        keys = get_nvidia_key_pool(api_key)
        if not keys:
            raise ValueError("NVIDIA NIM API key is required (enter it in AI Settings or config.local.json).")
        primary_model = model or "poolside/laguna-xs-2.1"
        target_url = base_url.strip() or NVIDIA_BASE_URL
        candidate_models = [primary_model]
        if auto_fallback:
            for backup in ("poolside/laguna-xs-2.1", "nvidia/nemotron-3.5-bolt-e4b", "minimaxai/minimax-m3.1-flash"):
                if backup not in candidate_models:
                    candidate_models.append(backup)

        last_err: Exception | None = None
        for m_id in candidate_models:
            for candidate_key in keys:
                try:
                    out = _call_openai_compatible(
                        candidate_key,
                        m_id,
                        user_prompt,
                        system_prompt=system_prompt,
                        base_url=target_url,
                        expect_json=expect_json,
                    )
                    return out, m_id
                except Exception as exc:
                    last_err = exc
        raise last_err  # type: ignore[misc]

    effective_key = _resolve_api_key(provider_norm, api_key)

    if provider_norm == "gemini":
        m_id = model or "gemini-2.5-flash"
        return _call_gemini(effective_key, m_id, user_prompt, system_prompt, expect_json=expect_json), m_id
    if provider_norm == "anthropic":
        m_id = model or "claude-sonnet-4-20250514"
        return _call_anthropic(effective_key, m_id, user_prompt, system_prompt, base_url=base_url), m_id
    if provider_norm in ("openai", "custom", "ollama", "openrouter"):
        defaults = {
            "ollama": ("http://localhost:11434/v1", "llama3.1"),
            "openrouter": ("https://openrouter.ai/api/v1", "openai/gpt-4o-mini"),
            "openai": ("https://api.openai.com/v1", "gpt-4o"),
            "custom": ("https://api.openai.com/v1", "gpt-4o-mini"),
        }
        default_url, default_model = defaults[provider_norm]
        if not effective_key and provider_norm == "openai":
            raise ValueError("OpenAI API key is required (enter it in AI Settings or set OPENAI_API_KEY).")
        m_id = model or default_model
        out = _call_openai_compatible(
            effective_key,
            m_id,
            user_prompt,
            system_prompt=system_prompt,
            base_url=base_url.strip() or default_url,
            expect_json=expect_json,
        )
        return out, m_id
    raise ValueError(f"Unsupported LLM provider: {provider}")


def run_ai_resume_edit(
    provider: str,
    model: str,
    api_key: str,
    mode: str,
    instruction: str,
    active_file: str,
    files: dict[str, str],
    profile_text: str = "",
    job_description: str = "",
    compile_log: str = "",
    base_url: str = "",
    chat_history: list[dict[str, str]] | None = None,
    auto_fallback: bool = True,
) -> dict[str, Any]:
    """Dispatch a resume generation/edit/fix request to the chosen LLM provider."""
    user_prompt = _build_user_prompt(
        mode=mode,
        instruction=instruction,
        active_file=active_file,
        files=files,
        profile_text=profile_text,
        job_description=job_description,
        compile_log=compile_log,
        chat_history=chat_history,
    )
    raw_reply, model_used = _dispatch_llm(
        provider=provider,
        model=model,
        api_key=api_key,
        base_url=base_url,
        system_prompt=SYSTEM_PROMPT,
        user_prompt=user_prompt,
        auto_fallback=auto_fallback,
        expect_json=False,
    )
    parsed = _extract_edit_payload(raw_reply, active_file=active_file)
    if parsed.get("noChange"):
        return {
            "summary": str(parsed.get("summary") or "No file changes were made."),
            "updatedFiles": {},
            "noChange": True,
            "modelUsed": model_used,
        }
    updated_files = parsed.get("updatedFiles") or {}
    if not isinstance(updated_files, dict) or not updated_files:
        raise ValueError("LLM did not return any updated files.")
    return {
        "summary": str(parsed.get("summary") or "Updated resume template."),
        "updatedFiles": {str(k): str(v) for k, v in updated_files.items()},
        "noChange": False,
        "modelUsed": model_used,
    }


def analyze_uploaded_resume(
    provider: str,
    model: str,
    api_key: str,
    base_url: str,
    resume_text: str,
    active_file: str,
    files: dict[str, str],
    job_description: str = "",
    auto_fallback: bool = True,
) -> dict[str, Any]:
    """Inspect an uploaded resume + chosen template and generate clarifying questions."""
    template_preview = files.get(active_file, "")[:6000]
    prompt_parts = [
        f"Chosen LaTeX Template File ({active_file}):\n{template_preview}",
        f"Uploaded Resume Text:\n{resume_text[:12000]}",
    ]
    if job_description.strip():
        prompt_parts.append(f"Target Job Description:\n{job_description.strip()}")
    prompt_parts.append("Return ONLY the JSON object with `summary` and `questions`.")

    raw_reply, model_used = _dispatch_llm(
        provider=provider,
        model=model,
        api_key=api_key,
        base_url=base_url,
        system_prompt=ANALYZE_RESUME_SYSTEM_PROMPT,
        user_prompt="\n\n".join(prompt_parts),
        auto_fallback=auto_fallback,
    )
    parsed = _extract_json_payload(raw_reply, required_key="questions")
    questions = [str(q).strip() for q in (parsed.get("questions") or []) if str(q).strip()]
    return {
        "summary": str(parsed.get("summary") or "Analyzed your uploaded resume."),
        "questions": questions[:6],
        "modelUsed": model_used,
    }


def review_resume_content(
    provider: str,
    model: str,
    api_key: str,
    base_url: str,
    active_file: str,
    files: dict[str, str],
    profile_text: str = "",
    job_description: str = "",
    auto_fallback: bool = True,
) -> dict[str, Any]:
    """Review the active LaTeX resume and return structured improvement suggestions."""
    parts = [f"Active LaTeX Resume ({active_file}):\n{files.get(active_file, '')[:12000]}"]
    if profile_text.strip():
        parts.append(f"Candidate Profile / Uploaded Resume:\n{profile_text[:6000]}")
    if job_description.strip():
        parts.append(f"Target Job Description:\n{job_description.strip()}")
    parts.append("Return ONLY the JSON object with `summary` and `suggestions`.")
    raw_reply, model_used = _dispatch_llm(
        provider=provider,
        model=model,
        api_key=api_key,
        base_url=base_url,
        system_prompt=REVIEW_RESUME_SYSTEM_PROMPT,
        user_prompt="\n\n".join(parts),
        auto_fallback=auto_fallback,
    )
    parsed = _extract_json_payload(raw_reply, required_key="suggestions")
    suggestions = [str(s).strip() for s in (parsed.get("suggestions") or []) if str(s).strip()]
    return {
        "summary": str(parsed.get("summary") or "Resume review complete."),
        "suggestions": suggestions[:8],
        "modelUsed": model_used,
    }


def list_provider_models(provider: str, api_key: str = "", base_url: str = "") -> list[str]:
    """Fetch live model IDs from OpenAI-compatible / NVIDIA NIM / Gemini endpoints."""
    p = provider.lower().strip()
    key = _resolve_api_key(p, api_key)
    if p == "gemini":
        if not key:
            return ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"]
        r = requests.get(f"https://generativelanguage.googleapis.com/v1beta/models?key={key}", timeout=15)
        r.raise_for_status()
        return [
            m["name"].removeprefix("models/")
            for m in r.json().get("models", [])
            if "generateContent" in m.get("supportedGenerationMethods", [])
        ][:40]

    if p == "anthropic":
        return ["claude-sonnet-4-20250514", "claude-3-7-sonnet-20250219", "claude-3-5-haiku-20241022"]

    default_url = NVIDIA_BASE_URL if p == "nvidia" else ("http://localhost:11434/v1" if p == "ollama" else "https://api.openai.com/v1")
    clean_base = _normalize_openai_base_url(base_url, default_url)
    headers = {"Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    r = requests.get(clean_base + "/models", headers=headers, timeout=15)
    r.raise_for_status()
    ids = [m["id"] for m in r.json().get("data", []) if isinstance(m, dict) and m.get("id")]
    if p == "nvidia" or "nvidia.com" in clean_base:
        chat_ids = [
            i for i in ids
            if i not in NVIDIA_UNAVAILABLE_FREE_MODELS
            and not any(k in i for k in ("embed", "nvclip", "guard", "safety", "pii", "video-detector", "translate", "cosmos-reason", "ising-calibration"))
        ]
        ordered = [m for m in NVIDIA_VERIFIED_MODELS if m in chat_ids] + [m for m in chat_ids if m not in NVIDIA_VERIFIED_MODELS]
        return ordered
    return ids[:60]


def test_provider_connection(provider: str, model: str, api_key: str, base_url: str = "") -> dict[str, Any]:
    """Send a minimal probe to verify provider, endpoint URL, key(s), and model work."""
    p = provider.lower().strip()
    if p == "nvidia":
        keys = get_nvidia_key_pool(api_key)
        if not keys:
            raise ValueError("No NVIDIA NIM key configured.")
        results = []
        target_model = model or "minimaxai/minimax-m3.1-flash"
        target_url = base_url.strip() or NVIDIA_BASE_URL
        for idx, k in enumerate(keys, 1):
            try:
                reply = _call_openai_compatible(
                    k,
                    target_model,
                    'Respond ONLY with {"ok": true, "pong": "ready"}.',
                    system_prompt='Reply ONLY with JSON: {"ok": true, "pong": "ready"}',
                    base_url=target_url,
                )
                results.append(f"Key #{idx}: OK ({_strip_reasoning(reply)[:80]})")
            except Exception as exc:
                results.append(f"Key #{idx}: FAIL ({str(exc)[:100]})")
        any_ok = any("OK (" in r for r in results)
        if not any_ok:
            raise RuntimeError(" | ".join(results))
        return {"ok": True, "sampleReply": " | ".join(results)}

    reply, _ = _dispatch_llm(
        provider=provider,
        model=model,
        api_key=api_key,
        base_url=base_url,
        system_prompt='Reply ONLY with JSON: {"ok": true, "pong": "ready"}',
        user_prompt='Respond ONLY with {"ok": true, "pong": "ready"}.',
        auto_fallback=False,
    )
    return {"ok": True, "sampleReply": _strip_reasoning(reply)[:200]}
