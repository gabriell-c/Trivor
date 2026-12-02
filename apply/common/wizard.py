"""Wizard — porta de seleção compartilhada para os steps dos bots de apply.

A F5 do roadmap: cada bot mantém os SELETORES específicos do site dele,
mas a ENGINE de "tentar os seletores → resgatar com LLM → agir" é a mesma
para todos (o que o Indeed já usava via pagelens; agora generalizado).

Modelo:
  - `WizardStep` é o CONTRATO declarativo de um step: os seletores nativos
    do bot + o objetivo/regras (usados só no resgate LLM) + o `chamar` do
    próprio bot (cada bot usa sua cadeia de provedores) + hooks.
  - `executar_passo` executa esse step na página, NUNCA levanta:
      1. tenta cada seletor nativo (query_selector + is_visible + scroll)
      2. falhou todos e `chamar` existe → resgata via engine LLM
         (delegado a `resgatar`, que por padrão é pagelens.achar_pw)
      3. ainda nada → opcional `pausar()` (um humano corrige à mão)
    devolve `WizardResult(found, via, el)` — `via` diz COMO achou
    ('native' | 'llm' | 'none'): diagnóstico para saber se o portal mudou.

Preservação de comportamento:
  - `chamar=None` (sem resgate LLM) → só tenta os seletores nativos, na
    ordem, com scroll+espera+clique: IDENTICO ao `clicar_botao` de hoje.
    É o caso de quem roda sem provedor LLM cadastrado — o bot age como
    sempre agiu, só agora pela porta comum.
  - O resgate LLM é a ÚLTIMA chance, não a primeira: só roda quando TODOS
    os seletores do bot falharam. E é sempre try/except (resgate falhou ≠
    step falhou — o step só falha de verdade se nenhum caminho achou o
    elemento).

Duck-typing (não importa playwright/selenium no módulo — como pagelens):
  Playwright: `page.query_selector(sel)` → ElementHandle(is_visible,
  scroll_into_view_if_needed, click, fill, select_option).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

# ═══════════════════════ Contrato do step ═══════════════════════


@dataclass
class WizardStep:
    """Um step de wizard, declarado pelo bot com os SEUS seletores.

    - `seletores`: lista de seletores CSS/XPath que o bot conhece. A engine
      os tenta em ordem (o primeiro visível vence). É o que o site hoje
      responde; cada bot é dono dessa lista.
    - `objetivo`/`regras`: texto que vai ao LLM SOMENTE no resgate
      ("qual botão continua para o próximo passo?").
    - `chamar`: `(prompt, max_tokens) -> str | None` do próprio bot (Groq/
      Gemini/Mistral/config). None = sem resgate (comportamento puro).
    - `pausar`: opcional; `() -> None` chamado ANTES de agir quando um
      elemento foi encontrado — dá chance a um operador humano de intervir
      (ou o bot só loga).
    - `log`: opcional; recebe os passos do resgate para o log do bot.
    - `precisa_enabled`: quando True, o caminho NATIVO só aceita o
      seletor se o elemento está visível E habilitado (o Sólides tem
      botões disabled durante a validação; clicar num disabled não
      avança — o próximo seletor da lista é a tentativa correta).
    - `delay_pós_segundos`: espera fixa APÓS a ação (default 0.3s).
      Ignorado se `aguardar_ao_pós` está definido.
    - `aguardar_ao_pós`: hook `(página) -> None` chamado APÓS a ação,
      em vez do sleep fixo. É onde o bot injeta o SEU `esperar`
      (com jitter anti-bot / escala de config): o Sólides dorme ~2s com
      variação, o Nerdin ~3s pela config — preservar a timing humana
      exata de cada bot, que a engine não deve redefinir.
    """

    seletores: list
    objetivo: str = ""
    regras: str = ""
    chamar: Callable | None = None
    pausar: Callable[[], None] | None = None
    log: Callable[[str], None] | None = None
    nome: str = ""
    precisa_enabled: bool = False
    delay_pós_segundos: float = 0.3
    aguardar_ao_pós: Callable | None = None


@dataclass
class WizardResult:
    """Veredito de um `executar_passo`. `via` = como o elemento foi achado:
    'native' (seletor do bot), 'llm' (resgate), 'none' (nada). O bot decide
    o que fazer quando `found` é False — a engine NUNCA decide por ele."""

    found: bool
    via: str
    el: object = None
    erro: str = ""


# ═══════════════════════ Engine (Playwright) ═══════════════════


def _encontrar_nativo(page, seletores: list, espera_ms: int = 0, precisa_enabled: bool = False):
    """Procura o 1º seletor visível (query_selector + is_visible + scroll),
    na ordem. Mesma semântica do clicar_botao dos bots — devolve o
    ElementHandle pronto para agir ou None. O caminho NATIVO é imediato
    (`espera_ms=0` por padrão): o pacing humano é dono do BOT, via
    `aguardar_ao_pós`/`delay_pós_segundos` — a engine não adiciona espera
    própria. Com `precisa_enabled`, um elemento desabilitado NÃO vence
    (o próximo seletor da lista é a tentativa certa — é o caso do Sólides,
    cujo botão de avanço fica disabled na validação)."""
    for sel in seletores or []:
        try:
            el = page.query_selector(sel)
            if (
                el
                and el.is_visible()
                and (
                    not precisa_enabled
                    or getattr(el, "is_enabled", None) is None
                    or el.is_enabled()
                )
            ):
                el.scroll_into_view_if_needed()
                if espera_ms:
                    time.sleep(espera_ms / 1000.0)
                return el
        except Exception:
            continue
    return None


def executar_passo(
    page,
    passo: WizardStep,
    acao: str = "click",
    *,
    resgatar: Callable | None = None,
    espera_ms: int = 0,
) -> WizardResult:
    """Executa um `WizardStep` na página Playwright. NUNCA levanta.

    1. Seletores nativos (query_selector; 1º visível vence). O caminho
       nativo é imediato (`espera_ms=0`): o pacing é do bot (via
       `aguardar_ao_pós`), não da engine.
    2. Sem nativo e `passo.chamar` → resgate LLM (delegado a `resgatar`,
       padrão `pagelens.achar_pw`). O resgate é try/except: falhou, segue.
    3. Encontrei → `pausar()` (se houver) → executo `acao` ('click',
       'fill', 'select_option') → WizardResult(True, via, el).
    4. Nada → WizardResult(False, 'none').

    `resgatar` injetável p/ teste (default: importa pagelens.achar_pw no
    uso — mantém o módulo sem dependência de browser no import)."""

    def diz(msg: str) -> None:
        if passo.log:
            passo.log(msg)

    # 1. native
    el = _encontrar_nativo(
        page, passo.seletores, espera_ms=espera_ms, precisa_enabled=passo.precisa_enabled
    )
    via = "native" if el else ""

    # 2. resgate LLM (só se ainda não achou, e se o bot tem LLM)
    if el is None and passo.chamar is not None:
        try:
            if resgatar is not None:
                el = resgatar(page, passo, passo.chamar, passo.log)
            else:
                from common import pagelens

                el = pagelens.achar_pw(
                    page,
                    [],  # nativos já falharam acima — só o resgate, sem retry
                    passo.objetivo,
                    passo.regras,
                    passo.chamar,
                    passo.log,
                )
            if el is not None:
                via = "llm"
        except Exception as exc:  # resgate é última chance: falha não derruba
            diz(f"    [wizard] resgate LLM falhou (step {passo.nome}): {exc}")

    if el is None:
        return WizardResult(False, "none", None, "nenhum seletor nem resgate achou o elemento")

    # 3. ação (pausar dá chance a humano de intervir)
    try:
        if passo.pausar:
            passo.pausar()
        if acao == "click":
            el.click()
        elif acao == "fill":
            el.fill(getattr(passo, "valor", ""))
        elif acao == "select_option":
            el.select_option(getattr(passo, "valor", ""))
        else:
            raise ValueError(f"wizard: ação desconhecida '{acao}'")
        # Espera pós-ação: o HOOK do bot (seu próprio `esperar`, com jitter
        # anti-bot / escala de config) tem prioridade; senão, o sleep fixo.
        if passo.aguardar_ao_pós is not None:
            passo.aguardar_ao_pós(page)
        elif passo.delay_pós_segundos:
            time.sleep(passo.delay_pós_segundos)
    except Exception as exc:
        diz(f"    [wizard] ação '{acao}' falhou no step {passo.nome}: {exc}")
        return WizardResult(False, "none", None, f"ação '{acao}' falhou: {exc}")

    diz(f"    [wizard] step '{passo.nome or passo.seletores[0]}' via {via or 'native'}")
    return WizardResult(True, via, el)


# ═══════════════════════ Engine (Selenium) ═══════════════════


def executar_passo_selenium(
    driver,
    passo: WizardStep,
    acao: str = "click",
    *,
    resgatar: Callable | None = None,
    clicar: Callable | None = None,
) -> WizardResult:
    """Mesma porta, para bot Selenium (Indeed). Nativo via
    `driver.find_element`; resgate por padrão `pagelens.achar`.

    `clicar` (opcional): `(driver, el) -> bool|None` — substitui o
    `el.click()` simples. É assim que o Indeed injeta o SEU `_click`
    (scroll + JS fallback + engole exceções) em vez do clique cru. Retorna
    False → passo não concluiu (elemento achou mas o clique falhou)."""
    from selenium.webdriver.common.by import By

    def diz(msg: str) -> None:
        if passo.log:
            passo.log(msg)

    el = None
    for sel in passo.seletores or []:
        por, valor = (
            (By.XPATH, sel) if sel.strip().startswith(("//", "(")) else (By.CSS_SELECTOR, sel)
        )
        try:
            el = driver.find_element(by=por, value=valor)
            visivel = el and el.is_displayed()
            habilitado = not passo.precisa_enabled or getattr(el, "is_enabled", lambda: True)()
            if visivel and habilitado:
                break
            el = None
        except Exception:
            el = None
    via = "native" if el else ""

    if el is None and passo.chamar is not None:
        try:
            if resgatar is not None:
                el = resgatar(driver, passo, passo.chamar, passo.log)
            else:
                from common import pagelens

                el = pagelens.achar(
                    driver,
                    [],
                    passo.objetivo,
                    passo.regras,
                    passo.chamar,
                    passo.log,
                )
            if el is not None:
                via = "llm"
        except Exception as exc:
            diz(f"    [wizard] resgate LLM falhou (step {passo.nome}): {exc}")

    if el is None:
        return WizardResult(False, "none", None, "nenhum seletor nem resgate achou o elemento")

    try:
        if passo.pausar:
            passo.pausar()
        if clicar is not None:
            if not clicar(driver, el):
                return WizardResult(False, via, el, "clicar do bot retornou False")
        else:
            el.click()
        # Espera pós-ação: hook do bot (seu `esperar`, com jitter/config)
        # tem prioridade; senão, o sleep fixo. (mesma semântica do Playwright)
        if passo.aguardar_ao_pós is not None:
            passo.aguardar_ao_pós(driver)
        elif passo.delay_pós_segundos:
            time.sleep(passo.delay_pós_segundos)
        diz(f"    [wizard] step '{passo.nome or passo.seletores[0]}' via {via or 'native'}")
    except Exception as exc:
        return WizardResult(False, "none", None, f"click falhou: {exc}")
    return WizardResult(True, via, el)


__all__ = ["WizardResult", "WizardStep", "executar_passo", "executar_passo_selenium"]
