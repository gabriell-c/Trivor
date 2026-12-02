# PLAN — F5: wizard engine compartilhada (porta de seleção)

## Objetivo
Entregar a engine F5 do roadmap: `common/wizard.py` — porta de seleção
genérica para steps de wizard (seletores do bot + resgate LLM opcional
via pagelens), e migrar o wizard do Gupy (o mais hardcoded dos 5) com
comportamento preservado (idêntico com LLM desligado). Os outros 3 bots
ficam com o padrão documentado para migração com portal vivo.

## Pressupostos
- Pagelens JÁ é a engine de resgate (achar/achar_pw) — F5 não recria,
  apenas adiciona a camada de "porta de seleção" (WizardStep + pausar +
  nunca-levanta) por cima.
- O Gupy tem `config` em `candidatar_vaga_gupy` (únicos pontos onde o
  resgate pode ser ligado); as etapas isoladas (`etapa_*`) não têm →
  recebem `chamar` opcional (default None = comportamento de hoje).
- Sem portal vivo nesta sessão: a rede de segurança é a suíte de 576 +
  novos testes de fake-page + dry-run do usuário.

## Alcance
1. `apply/common/wizard.py`: WizardStep, avancar_pw (query imediata p/
   comportamento idêntico a clicar_botao; modo wait delega a achar_pw),
   avancar_selenium (wrapper de pagelens.achar p/ nerdin/indeed),
   resgate LLM SEMPRE try/except (resgate falhou ≠ step falhou).
2. `apply/gupy.py`: clicar_botao delega a wizard (sem chamar → byte-for-byte);
   candidatar_vaga_gupy liga o resgate via lambda que pontifica
   gupy_ia._chamar_llm (assina (prompt, config, contexto...)); sites
   1133/1364/1338/etapas ganham `chamar` opcional.
3. `tests/test_wizard.py`: fake-page cobrindo sel hit/miss, resgate ok,
   LLM garbage, LLM crash (nunca levanta), modo wait, pausar injetado.
4. docs/REFATOR_ROADMAP.md: F5 → engine entregue + gupy migrado;
   solides/infojobs/nerdin documentado como migração de 1 linha cada
   (mesmo padrão, exigindo validação em portal).

## Riscos
- WizardStep duplicando achar_pw → mitigado: wizard só adiciona a porta
  (query-imediato + pausar + nunca-levanta); o resgate É o pagelens.
- Clique em elemento errado após resgate → resgate só roda se TODOS os
  seletores do bot falharam (última chance, não primeira); pausar()
  injetado dá chance ao usuário de corrigir.
- Gupy: se config sem provedor LLM → chamar devolve None → resgate é
  no-op (fallback local do gupy_ia) → comportamento de hoje.

## Testes
1. `pytest tests/test_wizard.py` (novo) — 12+ casos de fake-page
2. Suíte completa (576) in-process + com server
3. `ruff check/format apply/ tests/`
4. `node senior-gate mark-verified`
5. (usuário) dry-run do Gupy com TRIVOR_LOGIN_ONLY / cota 0 em portal
   vivo — a validação que só o portal dá
