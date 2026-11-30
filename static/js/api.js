/** API client, toast notifications, and shared frontend state store. */

export const DEFAULT_MODELS = {
  nvidia: "poolside/laguna-xs-2.1",
  gemini: "gemini-2.5-flash",
  openai: "gpt-4o",
  anthropic: "claude-sonnet-4-20250514",
  ollama: "llama3.1",
  custom: "gpt-4o-mini",
};

export const RECOMMENDED_NVIDIA_MODELS = [
  "poolside/laguna-xs-2.1",
  "nvidia/nemotron-3.5-bolt-e4b",
  "minimaxai/minimax-m3.1-flash",
  "nvidia/nemotron-3-ultra-550b-a55b",
  "stepfun-ai/step-5-preview",
  "mistralai/mistral-large-4-1t-a52b",
  "nvidia/nemotron-3.5-super-vl-120b-a12b",
];

export const DEFAULT_BASE_URLS = {
  nvidia: "https://integrate.api.nvidia.com/v1",
  openai: "https://api.openai.com/v1",
  ollama: "http://localhost:11434/v1",
  anthropic: "",
  custom: "",
  gemini: "",
};

export const PROVIDER_LABELS = {
  nvidia: "NVIDIA NIM",
  gemini: "Gemini",
  openai: "ChatGPT",
  anthropic: "Claude",
  ollama: "Ollama",
  custom: "Custom",
};

const storedLlm = JSON.parse(localStorage.getItem("resume_studio_llm") || "null");
export const state = {
  projects: [],
  templates: [],
  project: null,
  activeFile: null,
  openTabs: [],
  dirty: false,
  lastCompileLog: "",
  uploadedResume: null,
  chatHistory: [],
  envKeys: {},
  fetchedModels: {},
  user: null,
  googleClientId: "",
  editorViewMode: "preview",
  llm: storedLlm || {
    provider: "nvidia",
    model: DEFAULT_MODELS.nvidia,
    apiKey: "",
    baseUrl: DEFAULT_BASE_URLS.nvidia,
    autoFallback: true,
  },
};

export const $ = (id) => document.getElementById(id);

export function toast(message, kind = "info") {
  const rack = $("toastRack");
  if (!rack) return;
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = message;
  rack.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

export async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const raw = await res.text();
  if (!raw || !raw.trim()) {
    throw new Error(`Empty response from server (HTTP ${res.status}). If compiling a heavy template on Render Free, retry in a moment or refresh.`);
  }
  let data;
  try {
    data = JSON.parse(raw);
  } catch {
    throw new Error(`Unexpected server response (HTTP ${res.status}). The server may have restarted or timed out—please refresh or retry.`);
  }
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

export function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}
