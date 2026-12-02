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

### F1 ✅ — Resolver único de credenciais LLM (alto valor / risco baixo)
- `llm_core.resolve_llm_credentials(tool, provider_id, form_key, form_url, form_model, strict)`
  é o dono (commit `a88c521`). As 2 políticas viram o parâmetro `strict`
  (CV = estrito 404/400; mercado/linkedin = permissivo, documentado).
- `cv_helpers._resolver_credenciais_llm` + os 2 blocos inline de
  market/linkedin **viram delegações** (os nomes que os testes patcham
  seguem exportados — zero mudança de contrato).
- Teste: `tests/test_llm_seam.py` (10 casos) — "mudar a regra em 1 lugar
  afeta todas as rotas" (tabela `_BLOCKED_USED_FOR` é a única fonte).

### F2 ✅ — Performance do fluxo CV (alto valor / risco baixo)
- `llm_core.ler_prompt()` cacheia `knowledge/*.md` por mtime — cada
  análise de CV re-abria 5 prompt files do disco por request; agora lê
  1× e invalida só quando o mtime muda (commit `447de7e`).
- cv-fit: cache em memória `OrderedDict` (teto 16) no `cv_routes`,
  chave = hash do CV + assinatura da base (`nº de vagas + max
  extracted_at`); o loop O(vagas × termos) roda só no miss.
- Teste: `test_cv_fit_cache_hit_and_invalidation` (hit no 2º request +
  invalidação quando a base muda).
- Fica para o próximo ciclo: abertura única do PDF (hoje o PyMuPDF é
  aberto até 5× no happy path) — ganho menor que o cache do ranking.

### F3 ✅ completo — Kit de UI canônico + cores unificadas
- **Diagnóstico**: as 3 ferramentas tinham dialetos visuais **propósitos**
  (linkedin: PrimaryBtn azul-600; currículo: indigo-600).
- Entregue na estrutura (11f8f77): barrel `components/ui` (fonte
  canônica de import; mercado.tsx migrou de 5 imports p/ 1), dedup do
  Kbd + EASE, documentação das variantes intencionais.
- **Unificação de cores (entregue, 2026-12 — decisão do usuário)**: o
  accent do app convergiu em **indigo** (o canônico do kit) e o `TONE`
  virou 1 fonte: `curriculo/ui.tsx` ganhou as cores semânticas faltantes
  (`cyan`, `slate`) e linkedin.tsx + logs/page.tsx importam `TONE` do
  barrel (aliases locais `green`→emerald, `red`→rose; zero cópia).
  Varrida accent azul→indigo em linkedin, logs, api-settings, dashboard
  e mercado: CTA/focus/dropdown/statcards. O que ficou de propósito:
  - variantes **estruturais** (Kbd h-6 do api-settings, StatusPill de
    conexão, Card com overflow-hidden do linkedin) — são forma, não cor.
  - cores de **marca** (OpenAI=emerald, Anthropic=orange, custom=purple)
    e cores **semânticas** de status (emerald=ok, amber=lento, rose=erro,
    blue=GET/3xx nos logs) — não são accent.
- Gate: tsc 0 · build 0 · lint 0 errors · a11y 10/10 · grep final:
  zero `blue-*` nas 5 telas (só no dicionário canônico do kit).

### F4 ✅ — Progresso do pipeline de mercado (valor médio / risco baixo)
- Tabela `market_pipeline_runs` (estágio + contadores por run) criada no
  `init_market_db` (commit `264365e`); o pipeline atualiza
  `coleta → precos → analise → agregacao → done` com contadores.
- `GET /api/market/progress` (leitura; front faz poll a cada 4s) + card
  ao vivo no `mercado.tsx` (estágio + "IA analisando X/Y vagas").
- Estado "live" só enquanto running ou finalizado há <2h; progresso é
  fault-tolerant (falha de escrita nunca derruba a análise).

### F5 ✅ engine — Wizard engine compartilhada dos bots
- **Diagnóstico (o que a análise encontrou)**: os 5 bots JÁ usavam
  `pagelens` nas partes difíceis (`tratar_bloqueio_pw`, `achar_pw`,
  detectar "enviado"). O que ainda era 100% hardcoded era o **wizard de
  etapas** (botões de "continuar/avançar/salvar") — cada bot com sua
  `clicar_botao`/query_selector em cascata.
- Entregue (neste ciclo):
  - `apply/common/wizard.py` — porta de seleção genérica:
    `WizardStep` (seletores do bot + objetivo/regras + LLM do bot +
    hooks), `executar_passo` (Playwright) e `executar_passo_selenium`.
    Sem `chamar` (LLM desligado) → comportamento **idêntico** ao de
    antes; com `chamar`, o resgate LLM só dispara quando **todos** os
    seletores do bot falharam (última chance), sempre try/except —
    resgate que falhou nunca derruba o step. `precisa_enabled`,
    `delay_pós_segundos` e o hook `aguardar_ao_pós` preservam a semântica
    de cada bot (Sólides: botão disabled não avança; a espera humana é o
    próprio `esperar` de cada bot — jitter anti-bot/config —, não um
    sleep fixo da engine).
  - `apply/gupy.py` — `clicar_botao` delega à engine (fachada mantém a
    assinatura de antes); o avanço genérico de etapas em
    `candidatar_vaga_gupy` liga o resgate via o roteador LLM do Gupy.
  - `apply/solides.py` — `_tentar_avancar` (a cascata de `query_selector`
    dos 6 botões de avanço) vira um `WizardStep` com `precisa_enabled` +
    `chamar_llm` do Sólides; o diagnóstico de botões/campos no `return
    False` é mantido.
  - `apply/nerdin.py` — o submit `#btn-enviar-candidatura` + resgate
    `achar_pw` (que antes era 2 ramos com a verificação de "enviado"
    duplicada) vira 1 `WizardStep` + 1 veredito LLM; comportamento
    preservado.
  - `apply/infojobs.py` — o botão de concluir KQ
    (`#btnKillerQuestionsAccept`) vira `WizardStep` com o `_chamar_resgate`
    do próprio bot.
  - `apply/indeed.py` — a estratégia 5 de `clicar_continuar` (resgate
    `pagelens.achar`, antes chamado direto) passa pela porta
    `executar_passo_selenium` (mesma engine dos 4 Playwright, com o
    `clicar` + `aguardar_ao_pós` injetados: o `_click` e o jitter de
    1.5–2.5s do Indeed). As estratégias 1–4 (heurísticas do site) são
    preservadas intactas — só a porta de resgate muda de chamada direta
    para a engine compartilhada.
  - `tests/test_wizard.py` — 22 casos de fake-page (nativo hit/miss,
    resgate ok/nada/crash, `chamar=None` idêntico, fill/select, pausar,
    `precisa_enabled`, `delay_pós_segundos`, `aguardar_ao_pós`,
    `clicar` hook no Selenium).
- **Fica para o próximo ciclo (validação em portal vivo)**: os 5 bots
  foram migrados para a MESMA porta de seleção (4 Playwright +
  Indeed/Selenium), mas NENHUM foi validado contra os portais reais
  nesta sessão (impossível sem login vivo) — o resgate é opt-in por
  bot e o fallback é o fluxo clássico exato. Precisa de dry-run
  massivo + validação real do usuário.

### F6 — Endurecimento (entregue em 3 blocos opt-in, off por padrão)
- **F6a ✅ Auth opcional por token**: `TRIVOR_AUTH_TOKEN` ativa Bearer/
  `X-Trivor-Token` em todas as rotas (allowlist health/docs/assets);
  sem a variável, no-op total. Backend: `backend/auth.py` + middleware
  antes do CORS (401 carrega o header de CORS; preflight nunca exige
  token). Front: `lib/api.ts` expõe `apiFetch` (injeta `X-Trivor-Token`
  a partir de `NEXT_PUBLIC_TRIVOR_TOKEN` em build) e os 25 fetches do
  app usam. Wiring em `.env.example` + docker-compose + Dockerfile.
- **F6b ✅ Docker multi-stage + non-root**: backend (build gcc/g++ →
  runtime enxuto, `USER appuser` uid 1000) e frontend (build → runtime
  s/ fonte, `USER node`). Verificado: `docker build` + `docker run` →
  `uid=1000`, `/health` 200, os 2 `.db` criados/escritos como appuser
  no `/app/data`. Trade-off do bind-mount documentado no Dockerfile
  (host expõe `./data` com uid 1000, ou usa volume nomeado).
- **F6c ✅ Criptografia Fernet opt-in**: `apply/common/segredo.py`
  (standalone, cryptography tardia). Sem `TRIVOR_FERNET_KEY` → no-op
  (plaintext, zero mudança); com → `config.yaml` e sessões dos bots
  (indeed pkl, solides json) cifram em disco (`TRIV1:` prefixo,
  migração gradual: plaintext antigo lê ok, re-cifra na gravação;
  cifrado + chave ausente = erro claro, não lixo). 8 leituras de
  config.yaml nos bots + writer da UI (`apply_admin`) + sessões
  (write/leitura do Indeed pickle + save/hydrate do storage_state do
  Sólides). **Documentado**: o `apply/.env` continua em plaintext
  (o mecanismo de carga dos bots lê via python-dotenv; criptografá-lo
  exigiria hidratação no boot de cada processo — próximo passo,
  modelagem de ameaça a decidir).

## 4. Estado de execução
- **TODAS as fases F1–F6 foram entregues** — cada uma com suíte
  completa verde + lint + build + commit + `mark-verified`:
  - **F1 ✅** (a88c521) · **F2 ✅** (447de7e) · **F4 ✅** (264365e)
  - **F3 ✅ completo** (11f8f77 estrutura: barrel + dedup Kbd/EASE;
    unificação de cores no commit atual: accent único **indigo** +
    `TONE` em 1 fonte no kit, varrida azul→indigo em 5 telas).
  - **Abertura única do PDF** (item adiado do F2) ✅ — 9016bc5
  - **F5 ✅** (1936b00 engine + Gupy · 657aef9 Sólides/InfoJobs/Nerdin ·
    7c93c5c Indeed) — 5/5 bots na porta de seleção; 22 testes fake-page.
  - **F6 ✅** (3 blocos opt-in, off por padrão): F6a auth por token
    (8319fe5) · F6b Docker multi-stage + non-root (09aa358) · F6c
    criptografia Fernet opt-in (2f08e4c).
- **Sobras (não bloqueantes — decisão/validação do usuário):**
  validar F5 em portal vivo (dry-run massivo, sem provider o fallback é
  o fluxo clássico exato); criptografar `apply/.env` (exigiria
  hidratação no boot); validar o `chown ./data 1000` no Linux
  (trade-off do F6b).
- Regressões descobertas pela CI e corrigidas: `is_process_alive` com
  zumbio no Linux (7cc8348) + fixture PII-free do apply no job de testes
  (179fcd2) + Next 16.4.6 (1d81592).
