# Backend Dockerfile — multi-stage + non-root (F6b do roadmap).
#
#   build    : python:3.12-slim + gcc/g++  → compila/instala as wheels C.
#   runtime  : python:3.12-slim (SEM compilador) + site-packages prontos.
#
# A imagem roda como usuário NÃO-root (uid 1000 `appuser`): uma fuga no app
# não é root dentro do container. As dependências já compiladas vêm do
# estágio de build (mesma imagem-base → mesmo site-packages, sem gambiarra
# de PYTHONPATH).
#
# 3.12: bate com o lockfile (backend/requirements.txt é um pip freeze 3.12)
# e com a CI (python-version 3.12) — antes a imagem era 3.11, que não
# instalava algumas wheels do lock.

# ── 1) build: compila as dependências C (gcc/g++ só vivem aqui) ──────────
FROM python:3.12-slim AS build
WORKDIR /build
RUN apt-get update && apt-get install -y --no-install-recommends gcc g++ \
    && rm -rf /var/lib/apt/lists/*
# API enxuta: sem torch/bots — a imagem só serve o backend + o frontend.
# O Job Hunter (apply/) não roda no container (pasta não copiada; a aba
# Candidaturas responde 404 — documentado no README).
COPY backend/requirements-api.txt ./
RUN pip install --no-cache-dir -r requirements-api.txt

# ── 2) runtime: imagem enxuta, sem compilador, não-root ──────────────────
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Leva as dependências já compiladas do build (mesmo caminho de site-packages:
# os dois estágios usam a MESMA tag python:3.12-slim).
COPY --from=build /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages

# Usuário não-root (uid/gid 1000).
# NOTE DE TRADE-OFF (bind-mount de /app/data, documentado em docs/REFATOR_ROADMAP.md → F6):
#   `./data` é um bind-mount do host; no Linux o ownership do MOUNT é o do
#   HOST. Para o `appuser` gravar os dois .db (market.db + requests.log.db),
#   o host precisa expô-los com uid 1000:
#     - dev Linux: `chown -R 1000:1000 ./data` (ou rode c/ `--user 1000:1000`
#       num host cujo usuário logado é uid 1000);
#     - ou use um named volume no compose (o docker aplica o donos da imagem
#       no primeiro uso, sem atrito de bind-mount).
# A imagem ainda `chown`-eia /app/data — vale para o caso de volume nomeado.
RUN groupadd -g 1000 app && useradd -u 1000 -g app -M appuser

COPY backend/ ./backend/
# market.db: o código (market_db.py) resolve DB_FILE como
# Path(__file__).parent/"market.db" (= /app/backend/market.db no container).
# O arquivo real vive em /app/data (mount de ./data) via symlink. rm -f é um
# guard (o .dockerignore já exclui *.db; impede um DB local entrar na imagem).
RUN rm -f /app/backend/market.db \
    && ln -s /app/data/market.db /app/backend/market.db

# LLM prompt knowledge (endpoints de IA caem em fallback silencioso sem isso)
COPY knowledge/ ./knowledge/

RUN mkdir -p /app/data && chown -R appuser /app

EXPOSE 8000

USER appuser
# Run backend
CMD ["python", "backend/main.py"]
