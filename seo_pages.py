"""Server-side rendered SEO pages, JSON-LD structured data, dynamic sitemap.xml, and robots.txt for rfolio."""

from __future__ import annotations

import html
import json
import os
from datetime import datetime, timezone
from typing import Any

from i18n import build_hreflang_links
from seo_data import (
    BLOG_POSTS,
    BRAND_NAME,
    BRAND_POSITIONING,
    CATEGORY_PAGES,
    KEYWORD_MAP,
    TEMPLATE_ENRICHMENT,
)

TINTS = ("blush", "sage", "lavender")


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def get_base_url(headers: Any) -> str:
    env_base = os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if env_base:
        return env_base
    host = (headers.get("X-Forwarded-Host") or headers.get("Host") or "localhost:8765").split(",")[0].strip()
    proto = (headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower() or ("https" if (".run.app" in host or ".onrender.com" in host) else "http")
    return f"{proto}://{host}"


def _jsonld_script(data: Any) -> str:
    return f'<script type="application/ld+json">{json.dumps(data, ensure_ascii=False)}</script>'


def _org_and_site_schema(base_url: str) -> list[dict[str, Any]]:
    return [
        {
            "@context": "https://schema.org",
            "@type": "Organization",
            "name": BRAND_NAME,
            "url": base_url,
        },
        {
            "@context": "https://schema.org",
            "@type": "WebSite",
            "name": f"{BRAND_NAME} — Free AI Resume Builder & Editor",
            "url": base_url,
            "potentialAction": {
                "@type": "SearchAction",
                "target": f"{base_url}/resume-templates?q={{search_term_string}}",
                "query-input": "required name=search_term_string",
            },
        },
    ]


def _software_app_schema(base_url: str) -> dict[str, Any]:
    return {
        "@context": "https://schema.org",
        "@type": "SoftwareApplication",
        "name": f"{BRAND_NAME} AI Resume Studio",
        "applicationCategory": "BusinessApplication",
        "operatingSystem": "Web",
        "isAccessibleForFree": True,
        "url": base_url,
        "description": "Free AI LaTeX resume builder and editor. Upload existing PDF/DOCX resumes, edit with AI, explore templates, and export PDF.",
    }


def _breadcrumb_schema(base_url: str, crumbs: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": idx,
                "name": name,
                "item": f"{base_url}{path}",
            }
            for idx, (name, path) in enumerate(crumbs, 1)
        ],
    }


def _head_analytics_and_verification() -> str:
    tags: list[str] = []
    gsc = os.environ.get("GSC_VERIFICATION_TOKEN", "").strip()
    bing = os.environ.get("BING_VERIFICATION_TOKEN", "").strip()
    ga4 = os.environ.get("GA4_MEASUREMENT_ID", "").strip()
    if gsc:
        tags.append(f'<meta name="google-site-verification" content="{_esc(gsc)}" />')
    if bing:
        tags.append(f'<meta name="msvalidate.01" content="{_esc(bing)}" />')
    if ga4:
        tags.append(
            f'<script async src="https://www.googletagmanager.com/gtag/js?id={_esc(ga4)}"></script>'
            f'<script>window.dataLayer=window.dataLayer||[];function gtag(){{dataLayer.push(arguments);}}'
            f'gtag("js",new Date());gtag("config","{_esc(ga4)}",{{"anonymize_ip":true}});</script>'
        )
    return "\n  ".join(tags)


def _render_layout(
    base_url: str,
    canonical_path: str,
    title: str,
    description: str,
    body_html: str,
    schemas: list[dict[str, Any]] | None = None,
    og_type: str = "website",
    extra_scripts: str = "",
) -> str:
    canonical = f"{base_url}{canonical_path}"
    hreflang_tags = build_hreflang_links(base_url, canonical_path)
    all_schemas = _org_and_site_schema(base_url) + (schemas or [])
    schema_html = "\n  ".join(_jsonld_script(s) for s in all_schemas)
    verify_tags = _head_analytics_and_verification()

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{_esc(title)}</title>
  <meta name="description" content="{_esc(description)}" />
  <meta name="robots" content="index, follow" />
  <link rel="canonical" href="{_esc(canonical)}" />
  {hreflang_tags}
  <meta property="og:type" content="{_esc(og_type)}" />
  <meta property="og:site_name" content="{BRAND_NAME}" />
  <meta property="og:title" content="{_esc(title)}" />
  <meta property="og:description" content="{_esc(description)}" />
  <meta property="og:url" content="{_esc(canonical)}" />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:title" content="{_esc(title)}" />
  <meta name="twitter:description" content="{_esc(description)}" />
  {verify_tags}
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Instrument+Serif:ital@0;1&family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet" />
  <link rel="stylesheet" href="/seo.css" />
  {schema_html}
</head>
<body>
  <header class="seo-nav">
    <div class="seo-nav-inner">
      <a href="/" class="brand" aria-label="rfolio Home">
        <span class="brand-sq">R</span>
        <span class="brand-name">rfolio</span>
      </a>
      <nav class="nav-links" aria-label="Primary navigation">
        <a href="/ai-resume-editor">AI Editor</a>
        <a href="/resume-templates">Templates</a>
        <a href="/ai-resume-tailoring">Tailoring</a>
        <a href="/ats-resume-builder">ATS Builder</a>
        <a href="/blog">Blog</a>
      </nav>
      <div class="nav-ctas">
        <a href="/studio?action=upload" class="btn btn-outline btn-sm" data-track-cta="nav_upload">Upload Resume</a>
        <a href="/studio" class="btn btn-terra btn-sm" data-track-cta="nav_studio">Open Studio →</a>
      </div>
    </div>
  </header>

  <main>
    {body_html}
  </main>

  <section class="terra-banner">
    <div class="container terra-flex">
      <div>
        <span class="eyebrow light">FREE TO USE · {BRAND_POSITIONING.upper()}</span>
        <h2 class="sec-h2 light">Ready to refine your resume?</h2>
      </div>
      <div style="display:flex; gap:10px; flex-wrap:wrap;">
        <a href="/studio?action=upload" class="btn btn-white" data-track-cta="footer_upload">Upload Existing Resume →</a>
        <a href="/resume-templates" class="btn btn-ink" data-track-cta="footer_templates">Browse Templates</a>
      </div>
    </div>
  </section>

  <footer class="seo-footer">
    <div class="container footer-grid">
      <div>
        <a href="/" class="brand"><span class="brand-sq">R</span><span class="brand-name">rfolio</span></a>
        <p class="meta-note" style="margin-top:10px; max-width:260px;">Free AI Resume Builder &amp; LaTeX Editor. {BRAND_POSITIONING}</p>
      </div>
      <div class="footer-col">
        <h4>Product</h4>
        <a href="/ai-resume-editor">AI Resume Editor</a>
        <a href="/ai-resume-tailoring">Job Description Tailoring</a>
        <a href="/ats-resume-builder">ATS Resume Builder</a>
        <a href="/resume-templates">700+ Resume Templates</a>
        <a href="/studio">Open Live Studio</a>
      </div>
      <div class="footer-col">
        <h4>Templates by Role</h4>
        <a href="/resume-templates/software-engineer">Software Engineer</a>
        <a href="/resume-templates/data-scientist">Data Scientist</a>
        <a href="/resume-templates/product-manager">Product Manager</a>
        <a href="/resume-templates/freshers">Freshers</a>
        <a href="/resume-templates/students">Students</a>
      </div>
      <div class="footer-col">
        <h4>Resources &amp; Trust</h4>
        <a href="/resume-examples">Resume Examples</a>
        <a href="/resume-guides">Resume Guides</a>
        <a href="/blog">Blog</a>
        <a href="/privacy">Privacy &amp; Data Ownership</a>
        <a href="/about">About rfolio</a>
      </div>
    </div>
    <div class="footer-bottom">
      <span>rfolio — Free AI Resume Builder &amp; Editor</span>
      <span>English (Default)</span>
    </div>
  </footer>

  <div id="rfolioConsentBar" class="consent-bar" role="dialog" aria-label="Analytics consent">
    <span>Allow anonymous page &amp; CTA metrics? We never track resume content or personal data.</span>
    <div style="display:flex; gap:6px;">
      <button id="btnConsentDecline" class="btn btn-outline btn-sm" type="button">No thanks</button>
      <button id="btnConsentAccept" class="btn btn-sage btn-sm" type="button">Allow</button>
    </div>
  </div>
  <script src="/js/thumbs.js" defer></script>
  <script src="/js/analytics.js" defer></script>
  {extra_scripts}
</body>
</html>"""


def _template_url(slug: str) -> str:
    enrich = TEMPLATE_ENRICHMENT.get(slug, {})
    cat_slug = enrich.get("categorySlug", "software-engineer")
    return f"/resume-templates/{cat_slug}/{slug}"


def _render_template_cards(templates: list[dict[str, Any]]) -> str:
    cards: list[str] = []
    for idx, t in enumerate(templates):
        slug = t["slug"]
        tint = TINTS[idx % len(TINTS)]
        enrich = TEMPLATE_ENRICHMENT.get(slug, {})
        ats_badge = '<span class="badge ats">ATS-Friendly</span>' if t.get("atsFriendly") else '<span class="badge">Two-Column</span>'
        cat_label = _esc(enrich.get("categoryLabel") or t.get("category") or "Resume")
        detail_url = _template_url(slug)
        cards.append(f"""
        <article class="tpl-card">
          <div class="tpl-thumb {tint}">
            <canvas class="tpl-pdf-canvas" data-pdf="/api/templates/{_esc(slug)}/pdf" role="img" aria-label="{_esc(t['name'])} LaTeX resume template preview"></canvas>
          </div>
          <div class="tpl-body">
            <div class="badge-row">
              <span class="badge">{cat_label}</span>
              {ats_badge}
            </div>
            <h3><a href="{detail_url}" style="color:inherit;">{_esc(t['name'])}</a></h3>
            <p>{_esc(t.get('description') or enrich.get('seoDescription') or '')}</p>
            <div style="display:flex; gap:8px; margin-top:auto; padding-top:8px;">
              <a href="{detail_url}" class="btn btn-outline btn-sm">Details</a>
              <a href="/studio?template={_esc(slug)}" class="btn btn-ink btn-sm" style="flex:1;" data-track-cta="tpl_use_{_esc(slug)}">Use Template →</a>
            </div>
          </div>
        </article>""")
    return "\n".join(cards)


def _breadcrumbs_html(crumbs: list[tuple[str, str]]) -> str:
    parts = [f'<a href="{p}">{_esc(n)}</a>' if i < len(crumbs) - 1 else f"<span>{_esc(n)}</span>" for i, (n, p) in enumerate(crumbs)]
    return f'<nav class="breadcrumbs" aria-label="Breadcrumb">{" / ".join(parts)}</nav>'


def render_homepage(base_url: str, templates: list[dict[str, Any]]) -> str:
    tpl_cards = _render_template_cards(templates[:3])
    body = f"""
    <!-- 1. HERO + 2. UPLOAD EXISTING RESUME CTA -->
    <section class="hero">
      <div class="container hero-grid">
        <div>
          <span class="eyebrow">FREE AI RESUME BUILDER · YOUR RESUME. YOUR RULES. POWERED BY AI.</span>
          <h1 class="hero-h1">Free AI Resume Builder – Create, Edit &amp; Improve Your Resume</h1>
          <p class="lead">Upload your existing PDF, DOCX, TXT, or LaTeX resume, tell AI what you want to change, explore 700+ templates, and export a crisp, compiled PDF.</p>
          <div class="cta-row">
            <a href="/studio?action=upload" class="btn btn-terra" data-track-cta="hero_upload">Upload Existing Resume →</a>
            <a href="/studio" class="btn btn-sage" data-track-cta="hero_create_ai">Create Resume with AI</a>
            <a href="/resume-templates" class="btn btn-outline" data-track-cta="hero_templates">Explore 700+ Templates</a>
          </div>
          <p class="meta-note">Supports PDF, DOCX, TXT, MD, and .tex · Real Tectonic LaTeX PDF &amp; Overleaf ZIP export · Bring your own NVIDIA NIM, Gemini, ChatGPT, Claude, or Ollama key</p>
        </div>

        <!-- 3. AI RESUME EDITOR DEMONSTRATION -->
        <div class="hero-frame">
          <div class="paper-demo">
            <strong style="font-size:16px; letter-spacing:0.04em;">SOFTWARE ENGINEER RESUME</strong>
            <div style="font-size:11px; color:#5A574F;">Single-column LaTeX · SyncTeX enabled · Vector PDF</div>
            <div class="demo-tag">NATURAL-LANGUAGE PROMPT</div>
            <div class="prompt-pill" style="margin-bottom:10px;">"Tailor this resume to the backend engineer job description without inventing experience."</div>
            <div class="demo-tag">LIVE LATEX RESULT</div>
            <p style="margin:0;">Updated summary, reordered PostgreSQL &amp; Python bullets, verified balanced braces, and recompiled A4/Letter PDF automatically.</p>
          </div>
          <div class="float-card">
            <div>
              <strong style="display:block; font-size:13px;">Double-click PDF → Jump to LaTeX</strong>
              <span class="meta-note">SyncTeX inverse search highlights the exact source line.</span>
            </div>
            <a href="/ai-resume-editor" class="btn btn-terra btn-sm">See Editor →</a>
          </div>
        </div>
      </div>
    </section>

    <!-- 4. HOW RFOLIO WORKS (PROMINENT WORKFLOW) -->
    <section class="workflow-strip" aria-label="Primary Workflow">
      <div class="container">
        <span class="eyebrow">HOW RFOLIO WORKS</span>
        <div class="workflow-steps">
          <div class="wf-step"><span class="wf-num">01</span><strong>Upload Resume</strong><span>Drop PDF, DOCX, TXT, or .tex</span></div>
          <div class="wf-step"><span class="wf-num">02</span><strong>AI Understands Resume</strong><span>Extracts context &amp; asks Q&amp;A</span></div>
          <div class="wf-step"><span class="wf-num">03</span><strong>Ask for Changes</strong><span>Type natural-language edits</span></div>
          <div class="wf-step"><span class="wf-num">04</span><strong>Review Changes</strong><span>Inspect diff, snapshots &amp; PDF</span></div>
          <div class="wf-step"><span class="wf-num">05</span><strong>Export PDF</strong><span>Download PDF or Overleaf ZIP</span></div>
        </div>
      </div>
    </section>

    <!-- 6. AI RESUME IMPROVEMENT + 7. JOB DESCRIPTION TAILORING -->
    <section class="section">
      <div class="container">
        <span class="eyebrow">NATURAL-LANGUAGE RESUME EDITING</span>
        <h2 class="sec-h2">Improve your real experience—never fabricate it.</h2>
        <p class="lead">Tell the AI Copilot what to change in plain English while preserving your authentic employers, dates, and degrees.</p>
        <div class="grid-3">
          <div class="card sage">
            <h3>Upload &amp; Ask Q&amp;A</h3>
            <p>Upload your existing resume; rfolio extracts text with pypdf or XML parsing and asks clarifying questions about your target role and page budget.</p>
            <div class="prompt-pill">"Improve my project descriptions without inventing experience."</div>
          </div>
          <div class="card blush">
            <h3>Tailor to Job Description</h3>
            <p>Paste a job posting to surface matching keywords, reorder relevant experience bullets, and refine your professional summary.</p>
            <div class="prompt-pill">"Tailor this resume to the job description."</div>
          </div>
          <div class="card lavender">
            <h3>LaTeX Layout &amp; 1-Page Fit</h3>
            <p>Adjust margins, fix overflowing headers, rewrite bullets concisely, and recompile via Tectonic with automatic syntax-error self-healing.</p>
            <div class="prompt-pill">"Fix the formatting and make the resume one page."</div>
          </div>
        </div>
      </div>
    </section>

    <!-- 5. 700+ RESUME TEMPLATES -->
    <section class="section-alt">
      <div class="container">
        <div style="display:flex; justify-content:space-between; align-items:flex-end; gap:16px; flex-wrap:wrap; margin-bottom:24px;">
          <div>
            <span class="eyebrow">OVERLEAF-COMPATIBLE TEMPLATE LIBRARY</span>
            <h2 class="sec-h2">700+ Resume Templates Ready to Customize</h2>
            <p class="lead" style="margin-bottom:0;">Start with verified single-column LaTeX designs or search 700+ community CV templates directly inside the gallery.</p>
          </div>
          <a href="/resume-templates" class="btn btn-terra">Browse All Templates →</a>
        </div>
        <div class="grid-3">
          {tpl_cards}
        </div>
      </div>
    </section>

    <!-- 8. ATS-ORIENTED GUIDANCE + 9. CONTROL & LATEX + 10. PRIVACY -->
    <section class="dark-section">
      <div class="container grid-3">
        <div>
          <span class="eyebrow light">ATS-ORIENTED DESIGN</span>
          <h2 class="sec-h2 light">Built for clean parsing.</h2>
          <p>Single-column templates, selectable Unicode PDF text, conventional section headings, and AI keyword checks help avoid layout parser glitches.</p>
          <a href="/ats-resume-builder" class="btn btn-sage btn-sm">Explore ATS Builder →</a>
        </div>
        <div>
          <span class="eyebrow light">REVERSIBLE SNAPSHOTS &amp; LATEX</span>
          <h2 class="sec-h2 light">Every edit stays under your control.</h2>
          <p>Every AI update saves a version snapshot so you can compare, revert, adjust raw LaTeX directly, or toggle lines quickly in the editor.</p>
          <a href="/ai-resume-editor" class="btn btn-outline btn-sm">Explore AI Editor →</a>
        </div>
        <div>
          <span class="eyebrow light">PRIVACY &amp; DATA OWNERSHIP</span>
          <h2 class="sec-h2 light">Your files stay yours.</h2>
          <p>Export clean PDFs and LaTeX ZIP archives anytime, with isolated workspace storage and zero third-party ad tracking.</p>
          <a href="/privacy" class="btn btn-outline btn-sm">Read Privacy Policy →</a>
        </div>
      </div>
    </section>

    <!-- 11. FAQ -->
    <section class="section">
      <div class="container">
        <span class="eyebrow">FREQUENTLY ASKED QUESTIONS</span>
        <h2 class="sec-h2">Clear answers before you start.</h2>
        <div class="grid-2" style="margin-top:20px;">
          <div class="faq-item">
            <h3>Can I upload my existing PDF or Word resume and edit it with AI?</h3>
            <p>Yes. Upload .pdf, .docx, .txt, .md, or .tex files. rfolio extracts your text, asks clarifying questions, and populates your chosen LaTeX template.</p>
          </div>
          <div class="faq-item">
            <h3>Is rfolio really free to use and export?</h3>
            <p>Yes. There are no paywalls or watermarks on PDF or LaTeX ZIP exports in your workspace.</p>
          </div>
          <div class="faq-item">
            <h3>Which AI models can I connect?</h3>
            <p>You can use built-in or custom NVIDIA NIM, Google Gemini, OpenAI ChatGPT, Anthropic Claude, or custom OpenAI-compatible endpoints.</p>
          </div>
          <div class="faq-item">
            <h3>How is my uploaded resume handled?</h3>
            <p>Your workspace is isolated to your session and never indexed by search engines. Text is processed only to parse your file and send prompts to your selected AI model.</p>
          </div>
        </div>
      </div>
    </section>
    """
    return _render_layout(
        base_url=base_url,
        canonical_path="/",
        title="rfolio – Free AI Resume Builder & Resume Editor | 700+ Templates",
        description="Build and improve your resume with rfolio, a free AI resume builder. Upload an existing resume, edit it with AI, explore 700+ templates and export your resume.",
        body_html=body,
        schemas=[_software_app_schema(base_url)],
    )


def render_feature_page(
    base_url: str,
    path: str,
    title: str,
    description: str,
    eyebrow: str,
    h1: str,
    lead: str,
    cards: list[tuple[str, str]],
    prompts: list[str],
    cta_label: str,
    cta_href: str,
    templates: list[dict[str, Any]] | None = None,
) -> str:
    crumbs = [("Home", "/"), (h1, path)]
    card_html = "\n".join(f'<div class="card"><h3>{_esc(t)}</h3><p>{_esc(d)}</p></div>' for t, d in cards)
    prompt_html = "\n".join(f'<div class="prompt-pill">{_esc(p)}</div>' for p in prompts)
    tpl_sec = (
        f'<section class="section-alt"><div class="container"><h2 class="sec-h2">Verified Starter Templates</h2><div class="grid-3">{_render_template_cards(templates[:3])}</div></div></section>'
        if templates
        else ""
    )
    body = f"""
    <section class="hero">
      <div class="container">
        {_breadcrumbs_html(crumbs)}
        <span class="eyebrow">{_esc(eyebrow)}</span>
        <h1 class="page-h1">{_esc(h1)}</h1>
        <p class="lead">{_esc(lead)}</p>
        <div class="cta-row">
          <a href="{_esc(cta_href)}" class="btn btn-terra" data-track-cta="feature_{_esc(path)}">{_esc(cta_label)}</a>
          <a href="/resume-templates" class="btn btn-outline">Explore Templates</a>
        </div>
      </div>
    </section>
    <section class="section-alt">
      <div class="container">
        <div class="grid-3">{card_html}</div>
      </div>
    </section>
    <section class="section">
      <div class="container">
        <span class="eyebrow">EXAMPLE AI PROMPTS</span>
        <h2 class="sec-h2">Natural-language instructions that preserve your real history</h2>
        <div class="grid-2" style="margin-top:16px;">{prompt_html}</div>
      </div>
    </section>
    {tpl_sec}
    """
    return _render_layout(
        base_url=base_url,
        canonical_path=path,
        title=title,
        description=description,
        body_html=body,
        schemas=[_software_app_schema(base_url), _breadcrumb_schema(base_url, crumbs)],
    )


def render_templates_hub(base_url: str, templates: list[dict[str, Any]], query: str = "") -> str:
    crumbs = [("Home", "/"), ("Resume Templates", "/resume-templates")]
    cards = _render_template_cards(templates)
    cat_links = "\n".join(
        f'<a href="{c["path"]}" class="btn btn-outline btn-sm">{_esc(c["h1"].replace(" Templates", ""))}</a>'
        for c in CATEGORY_PAGES.values()
    )
    search_script = """
    <script>
    (() => {
      const inp = document.getElementById("hubSearchInput");
      const btn = document.getElementById("hubSearchBtn");
      const out = document.getElementById("hubOnlineResults");
      const meta = document.getElementById("hubSearchMeta");
      async function runSearch() {
        const q = (inp.value || "").trim();
        meta.textContent = "Searching 700+ Overleaf CV & Resume templates...";
        out.innerHTML = "";
        try {
          const r = await fetch("/api/overleaf/search?q=" + encodeURIComponent(q));
          const data = await r.json();
          meta.textContent = "Found " + (data.total || 0) + " templates. Click Import & Edit to open any template directly in rfolio Studio.";
          for (const item of (data.items || []).slice(0, 12)) {
            const c = document.createElement("article");
            c.className = "tpl-card";
            c.innerHTML = '<div class="tpl-body"><h3>' + item.title.replace(/</g,"&lt;") + '</h3><p>By ' + (item.author||"Community").replace(/</g,"&lt;") + '</p><div style="display:flex;gap:8px;margin-top:auto;"><a class="btn btn-outline btn-sm" target="_blank" rel="noopener" href="' + item.pdfUrl + '">Sample PDF</a><a class="btn btn-terra btn-sm" href="/studio?importUrl=' + encodeURIComponent(item.url) + '">Import &amp; Edit →</a></div></div>';
            out.appendChild(c);
          }
        } catch (e) { meta.textContent = "Search unavailable right now."; }
      }
      btn?.addEventListener("click", runSearch);
      inp?.addEventListener("keydown", (e) => { if (e.key === "Enter") runSearch(); });
      if (inp?.value) runSearch();
    })();
    </script>
    """
    body = f"""
    <section class="hero">
      <div class="container">
        {_breadcrumbs_html(crumbs)}
        <span class="eyebrow">FREE ATS &amp; LATEX TEMPLATE LIBRARY</span>
        <h1 class="page-h1">Free Resume Templates – 700+ Overleaf &amp; LaTeX Designs</h1>
        <p class="lead">Browse verified, locally compiled single-column and academic CV templates, or search Overleaf's 700+ public CV templates and import any layout directly into the AI editor.</p>
        <div class="cta-row">{cat_links}</div>
      </div>
    </section>

    <section class="section-alt">
      <div class="container">
        <span class="eyebrow">VERIFIED READY-TO-COMPILE TEMPLATES</span>
        <h2 class="sec-h2">Curated LaTeX Resume Templates</h2>
        <div class="grid-3" style="margin-top:20px;">{cards}</div>
      </div>
    </section>

    <section class="section">
      <div class="container">
        <span class="eyebrow">LIVE GALLERY DISCOVERY</span>
        <h2 class="sec-h2">Search 700+ Community Overleaf CV Templates</h2>
        <div style="display:flex; gap:10px; max-width:620px; margin:16px 0;">
          <input id="hubSearchInput" value="{_esc(query)}" placeholder="Search e.g. software engineer, minimalist, academic, moderncv..." style="flex:1; padding:10px 12px; border:1px solid var(--border); border-radius:8px; background:var(--surface);" />
          <button id="hubSearchBtn" class="btn btn-terra" type="button">Search</button>
        </div>
        <p id="hubSearchMeta" class="meta-note">Enter a role or style to search Overleaf's public CV template catalog.</p>
        <div id="hubOnlineResults" class="grid-3" style="margin-top:16px;"></div>
      </div>
    </section>
    """
    return _render_layout(
        base_url=base_url,
        canonical_path="/resume-templates",
        title="Free Resume Templates (700+ ATS & LaTeX Designs) | rfolio",
        description="Explore 700+ free LaTeX and ATS-friendly resume templates. Preview verified designs, customize with AI, and export clean PDF or Overleaf ZIP files.",
        body_html=body,
        schemas=[_breadcrumb_schema(base_url, crumbs)],
        extra_scripts=search_script,
    )


def render_category_page(base_url: str, cat_slug: str, templates: list[dict[str, Any]]) -> str:
    cfg = CATEGORY_PAGES[cat_slug]
    crumbs = [("Home", "/"), ("Resume Templates", "/resume-templates"), (cfg["h1"], cfg["path"])]
    matching = [t for t in templates if t.get("category") in cfg["matchCategories"]] or templates[:3]
    tips_html = "\n".join(f"<li>{_esc(tip)}</li>" for tip in cfg["tips"])
    body = f"""
    <section class="hero">
      <div class="container">
        {_breadcrumbs_html(crumbs)}
        <span class="eyebrow">{_esc(cfg['eyebrow'])}</span>
        <h1 class="page-h1">{_esc(cfg['h1'])}</h1>
        <p class="lead">{_esc(cfg['intro'])}</p>
        <div class="cta-row">
          <a href="/studio?action=upload" class="btn btn-terra" data-track-cta="cat_{cat_slug}_upload">Upload Existing Resume →</a>
          <a href="/resume-templates" class="btn btn-outline">All Categories</a>
        </div>
      </div>
    </section>
    <section class="section-alt">
      <div class="container">
        <h2 class="sec-h2">Recommended Verified Templates</h2>
        <div class="grid-3" style="margin-top:18px;">{_render_template_cards(matching)}</div>
      </div>
    </section>
    <section class="section">
      <div class="container narrow">
        <span class="eyebrow">FORMATTING &amp; CONTENT CHECKLIST</span>
        <h2 class="sec-h2">Tips for this role</h2>
        <ul>{tips_html}</ul>
      </div>
    </section>
    """
    return _render_layout(
        base_url=base_url,
        canonical_path=cfg["path"],
        title=cfg["title"],
        description=cfg["description"],
        body_html=body,
        schemas=[_breadcrumb_schema(base_url, crumbs)],
    )


def render_template_detail(base_url: str, tpl: dict[str, Any], all_templates: list[dict[str, Any]]) -> str:
    slug = tpl["slug"]
    enrich = TEMPLATE_ENRICHMENT[slug]
    path = _template_url(slug)
    cat_path = f"/resume-templates/{enrich['categorySlug']}"
    crumbs = [("Home", "/"), ("Resume Templates", "/resume-templates"), (enrich["categoryLabel"], cat_path), (tpl["name"], path)]
    related = [t for t in all_templates if t["slug"] != slug][:3]
    exports_html = "\n".join(f"<li>{_esc(x)}</li>" for x in enrich["exportFormats"])
    custom_html = "\n".join(f"<li>{_esc(x)}</li>" for x in enrich["customization"])
    high_html = "\n".join(f"<li>{_esc(x)}</li>" for x in enrich["highlights"])

    body = f"""
    <section class="hero">
      <div class="container hero-grid">
        <div>
          {_breadcrumbs_html(crumbs)}
          <span class="eyebrow">{_esc(enrich['categoryLabel'])} · LATEX TEMPLATE</span>
          <h1 class="page-h1">{_esc(tpl['name'])}</h1>
          <p class="lead">{_esc(enrich['seoDescription'])}</p>
          <div class="badge-row" style="margin-bottom:18px;">
            <span class="badge">ID: {_esc(slug)}</span>
            <span class="badge">Class: {_esc(tpl.get('documentClass') or 'article')}</span>
            {'<span class="badge ats">ATS-Friendly</span>' if tpl.get('atsFriendly') else '<span class="badge">Two-Column CV</span>'}
          </div>
          <div class="cta-row">
            <a href="/studio?template={_esc(slug)}" class="btn btn-terra" data-track-cta="tpl_detail_use_{_esc(slug)}">Use This Template →</a>
            <a href="/api/templates/{_esc(slug)}/pdf" target="_blank" class="btn btn-outline">Open Sample PDF</a>
          </div>
          <div class="card" style="margin-top:20px;">
            <p><strong>Design style:</strong> {_esc(enrich['designStyle'])}</p>
            <p><strong>Best for:</strong> {_esc(enrich['careerStage'])}</p>
          </div>
        </div>
        <div class="hero-frame">
          <div class="tpl-hero-preview">
            <canvas class="tpl-pdf-canvas" data-pdf="/api/templates/{_esc(slug)}/pdf" role="img" aria-label="{_esc(tpl['name'])} live PDF preview"></canvas>
          </div>
        </div>
      </div>
    </section>

    <section class="section-alt">
      <div class="container grid-3">
        <div class="card"><h3>Key Highlights</h3><ul>{high_html}</ul></div>
        <div class="card"><h3>Customization Options</h3><ul>{custom_html}</ul></div>
        <div class="card"><h3>Supported Export Formats</h3><ul>{exports_html}</ul></div>
      </div>
    </section>

    <section class="section">
      <div class="container">
        <h2 class="sec-h2">Related Resume Templates</h2>
        <div class="grid-3" style="margin-top:18px;">{_render_template_cards(related)}</div>
      </div>
    </section>
    """
    return _render_layout(
        base_url=base_url,
        canonical_path=path,
        title=f"{tpl['name']} – Free LaTeX Resume Template | rfolio",
        description=f"Use {tpl['name']} in rfolio for free. {enrich['seoDescription']}",
        body_html=body,
        schemas=[_software_app_schema(base_url), _breadcrumb_schema(base_url, crumbs)],
    )


def render_privacy_page(base_url: str) -> str:
    crumbs = [("Home", "/"), ("Privacy & Data Ownership", "/privacy")]
    body = f"""
    <section class="hero">
      <div class="container narrow">
        {_breadcrumbs_html(crumbs)}
        <span class="eyebrow">PRIVACY &amp; DATA OWNERSHIP</span>
        <h1 class="page-h1">How rfolio Handles Your Resume Data</h1>
        <p class="lead">Resumes contain personal contact details, work history, and career goals. Here is an accurate, transparent explanation of how data flows in rfolio.</p>
      </div>
    </section>
    <section class="section-alt">
      <div class="container narrow article-body">
        <h2>1. What information is uploaded</h2>
        <p>When you upload a resume (.pdf, .docx, .txt, .md, or .tex), paste profile notes, or paste a job description, rfolio extracts the text on the application server so it can be displayed in your workspace and included in prompts you send.</p>

        <h2>2. How AI processing works with external LLM providers</h2>
        <p>Resumes do <strong>not</strong> stay exclusively inside your browser when you run AI actions. When you trigger Resume Analysis (Q&amp;A), ATS Review, or Live AI Editing, the relevant LaTeX file and uploaded resume/profile text are sent from the rfolio backend to whichever LLM provider and model you selected (such as NVIDIA NIM, Google Gemini, OpenAI, Anthropic, or a local Ollama server).</p>
        <p>Whether external LLM providers log or train on API prompts depends on the terms of the provider and API key tier you connect. For zero external data transmission, connect a local <strong>Ollama</strong> instance or self-host rfolio on your own machine.</p>

        <h2>3. Data retention, deletion, and user ownership</h2>
        <ul>
          <li><strong>Project files &amp; accounts:</strong> Workspaces are isolated to your signed session and optional saved contexts persist only for your signed-in account.</li>
          <li><strong>Deletion controls:</strong> You can delete projects in <em>My resumes</em>, clear uploaded profile &amp; JD context in the AI Copilot modal, sign out, and clear browser storage anytime.</li>
          <li><strong>Ownership:</strong> You retain full ownership of your resume text, compiled PDFs, and exported LaTeX ZIP archives.</li>
          <li><strong>Search engine isolation:</strong> Private workspace and API endpoints are blocked from search indexing via <code>robots.txt</code> and <code>noindex</code> directives.</li>
        </ul>

        <h2>4. Analytics privacy</h2>
        <p>Optional page and CTA funnel analytics require explicit consent and strictly exclude resume text, email addresses, API keys, and uploaded filenames.</p>
      </div>
    </section>
    """
    return _render_layout(
        base_url=base_url,
        canonical_path="/privacy",
        title="Privacy & Data Ownership – AI Resume Processing Explained | rfolio",
        description="Transparent documentation on how rfolio parses uploaded resumes, sends prompts to your chosen AI provider, handles retention/deletion, and supports local self-hosting.",
        body_html=body,
        schemas=[_breadcrumb_schema(base_url, crumbs)],
    )


def render_about_page(base_url: str) -> str:
    crumbs = [("Home", "/"), ("About", "/about")]
    rows = "\n".join(
        f"<tr><td style='padding:8px;border-bottom:1px solid var(--border);'><code>{_esc(r['route'])}</code></td>"
        f"<td style='padding:8px;border-bottom:1px solid var(--border);'>{_esc(r['primary'])}</td>"
        f"<td style='padding:8px;border-bottom:1px solid var(--border);'>{_esc(r['intent'])}</td></tr>"
        for r in KEYWORD_MAP
    )
    body = f"""
    <section class="hero">
      <div class="container narrow">
        {_breadcrumbs_html(crumbs)}
        <span class="eyebrow">ABOUT RFOLIO</span>
        <h1 class="page-h1">Your Resume. Your Rules. Powered by AI.</h1>
        <p class="lead">rfolio started with a simple goal: pair the typographic precision of Overleaf LaTeX resume templates with transparent, bring-your-own-LLM editing—without subscriptions, paywalls, or fabricated experience.</p>
        <div class="cta-row">
          <a href="/studio" class="btn btn-terra">Open Studio →</a>
          <a href="/privacy" class="btn btn-outline">Privacy &amp; Security</a>
        </div>
      </div>
    </section>
    <section class="section-alt">
      <div class="container narrow article-body">
        <h2>Core architecture</h2>
        <p>rfolio compiles LaTeX cleanly with instant inverse search navigation, parses uploaded PDF/DOCX/TXT resumes, and lets you switch seamlessly between leading AI models.</p>
        <h2>Platform route &amp; capability overview</h2>
        <table style="width:100%; border-collapse:collapse; font-size:13px; background:var(--surface); border:1px solid var(--border);">
          <thead><tr style="background:var(--stone);"><th style="text-align:left;padding:8px;">Route</th><th style="text-align:left;padding:8px;">Focus</th><th style="text-align:left;padding:8px;">User Goal</th></tr></thead>
          <tbody>{rows}</tbody>
        </table>
      </div>
    </section>
    """
    return _render_layout(
        base_url=base_url,
        canonical_path="/about",
        title="About rfolio – Free AI Resume Builder & Studio",
        description="Learn why rfolio combines Overleaf-compatible LaTeX templates, fast PDF compilation, and transparent AI editing with zero paywalls.",
        body_html=body,
        schemas=[_breadcrumb_schema(base_url, crumbs)],
    )


def render_examples_or_guides(base_url: str, mode: str) -> str:
    if mode == "examples":
        path = "/resume-examples"
        title = "Resume Examples (Before & After AI Improvements) | rfolio"
        desc = "Real before-and-after resume summary, bullet point, and project description examples you can apply directly in rfolio."
        h1 = "Resume Examples & Before-and-After Transformations"
        eyebrow = "RESUME EXAMPLES"
    else:
        path = "/resume-guides"
        title = "Resume Writing & ATS Guides (LaTeX, Tailoring & Bullets) | rfolio"
        desc = "Actionable guides on tailoring your resume to job descriptions, writing quantified bullets, passing ATS checks, and using LaTeX templates."
        h1 = "Resume Writing, ATS & LaTeX Guides"
        eyebrow = "RESUME GUIDES"

    crumbs = [("Home", "/"), (h1, path)]
    blog_cards = "\n".join(
        f'<article class="card"><span class="eyebrow">{_esc(p["readTime"])}</span><h3><a href="/blog/{_esc(p["slug"])}" style="color:inherit;">{_esc(p["title"])}</a></h3><p>{_esc(p["description"])}</p><a href="/blog/{_esc(p["slug"])}" class="btn btn-outline btn-sm" style="margin-top:auto;">Read Guide →</a></article>'
        for p in BLOG_POSTS[:6]
    )
    body = f"""
    <section class="hero">
      <div class="container">
        {_breadcrumbs_html(crumbs)}
        <span class="eyebrow">{eyebrow}</span>
        <h1 class="page-h1">{h1}</h1>
        <p class="lead">Practical examples showing how to sharpen summaries, engineering project bullets, and job-description alignment without inventing claims.</p>
      </div>
    </section>
    <section class="section-alt">
      <div class="container grid-2">
        <div class="card blush">
          <span class="eyebrow">BEFORE (GENERIC)</span>
          <h3>"Worked on backend APIs and emails."</h3>
          <p>Lacks system architecture, failure modes addressed, and scope.</p>
        </div>
        <div class="card sage">
          <span class="eyebrow">AFTER (FACT-GROUNDED)</span>
          <h3>"Moved email delivery into a crash-safe queued worker with two in-flight states."</h3>
          <p>Communicates exact reliability engineering using facts from your project.</p>
        </div>
      </div>
    </section>
    <section class="section">
      <div class="container">
        <h2 class="sec-h2">Featured Guides</h2>
        <div class="grid-3" style="margin-top:18px;">{blog_cards}</div>
      </div>
    </section>
    """
    return _render_layout(
        base_url=base_url,
        canonical_path=path,
        title=title,
        description=desc,
        body_html=body,
        schemas=[_breadcrumb_schema(base_url, crumbs)],
    )


def render_blog_index(base_url: str) -> str:
    crumbs = [("Home", "/"), ("Blog", "/blog")]
    cards = "\n".join(
        f"""<article class="card">
          <span class="eyebrow">{_esc(p['datePublished'])} · {_esc(p['readTime'])}</span>
          <h3><a href="/blog/{_esc(p['slug'])}" style="color:inherit;">{_esc(p['title'])}</a></h3>
          <p>{_esc(p['description'])}</p>
          <a href="/blog/{_esc(p['slug'])}" class="btn btn-outline btn-sm" style="margin-top:auto;">Read Article →</a>
        </article>"""
        for p in BLOG_POSTS
    )
    body = f"""
    <section class="hero">
      <div class="container">
        {_breadcrumbs_html(crumbs)}
        <span class="eyebrow">RFOLIO EDITORIAL BLOG</span>
        <h1 class="page-h1">AI Resume Editing, ATS &amp; LaTeX Guides</h1>
        <p class="lead">In-depth, practical guides on improving existing resumes with AI, tailoring to job descriptions, and formatting ATS-friendly LaTeX resumes.</p>
      </div>
    </section>
    <section class="section-alt">
      <div class="container grid-3">{cards}</div>
    </section>
    """
    return _render_layout(
        base_url=base_url,
        canonical_path="/blog",
        title="Blog – AI Resume Tips, ATS Formatting & LaTeX Guides | rfolio",
        description="Read original guides on how to improve your existing resume with AI, tailor bullets to job descriptions, and use free LaTeX resume templates.",
        body_html=body,
        schemas=[_breadcrumb_schema(base_url, crumbs)],
    )


def render_blog_post(base_url: str, post: dict[str, Any]) -> str:
    path = f"/blog/{post['slug']}"
    crumbs = [("Home", "/"), ("Blog", "/blog"), (post["title"], path)]
    sections_html = "\n".join(f"<h2>{_esc(h)}</h2><p>{_esc(b)}</p>" for h, b in post["sections"])
    related = [p for p in BLOG_POSTS if p["slug"] != post["slug"]][:3]
    rel_html = "\n".join(
        f'<div class="card"><h3><a href="/blog/{_esc(p["slug"])}" style="color:inherit;">{_esc(p["title"])}</a></h3><p>{_esc(p["description"])}</p></div>'
        for p in related
    )
    article_schema = {
        "@context": "https://schema.org",
        "@type": "Article",
        "headline": post["title"],
        "description": post["description"],
        "datePublished": post["datePublished"],
        "dateModified": post["dateModified"],
        "author": {"@type": "Organization", "name": post["author"]},
        "publisher": {"@type": "Organization", "name": BRAND_NAME},
        "mainEntityOfPage": f"{base_url}{path}",
    }
    body = f"""
    <article class="hero">
      <div class="container narrow article-body">
        {_breadcrumbs_html(crumbs)}
        <span class="eyebrow">{_esc(post['author'])} · Published {_esc(post['datePublished'])} · Updated {_esc(post['dateModified'])} · {_esc(post['readTime'])}</span>
        <h1 class="page-h1">{_esc(post['title'])}</h1>
        <p class="lead">{_esc(post['description'])}</p>
        <div class="cta-row" style="margin-bottom:28px;">
          <a href="/studio?action=upload" class="btn btn-terra">Try in rfolio Studio →</a>
          <a href="/resume-templates" class="btn btn-outline">Browse Templates</a>
        </div>
        {sections_html}
      </div>
    </article>
    <section class="section-alt">
      <div class="container">
        <h2 class="sec-h2">More Resume Guides</h2>
        <div class="grid-3" style="margin-top:16px;">{rel_html}</div>
      </div>
    </section>
    """
    return _render_layout(
        base_url=base_url,
        canonical_path=path,
        title=f"{post['title']} | rfolio Blog",
        description=post["description"],
        body_html=body,
        schemas=[article_schema, _breadcrumb_schema(base_url, crumbs)],
        og_type="article",
    )


def render_robots_txt(base_url: str) -> str:
    return "\n".join(
        [
            "User-agent: *",
            "Allow: /",
            "Disallow: /api/",
            "Disallow: /studio",
            "Disallow: /workspaces/",
            "Disallow: /accounts/",
            "",
            f"Sitemap: {base_url}/sitemap.xml",
            "",
        ]
    )


def render_sitemap_xml(base_url: str, templates: list[dict[str, Any]]) -> str:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    entries: list[tuple[str, str, str, str]] = [
        ("/", today, "weekly", "1.0"),
        ("/ai-resume-editor", today, "weekly", "0.9"),
        ("/resume-templates", today, "weekly", "0.9"),
        ("/ai-resume-tailoring", today, "weekly", "0.9"),
        ("/ats-resume-builder", today, "weekly", "0.9"),
        ("/resume-examples", today, "monthly", "0.8"),
        ("/resume-guides", today, "monthly", "0.8"),
        ("/privacy", today, "monthly", "0.6"),
        ("/about", today, "monthly", "0.6"),
        ("/blog", today, "weekly", "0.8"),
    ]
    for cat_cfg in CATEGORY_PAGES.values():
        entries.append((cat_cfg["path"], today, "weekly", "0.8"))
    for tpl in templates:
        slug = tpl["slug"]
        if slug in TEMPLATE_ENRICHMENT and tpl.get("hasPreviewPdf"):
            entries.append((_template_url(slug), today, "monthly", "0.8"))
    for post in BLOG_POSTS:
        entries.append((f"/blog/{post['slug']}", post.get("dateModified", today), "monthly", "0.7"))

    urls_xml = "\n".join(
        f"  <url><loc>{_esc(base_url + p)}</loc><lastmod>{lm}</lastmod><changefreq>{cf}</changefreq><priority>{pr}</priority></url>"
        for p, lm, cf, pr in entries
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{urls_xml}\n"
        "</urlset>\n"
    )
