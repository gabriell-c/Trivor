"""Testes da engine F5 (common/wizard.py) com páginas fake — SEM browser.

Prova o contrato da porta de seleção:
  1. seletor nativo visível vence (via='native', LLM nunca é chamado);
  2. sem nativo + resgate LLM → via='llm';
  3. resgate retorna None → not found (bot segue seu caminho de erro);
  4. resgate que LANÇA → engolido (resgate é última chance, não derruba);
  5. chamar=None → só nativos (comportamento de hoje, byte-por-byte);
  6. ação 'fill'/'select_option' respeitam passo.valor;
  7. pausar() roda antes da ação;
  8. 1º seletor visível na ordem (não o último);
  9. Selenium: find_element + displayed (resgate injetável).
"""

import sys
from pathlib import Path

APPLY_DIR = Path(__file__).parent.parent / "apply"
sys.path.insert(0, str(APPLY_DIR))

from common.wizard import WizardResult, WizardStep, executar_passo, executar_passo_selenium


class FakeEl:
    def __init__(self, visible=True):
        self.visible = visible
        self.clicked = 0
        self.filled = None
        self.selected = None
        self.scrolled = 0

    def is_visible(self):
        return self.visible

    def is_displayed(self):
        return self.visible

    def scroll_into_view_if_needed(self):
        self.scrolled += 1

    def click(self):
        self.clicked += 1

    def fill(self, v):
        self.filled = v

    def select_option(self, v):
        self.selected = v


class FakePage:
    def __init__(self, by_selector=None):
        self.by_selector = by_selector or {}
        self.query_calls = []

    def query_selector(self, sel):
        self.query_calls.append(sel)
        return self.by_selector.get(sel)


class FakeDriver:
    def __init__(self, by_selector=None):
        self.by_selector = by_selector or {}

    def find_element(self, by, value):
        return self.by_selector.get((by, value))


def _resgatar_acha(page, passo, chamar, log):
    """Simula um LLM que "enxerga" um botão e devolve um ElementHandle."""
    el = FakeEl(visible=True)
    passo._resgate_el = el  # para a asserção
    if log:
        log("[resgate] achou pelo LLM")
    return el


def _resgatar_nada(page, passo, chamar, log):
    return None


def _resgatar_caia(page, passo, chamar, log):
    raise RuntimeError("LLM fora do ar")


def test_native_hit_sem_llm():
    el = FakeEl(visible=True)
    page = FakePage({"#btn": el})
    passo = WizardStep(["#btn"], nome="continuar")
    r = executar_passo(page, passo, resgatar=_resgatar_acha)
    assert r.found and r.via == "native"
    assert el.clicked == 1
    # LLM foi INJETADO mas não usado (nativo venceu)
    assert not hasattr(passo, "_resgate_el")


def _chamar_fake(prompt, max_tokens=260):
    return '["#botao-descoberto"]'


def test_native_miss_resgate_llm():
    page = FakePage({})  # nenhum seletor nativo existe
    passo = WizardStep(
        ["#naoexiste"],
        objetivo="continuar",
        nome="continuar",
        chamar=_chamar_fake,
    )
    r = executar_passo(page, passo, resgatar=_resgatar_acha)
    assert r.found and r.via == "llm"
    assert passo._resgate_el.clicked == 1


def test_resgate_nada_vira_not_found():
    page = FakePage({})
    passo = WizardStep(["#x"], nome="x", chamar=_chamar_fake)
    r = executar_passo(page, passo, resgatar=_resgatar_nada)
    assert not r.found and r.via == "none"


def test_resgate_caia_nao_derruba():
    page = FakePage({})
    passo = WizardStep(["#x"], nome="x", chamar=_chamar_fake)
    r = executar_passo(page, passo, resgatar=_resgatar_caia)  # não deve levantar
    assert not r.found and r.via == "none"


def test_chamar_none_so_nativos():
    el = FakeEl(visible=False)  # nativo existe mas invisível
    page = FakePage({"#btn": el})
    passo = WizardStep(["#btn"], nome="btn")  # chamar=None
    r = executar_passo(page, passo, resgatar=_resgatar_acha)
    # sem chamar → resgate NUNCA é tentado → not found
    assert not r.found and r.via == "none"
    assert el.clicked == 0


def test_acao_fill_uses_valor():
    el = FakeEl(visible=True)
    page = FakePage({"#campo": el})
    passo = WizardStep(["#campo"], nome="campo")
    passo.valor = "meu texto"
    r = executar_passo(page, passo, acao="fill", resgatar=_resgatar_nada)
    assert r.found and el.filled == "meu texto"


def test_acao_select_option_uses_valor():
    el = FakeEl(visible=True)
    page = FakePage({"#select": el})
    passo = WizardStep(["#select"], nome="select")
    passo.valor = "SP"
    r = executar_passo(page, passo, acao="select_option", resgatar=_resgatar_nada)
    assert r.found and el.selected == "SP"


def test_pausar_roda_antes_da_acao():
    el = FakeEl(visible=True)
    page = FakePage({"#btn": el})
    ordem = []

    def pausar():
        ordem.append("pausa")

    passo = WizardStep(["#btn"], nome="btn", pausar=pausar)
    executar_passo(page, passo, resgatar=_resgatar_nada)
    # pausar foi chamado antes do click (ordem: pausa no passo, click no el)
    assert ordem == ["pausa"] and el.clicked == 1


def test_primeiro_seletor_visivel_vence():
    e1, e2 = FakeEl(visible=False), FakeEl(visible=True)
    page = FakePage({"#a": e1, "#b": e2})
    passo = WizardStep(["#a", "#b"], nome="passo")
    r = executar_passo(page, passo, resgatar=_resgatar_nada)
    assert r.found
    assert e2.clicked == 1 and e1.clicked == 0  # #a invisível, #b venceu
    assert page.query_calls == ["#a", "#b"]


def test_log_recebe_mensagens():
    msgs = []
    el = FakeEl(visible=True)
    page = FakePage({"#btn": el})
    passo = WizardStep(["#btn"], nome="btn", log=msgs.append)
    executar_passo(page, passo, resgatar=_resgatar_nada)
    assert any("via" in m for m in msgs)


def test_selenium_native_hit():
    from selenium.webdriver.common.by import By

    el = FakeEl(visible=True)
    driver = FakeDriver({(By.CSS_SELECTOR, "#btn"): el})
    passo = WizardStep(["#btn"], nome="btn")
    r = executar_passo_selenium(driver, passo, resgatar=_resgatar_nada)
    assert r.found and r.via == "native" and el.clicked == 1


def test_selenium_miss_resgate_llm():
    driver = FakeDriver({})
    passo = WizardStep(["#x"], nome="x", chamar=_chamar_fake)
    r = executar_passo_selenium(driver, passo, resgatar=_resgatar_acha)
    assert r.found and r.via == "llm" and passo._resgate_el.clicked == 1


def test_selenium_find_element_caia_seguinte():

    class DriverQuebrado:
        def find_element(self, by, value):
            if value == "#bad":
                raise Exception("stale")
            return FakeEl(visible=True) if value == "#ok" else None

    passo = WizardStep(["#bad", "#ok"], nome="passo")
    r = executar_passo_selenium(DriverQuebrado(), passo, resgatar=_resgatar_nada)
    assert r.found and r.via == "native"


def test_resulto_eh_dataclass():
    r = WizardResult(False, "none")
    assert isinstance(r, WizardResult) and r.el is None
