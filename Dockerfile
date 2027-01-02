# Container for hosting the server over HTTP (ChatGPT connectors, or any
# remote MCP client). For Claude Desktop / Claude Code / Codex you want stdio
# and don't need this at all — see the README.

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS build

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy

# Dependencies first, so edits to the source don't invalidate the layer.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-install-project --no-dev

COPY src/ ./src/
RUN uv sync --frozen --no-dev

# Local IslamWeb search
ENV ISLAMQA_DATA_DIR=/data
RUN mkdir -p /data
COPY <<'IW' /app/islamweb.py
"""Personal noncommercial search. IslamWeb texts via Kandil7, normalized and indexed locally."""
import os, sqlite3, re
from contextlib import closing
from pathlib import Path

DB = Path(os.environ.get("ISLAMQA_DATA_DIR","/data")) / "islamweb.sqlite3"
SOURCE = "IslamWeb via https://huggingface.co/datasets/Kandil7/islamweb-fatwa (CC BY-NC 4.0, https://creativecommons.org/licenses/by-nc/4.0/). Espaces normalisés. Une école citée ne détermine pas l'école de l'auteur."

def build():
    import duckdb, hashlib, tempfile, shutil, urllib.request
    hashes = """9a20ae3fa56fbdfe45ba83e9833b21ae74b09fc327c3294c09b58ce912ec4058
1e63ba15828849ec4e56f38939c60c426d901dab1459e7693d035d4d93ee6394
4ba96b9e226da9e7b4c6e4a67fe3695500747bc562f964eecc0fb4ad88d9bc3e
ae7da8f1f67af5f1cbe59c4310673c0cab93d5fbea4eaeddf9ede23fdb48465e
c19882ae6f1dbcd064791d1b3911f7818c87ceb3071257e7f13e911d3f8c6547""".split()
    base = "https://huggingface.co/datasets/Kandil7/islamweb-fatwa/resolve/main/data/"
    with tempfile.TemporaryDirectory() as td, closing(sqlite3.connect(DB)) as db:
        db.execute("CREATE VIRTUAL TABLE docs USING fts5(lang UNINDEXED, num UNINDEXED, title, question, answer, url UNINDEXED, tokenize='unicode61 remove_diacritics 2')")
        con = duckdb.connect(config={"threads":1})
        for i, expected in enumerate(hashes):
            p = Path(td)/"part.parquet"
            with urllib.request.urlopen(base+f"train-{i+1:05d}-of-00005.parquet",timeout=120) as src, p.open("wb") as dst:
                shutil.copyfileobj(src,dst)
            with p.open("rb") as f:
                if hashlib.file_digest(f,"sha256").hexdigest()!=expected:
                    raise ValueError("Données modifiées, vérifier la source")
            con.execute("SELECT lang,fatwa_id,title,question,answer,url FROM read_parquet(?)",[str(p)])
            while rows := con.fetchmany(100):
                for lang,num,title,q,a,url in rows:
                    db.execute("INSERT INTO docs VALUES (?,?,?,?,?,?)",(lang,str(num),((title or "").strip().splitlines() or [""])[0]," ".join((q or "").split())," ".join((a or "").split()),url))
            db.commit()
            print("IslamWeb",i+1,"/5",flush=True)
        count = db.execute("SELECT count(*) FROM docs").fetchone()[0]
        if count != 46501:
            raise ValueError(count)
        con.close()

def query(sql,params):
    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory = sqlite3.Row
        return [dict(r) for r in db.execute(sql,params)]

def search_islamweb(keywords:str,lang:str="fr",mention:str="",limit:int=5)->dict:
    """Search local IslamWeb fatwas by keywords in fr,en,ar,de,es,id. Use short keywords in the chosen language. Optional mention (maliki, hanafi, shafii, hanbali) matches school names in answers only. Never infer author affiliation. Read before citing."""
    schools = {"maliki":"malikite* OR malekite* OR maliki* OR المالكية OR المالكي",
               "hanafi":"hanafi* OR hanefi* OR الحنفية OR الحنفي",
               "shafii":"chafi* OR shafi* OR الشافعية OR الشافعي",
               "hanbali":"hanbali* OR الحنابلة OR الحنبلي"}
    words = re.findall(r"[^\W_]+",keywords[:300])
    if len(words)>12 or not words or (mention and mention not in schools):
        raise ValueError("1 à 12 mots. École facultative parmi maliki, hanafi, shafii, hanbali.")
    expr = " AND ".join('"'+w+'"' for w in words)
    if mention:
        expr += " AND answer: ("+schools[mention]+")"
    rows = query("""SELECT rowid AS ref,lang,num,title,url,snippet(docs,4,'[',']','...',35) AS extrait
        FROM docs WHERE docs MATCH ? AND lang=? ORDER BY rank LIMIT ?""",(expr,lang,max(1,min(limit,10))))
    return {"source":SOURCE,"results":rows}

def read_islamweb(ref:int,offset:int=0)->dict:
    """Read an IslamWeb search result by its local ref. Follow next_offset to read remaining text. Cite original URL."""
    rows=query("SELECT lang,num,title,question,answer,url FROM docs WHERE rowid=?",(ref,))
    if not rows or offset<0:
        raise ValueError("Référence ou position invalide")
    row=rows[0]
    body=row.pop("answer")
    end=offset+10000
    return dict(row,source=SOURCE,answer=body[offset:end],next_offset=end if end<len(body) else None)

def register(server):
    server.tool(search_islamweb,annotations={"readOnlyHint":True})
    server.tool(read_islamweb,annotations={"readOnlyHint":True})

if __name__=="__main__":
    build()
IW
RUN uv run --no-project --with duckdb==2.0.1 python /app/islamweb.py

FROM python:3.12-slim-bookworm AS runtime

# Run unprivileged: this process fetches remote HTML and parses it.
RUN useradd --create-home --uid 1000 islamqa

WORKDIR /app
COPY --from=build --chown=islamqa:islamqa /app/.venv /app/.venv
COPY --from=build --chown=islamqa:islamqa /app/src /app/src
COPY --from=build --chown=islamqa:islamqa /data /data

ENV PATH="/app/.venv/bin:$PATH" \
    ISLAMQA_DATA_DIR=/data \
    ISLAMQA_TRANSPORT=streamable-http \
    ISLAMQA_HOST=0.0.0.0 \
    PORT=8000

RUN /usr/local/bin/python -m venv /opt/gateway && \
    /opt/gateway/bin/pip install --no-cache-dir fastmcp==4.2.12 socksio

COPY --from=build /app/islamweb.py /app/islamweb.py
COPY <<'PY' /app/protected.py
import os
import subprocess
from fastmcp.server import create_proxy
from fastmcp.server.auth.providers.google import GoogleProvider

auth = GoogleProvider(
    client_id=os.environ["GOOGLE_CLIENT_ID"],
    client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
    base_url=os.environ["RENDER_EXTERNAL_URL"],
    required_scopes=[
        "openid",
        "https://www.googleapis.com/auth/userinfo.email"
    ],
    allowed_client_redirect_uris=[
        "https://chatgpt.com/connector_platform_oauth_redirect",
        "https://chatgpt.com/connector/oauth/*",
    ],
    forward_resource=False,
)

server = create_proxy(
    "http://127.0.0.1:8765/mcp",
    auth=auth,
    name="IslamQA"
)

from islamweb import register
register(server)

backend = subprocess.Popen(
    ["islamqa-mcp", "--transport", "streamable-http",
     "--host", "127.0.0.1", "--port", "8765"],
    env={k: os.environ[k] for k in
         ("PATH", "HOME", "ISLAMQA_DATA_DIR")},
)

try:
    server.run(
        transport="http",
        host="0.0.0.0",
        port=int(os.environ["PORT"]),
        path="/mcp"
    )
finally:
    backend.terminate()
    backend.wait()
PY

USER islamqa
EXPOSE 8000

CMD ["/opt/gateway/bin/python", "/app/protected.py"]
