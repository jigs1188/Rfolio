/** Clean PDF.js canvas thumbnail renderer for public template cards & detail previews (zero browser PDF toolbar chrome). */
(() => {
  const canvases = Array.from(document.querySelectorAll("canvas.tpl-pdf-canvas[data-pdf]"));
  if (!canvases.length) return;

  function loadPdfJs() {
    if (window.pdfjsLib) return Promise.resolve(window.pdfjsLib);
    return new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = "https://cdn.jsdelivr.net/npm/pdfjs-dist@3.11.174/build/pdf.min.js";
      s.async = true;
      s.onload = () => {
        if (window.pdfjsLib) {
          window.pdfjsLib.GlobalWorkerOptions.workerSrc =
            "https://cdn.jsdelivr.net/npm/pdfjs-dist@3.11.174/build/pdf.worker.min.js";
          resolve(window.pdfjsLib);
        } else {
          reject(new Error("pdfjsLib unavailable"));
        }
      };
      s.onerror = () => reject(new Error("Failed loading pdf.js"));
      document.head.appendChild(s);
    });
  }

  async function renderCanvas(pdfjs, canvas) {
    const url = canvas.dataset.pdf;
    if (!url || canvas.dataset.rendered === "1") return;
    canvas.dataset.rendered = "1";
    try {
      const doc = await pdfjs.getDocument({ url }).promise;
      const page = await doc.getPage(1);
      const vp1 = page.getViewport({ scale: 1.0 });
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const targetCssWidth = Math.max(canvas.parentElement?.clientWidth || 320, 260);
      const scale = (targetCssWidth * dpr) / vp1.width;
      const viewport = page.getViewport({ scale });
      canvas.width = Math.floor(viewport.width);
      canvas.height = Math.floor(viewport.height);
      const ctx = canvas.getContext("2d");
      await page.render({ canvasContext: ctx, viewport }).promise;
      canvas.classList.add("is-ready");
    } catch {
      canvas.classList.add("is-error");
    }
  }

  loadPdfJs()
    .then((pdfjs) => {
      if ("IntersectionObserver" in window) {
        const io = new IntersectionObserver(
          (entries) => {
            for (const entry of entries) {
              if (entry.isIntersecting) {
                io.unobserve(entry.target);
                renderCanvas(pdfjs, entry.target);
              }
            }
          },
          { rootMargin: "200px" }
        );
        canvases.forEach((c) => io.observe(c));
      } else {
        canvases.forEach((c) => renderCanvas(pdfjs, c));
      }
    })
    .catch(() => {});
})();
