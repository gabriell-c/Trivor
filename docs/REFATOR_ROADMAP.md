# Trivor — Análise Arquitetural & Roadmap de Refatoração

> Análise completa do projeto (557 testes, 172 arquivos, 6 componentes) +
> plano de refatoração em fases. Estado: 2026-12. Cada fase é independente,
> testável e revertível.

## 1. O sistema hoje — mapa de forças e fraquezas

### Componentes
| Peça | Papel | Observação estrutural |
|---|---|---|
| `backend/` (FastAPI) | Motor: CV, LinkedIn, mercado, logs, admin do apply | Routers por domínio + motor por domínio — bom. Mas **4 cópias divergentes da cadeia de credenciais LLM** e `cv_routes.py` com 1200 linhas misturando endpoint + prompts + validadores |
| `frontend/` (Next 16) | 7 ferramentas, 100% client-side | Split "god file parte 1/2" já feito; restou **duplicação de primitivas de UI** (3 implementações de scoreTone, 2 de Card/Input/Select) e fetches raw sem client central |
| `apply/` (5 bots) | Candidaturas reais via camoufox/patchright/Selenium | Camada comum sólida (browser/llm/perfil/pagelens/relatorio); cada bot re-implementa variações de wizard/selector — **o pagelens já é a engine genérica, mas só Indeed a usa a fundo** |
| `extension/` | Exporta perfil LinkedIn (manual) | Mínimo e limpo |
| `knowledge/` | 9 prompts com regras de grounding | Arquivos re-lidos **em todo request** (sem cache) |
| `tests/` | In-process (TestClient), live (requests), property, browser opt-in | Forte. Faltou: cobertura do resolver LLM unificado e de progresso do pipeline |

### Os 5 problemas arquiteturais que dominam
1. **Seam de credenciais LLM duplicada 4×** — `llm_core._resolve_key_and_client`, `cv_helpers._resolver_credenciais_llm`, blocos inline em `market_routes` e `linkedin_routes`. Regra nova (ex.: novo `usedFor`) exige editar 4 lugares; semânticas já divergem (404 vs fallback silencioso).
2. **CV é caro e re-faz o trabalho** — por request: abre o PDF até 5× (extract, links, selectable, pages, temp copy do docling), re-lê 2–5 prompt files de disco, e o cv-fit ranqueia **todas** as vagas relevantes (até 3000) × termos por request, sem cache.
3. **Pipeline de mercado é black box** — single-flight de minutos sem progresso exposto; a UI só sabe "rodando/errou". Estado em memória (flag) some se o processo cair.
4. **Front: kit de UI em fragmentos** — `curriculo/ui.tsx` é o kit, mas `linkedin.tsx` e `api-settings.tsx` re-implementam Card/Input/Select/dialog na mão; drift visual garantido a médio prazo.
5. **Bots: wizard engine subutilizada** — `pagelens` (agente de passo + supervisor de bloqueio + inferência de label) cobre 100% do Indeed; Gupy/Sólides/InfoJobs ainda têm step-ladders próprias. É a maior alavanca de manutenção dos bots — e a de maior risco (sem portal vivo).

### Pontos fortes a preservar (não refatore)
- Regras puras isoladas (indeed_regras, market_keywords, cv_checks) com rede de
  100+ testes — o padrão a espalhar, não a quebrar.
- Anti-alucinação por código (citations literais, grounding de ortografia) —
  mais forte que qualquer prompt.
- `relatorio` atômico + lock (acrescido nesta sessão) e single-flight do
  pipeline — a concorrência está cuidada.
- JSearch sem texto puro (hash+prefixo) e whitelist do `.env` do apply.

## 2. Alvo (o que "refator completo" significa aqui)

- **Manutenibilidade**: 1 seam por conceito (credenciais LLM, UI kit, wizard),
  módulos < 500 linhas, zero duplicação de primitivas.
- **Performance**: request de CV ≤ 1 abertura de PDF + prompts em memória;
  cv-fit com cache; pipeline de mercado com progresso visível.
- **Segurança**: contrato de credenciais em 1 lugar (fácil de auditar),
  progresso em disco (estado durável), doc de ameaças (auth/PII) explícito.
- **Regra de ouro**: nenhum contrato público (rotas, UI, bots, testes) muda
  sem teste; cada fase verde na suíte completa.

## 3. Roadmap em fases

### F1 — Resolver único de credenciais LLM (alto valor / risco baixo)
- `llm_core` vira o dono: `resolve_credentials(tool, provider_id, form_key, form_url, form_model) -> (client, key, model, base)` com as 2 políticas atuais como parâmetro `estrito: bool` (CV/LinkedIn = estrito 404/400; mercado = permissivo, documentado).
- `cv_helpers._resolver_credenciais_llm` e os 2 blocos inline **viram delegações** (o nome continua exportado — patch targets dos testes intactos).
- Novo teste: "mudar a regra em 1 lugar afeta as 4 rotas".
- Risco: baixo-fácil. ~1h.

### F2 — Performance do fluxo CV (alto valor / risco baixo)
- Cache de prompt files por `(caminho, mtime)` (import-level no `cv_prompts`/rotas).
- Extração de PDF em **1 abertura** (PyMuPDF já dá text+links+páginas; só usa o fallback se o PyMuPDF falhar).
- cv-fit: cache em disco `market_fit_cache.json` invalidado por `max(extracted_at)` da base + hash do texto do CV (re-request idêntico = 0 recomputos).
- Risco: baixo (testes de performance novos medem aberturas de arquivo via mock).

### F3 — UI kit único no frontend (valor médio / risco médio)
- Mover as primitivas de `linkedin.tsx`/`api-settings.tsx` para `components/ui/` (onde `curriculo/ui.tsx` virar a fonte), manter classes Tailwind idênticas; `scoreTone` só onde semântica é a mesma (o front agent documentou 3 variantes de opacidade — preservar).
- Gate: `test_accessibility.py` + build + diff visual manual (sem regressão de cor/contraste — a11y test cobre o mínimo).
- Risco: visual. Fazer em PR próprio.

### F4 — Progresso do pipeline de mercado (valor médio / risco baixo)
- Tabela `market_pipeline_runs` (id, status, estágio, vagas_lidas, vagas_analisadas, atualizado_em) escrita pelo pipeline em cada estágio; endpoint `GET /api/market/progress` (leitura simples); front mostra estágios em vez de spinner cego.
- Migração idempotente no padrão do projeto (`ALTER TABLE` com guard).
- Risco: baixo. ~2h.

### F5 (roadmap, fora desta sessão) — Wizard engine compartilhada dos bots
- Generalizar pagelens p/ gupy/sólides/infojobs por **porta de seleção** (cada bot mantém seus seletores específicos, a engine é a mesma).
- Pré-requisito: teste de replay com gravações DOM (falta infra de fixture de página — hoje só há fake duck-typed).
- Risco: alto sem portal vivo — exige dry-run massivo + sua validação real.

### F6 (roadmap, fora desta sessão) — Endurecimento
- Auth opcional por token (modo `TRIVOR_AUTH_TOKEN`): muda o modelo de ameaça (hoje: só localhost confiado).
- Criptografia de sessões/`config.yaml` (Fernet, key em env) — quebra bots existentes até migrar; planejar migração automática no boot.
- Docker multi-stage + non-root (o bind-mount de `/app/data` complica; documentar trade-off).

## 4. Ordem de execução desta sessão
F1 → F2 → (F4 se o tempo permitir) → F3 em PR próprio. Cada fase: suíte
completa + lint + build + commit + `mark-verified`.
