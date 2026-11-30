FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates tar gzip fontconfig \
    && curl -sL "https://github.com/tectonic-typesetting/tectonic/releases/download/tectonic%400.17.0/tectonic-0.17.0-x86_64-unknown-linux-musl.tar.gz" \
    | tar -xz -C /usr/local/bin \
    && chmod +x /usr/local/bin/tectonic \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN mkdir -p workspaces accounts \
    && python3 -c "from compiler import compile_project; import json, os; [compile_project({fn: open(f'templates/{s}/{fn}').read() for fn in os.listdir(f'templates/{s}') if fn.endswith(('.tex','.cls','.sty'))}, json.load(open(f'templates/{s}/meta.json'))['mainFile'], f'/tmp/{s}.pdf') for s in sorted(os.listdir('templates')) if os.path.isfile(f'templates/{s}/meta.json')]; import glob; [os.remove(p) for p in glob.glob('/tmp/*.pdf')]"

ENV PORT=8765
EXPOSE 8765
CMD ["python3", "server.py"]
