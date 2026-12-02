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
    def __init__(self, visible=True, enabled=True):
        self.visible = visible
        self.enabled = enabled
        self.clicked = 0
        self.filled = None
        self.selected = None
        self.scrolled = 0

    def is_visible(self):
        return self.visible

    def is_enabled(self):
        return self.enabled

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


def test_selenium_clicar_hook_substitui_click_cru():
    """Indeed injeta o SEU _click (scroll + fallback JS + engole exceções):
    o el.click() cru da engine NÃO roda quando o hook existe."""
    from selenium.webdriver.common.by import By

    el = FakeEl(visible=True)
    driver = FakeDriver({(By.CSS_SELECTOR, "#btn"): el})
    passo = WizardStep(["#btn"], nome="btn")
    r = executar_passo_selenium(driver, passo, resgatar=_resgatar_nada, clicar=lambda d, e: True)
    assert r.found and r.via == "native"
    assert el.clicked == 0  # o hook substituiu o clique cru


def test_selenium_clicar_hook_falhou_passo_nao_concluiu():
    from selenium.webdriver.common.by import By

    el = FakeEl(visible=True)
    driver = FakeDriver({(By.CSS_SELECTOR, "#btn"): el})
    passo = WizardStep(["#btn"], nome="btn")
    r = executar_passo_selenium(driver, passo, resgatar=_resgatar_nada, clicar=lambda d, e: False)
    assert not r.found and r.el is el  # achou, mas o clique do bot falhou


def test_selenium_aguardar_ao_pos(monkeypatch):
    """mesma semântica do hook de espera no Selenium (Indeed: jitter 1.5–2.5s).
    `aguardar_ao_pós` é um campo do WizardStep (não parâmetro da engine)."""
    from selenium.webdriver.common.by import By

    el = FakeEl(visible=True)
    driver = FakeDriver({(By.CSS_SELECTOR, "#btn"): el})
    dormidos = []
    monkeypatch.setattr("time.sleep", lambda s: dormidos.append(s))
    passo = WizardStep(
        ["#btn"],
        nome="btn",
        delay_pós_segundos=9,
        aguardar_ao_pós=lambda d: dormidos.append("hook"),
    )
    executar_passo_selenium(driver, passo, resgatar=_resgatar_nada)
    assert dormidos == ["hook"]  # hook substituiu o sleep fixo


def test_precisa_enabled_desabilitado_nao_vence_nativo():
    """Botão desabilitado (validação em andamento) NÃO é aceito quando
    precisa_enabled=True — o próximo seletor visível+hábil é a tentativa
    certa (caso Sólides). Sem o flag, o mesmo elemento venceria."""
    desab = FakeEl(visible=True, enabled=False)
    hab = FakeEl(visible=True, enabled=True)
    page = FakePage({"#desab": desab, "#hab": hab})
    passo = WizardStep(["#desab", "#hab"], nome="avancar", precisa_enabled=True)
    r = executar_passo(page, passo, resgatar=_resgatar_nada)
    assert r.found and hab.clicked == 1 and desab.clicked == 0


def test_sem_precisa_enabled_desabilitado_vence():
    """Comportamento padrão (outros bots): desabilitado ainda vence se
    visível — a engine não muda a semântica de quem não pede."""
    desab = FakeEl(visible=True, enabled=False)
    page = FakePage({"#desab": desab})
    passo = WizardStep(["#desab"], nome="click")
    r = executar_passo(page, passo, resgatar=_resgatar_nada)
    assert r.found and desab.clicked == 1


def test_delay_pos_segundos_aplica_espera(monkeypatch):
    """delay_pós_segundos: a engine dorme após a ação (espera humana do
    Sólides). Isola o sleep pós-ação (espera_ms=0 no nativo) e confere
    que o valor configurado é o usado — não o default de 0.3s da busca."""
    el = FakeEl(visible=True)
    page = FakePage({"#b": el})
    dormidos = []
    monkeypatch.setattr("time.sleep", lambda s: dormidos.append(s))
    passo = WizardStep(["#b"], nome="b", delay_pós_segundos=2)
    executar_passo(page, passo, resgatar=_resgatar_nada, espera_ms=0)
    # espera_ms=0 no nativo + delay_pós=2 → um único sleep de 2s
    assert dormidos == [2]


def test_aguardar_ao_pos_tem_prioridade_sobre_delay(monkeypatch):
    """O hook do bot (seu próprio `esperar`, com jitter/config) vence o
    sleep fixo da engine — é assim que cada bot preserva a timing humana
    exata que tinha antes da F5."""
    el = FakeEl(visible=True)
    page = FakePage({"#b": el})
    dormidos = []
    monkeypatch.setattr("time.sleep", lambda s: dormidos.append(s))
    chamou_hook = []
    passo = WizardStep(
        ["#b"],
        nome="b",
        delay_pós_segundos=9,  # deveria dormir 9s se o hook não existisse
        aguardar_ao_pós=lambda p: chamou_hook.append(p),
    )
    executar_passo(page, passo, resgatar=_resgatar_nada, espera_ms=0)
    assert dormidos == []  # hook substitui o sleep fixo — a engine não dorme
    assert chamou_hook == [page]  # o hook do bot rodou com a página


def test_precisa_enabled_selenium():
    """mesma semântica do flag no caminho Selenium (nerdin/indeed)."""
    from selenium.webdriver.common.by import By

    hab = FakeEl(visible=True, enabled=True)
    desab = FakeEl(visible=True, enabled=False)
    driver = FakeDriver(
        {
            (By.CSS_SELECTOR, "#desab"): desab,
            (By.CSS_SELECTOR, "#hab"): hab,
        }
    )
    passo = WizardStep(["#desab", "#hab"], nome="av", precisa_enabled=True)
    r = executar_passo_selenium(driver, passo, resgatar=_resgatar_nada)
    assert r.found and hab.clicked == 1 and desab.clicked == 0
