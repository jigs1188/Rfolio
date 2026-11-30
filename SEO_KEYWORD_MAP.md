# rfolio Keyword & Organic Growth Map

Positioning: **"Your resume. Your rules. Powered by AI."**  
Tagline: **Free AI Resume Builder & Editor**

## 1. Primary & Secondary Keyword-to-Route Mapping

| Target URL | Search Intent | Primary Keywords | Secondary Keywords | Conversion CTA |
| --- | --- | --- | --- | --- |
| `/` | Hub / Core Product | free AI resume builder, free resume builder, free online resume maker | upload resume and edit, improve resume with AI, free resume PDF download | `/studio?action=upload` |
| `/ai-resume-editor` | Core Differentiator | AI resume editor, edit existing resume with AI, upload resume and edit | LaTeX resume editor, AI resume rewriting | `/studio?action=upload` |
| `/ai-resume-tailoring` | Workflow Feature | AI resume generator, improve resume with AI | tailor resume to job description, resume summary generator | `/studio?action=upload` |
| `/ats-resume-builder` | Compliance / Formatting | free ATS resume templates | AI resume rewriting, resume bullet point generator | `/studio?template=jakes-resume` |
| `/resume-templates` | Template Discovery | free ATS resume templates, 700+ resume templates | developer resume templates, LaTeX resume editor | `/studio?panel=templates` |
| `/resume-templates/software-engineer` | Role Category | developer resume templates | software engineer resume builder, free ATS resume templates | `/studio?template=jakes-resume` |
| `/resume-templates/data-scientist` | Role Category | free ATS resume templates | AI resume rewriting, developer resume templates | `/studio?template=rendercv-sb2nov` |
| `/resume-templates/product-manager` | Role Category | free resume builder, free ATS resume templates | tailor resume to job description | `/studio?template=moderncv-banking` |
| `/resume-templates/freshers` | Career Stage | fresher resume builder | student resume templates, resume summary generator | `/studio?template=faangpath-simple` |
| `/resume-templates/students` | Career Stage | student resume templates | fresher resume builder, free resume PDF download | `/studio?template=jakes-resume` |
| `/resume-templates/<category>/<slug>` | Verified Template Detail | template name + LaTeX resume template | free resume PDF download, LaTeX resume editor | `/studio?template=<slug>` |
| `/resume-examples` | Educational / Actionable | resume bullet point generator, resume summary generator | AI resume rewriting | `/studio?action=upload` |
| `/resume-guides` | Educational Hub | improve resume with AI | tailor resume to job description, free ATS resume templates | `/blog` |
| `/privacy` | Trust & Security | private AI resume builder | resume data privacy, user-controlled exports | `/studio` |
| `/about` | Brand Authority | rfolio resume builder | AI LaTeX resume studio | `/studio` |
| `/blog` & `/blog/<slug>` | Informational Long-Tail | 10 focused educational articles mapped to workflows | software engineer resume, fresher format, LaTeX vs Word | Contextual Studio CTAs |

## 2. Robots, Indexing & Security Separation

- **Public SSR routes (`/`, `/ai-resume-*`, `/ats-resume-builder`, `/resume-templates*`, `/resume-examples`, `/resume-guides`, `/privacy`, `/about`, `/blog*`)**: indexed (`index, follow`), canonical tags, Open Graph, Twitter cards, JSON-LD, included in `/sitemap.xml`.
- **Private App & API routes (`/studio`, `/api/*`, `/workspaces/*`, `/accounts/*`, `/open-source`)**: excluded in `/robots.txt`, excluded from `/sitemap.xml`, and served with `X-Robots-Tag: noindex, nofollow` (plus `<meta name="robots" content="noindex, nofollow">` on `/studio`).
- **Workspace Isolation**: All projects are scoped by HMAC-signed session/workspace cookies so users cannot list, read, compile, or delete another visitor's resumes.

## 3. Environment Variables for Production Search & Analytics

Set these optional environment variables before deploying:

- `PUBLIC_BASE_URL` (e.g., `https://rfolio.onrender.com`): Overrides canonical/sitemap origin behind reverse proxies.
- `RFOLIO_SESSION_SECRET`: Persistent HMAC secret for signing session/workspace cookies across restarts/replicas.
- `GSC_VERIFICATION_TOKEN` / `BING_VERIFICATION_TOKEN`: Search Console & Bing HTML verification meta tokens.
- `GA4_MEASUREMENT_ID`: Google Analytics 4 Measurement ID (`G-XXXXXXXXXX`), loaded only after explicit user consent.
