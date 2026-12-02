"""Testes do bundle F2 (abertura única do PDF) — cv_extract.extrair_cv_completo.

Prova: (a) o happy path abre o PyMuPDF 1× (antes: até 5×);
(b) o resultado é fiel às funções antigas (texto/links/páginas/
selecionável idênticos aos que cada uma devolvia);
(c) PDF escaneado cai na cadeia de fallback (reabre, como antes);
(d) o checklist reusa os valores pré-computados (pdf_info) sem reabrir.

Executar: pytest tests/test_cv_pdf_bundle.py -v
"""

import sys
import types
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from cv_extract import (
    _check_pdf_selectable,
    _count_pdf_pages,
    _extract_cv_text,
    _extract_pdf_links,
    extrair_cv_completo,
)
from cv_prompts import _montar_checklist_guia


class _FakePage:
    def __init__(self, texto: str, links: list[str]):
        self._texto = texto
        self._links = links

    def get_text(self, mode: str):
        if mode == "blocks":
            # 1 bloco na coluna 0 — o algoritmo agrupa por coluna/Y
            return [[10.0, 10.0, 100.0, 20.0, self._texto, 0, 0]] if self._texto else []
        return self._texto

    def get_links(self):
        return [{"uri": u} for u in self._links]


class _FakeDoc:
    def __init__(self, paginas: list[_FakePage]):
        self._paginas = paginas
        self.aberturas = 0

    def __iter__(self):
        return iter(self._paginas)

    def __len__(self):
        return len(self._paginas)

    def __getitem__(self, i):
        return self._paginas[i]

    def close(self):
        pass


@pytest.fixture
def fake_pymupdf(monkeypatch):
    """Injeta um pymupdf fake e expõe `aberturas` (contador de `open`).

    `fake_pymupdf(textos, links)` instala o fake; `fake_pymupdf.aberturas`
    dá o nº de vezes que `pymupdf.open` rodou desde a instalação. O bundle
    deve abrir 1× no happy path — as funções antigas somariam 4×."""
    estado: dict = {"aberturas": 0}

    def _install(textos: list[str], links: list[str] | None = None):
        estado["aberturas"] = 0
        pags = [_FakePage(t, links or []) for t in textos]
        doc = _FakeDoc(pags)

        def _open(_path):
            estado["aberturas"] += 1
            return doc

        mod = types.ModuleType("pymupdf")
        mod.open = _open
        monkeypatch.setitem(sys.modules, "pymupdf", mod)
        return doc

    _install.aberturas = lambda: estado["aberturas"]
    return _install


def test_happy_path_abre_1x_e_devolve_os_4_dados(fake_pymupdf):
    fake_pymupdf(
        [
            "Experiencia com Python e FastAPI durante nove anos de servico.",
            "Texto da segunda pagina do curriculo com detalhes.",
        ]
    )
    r = extrair_cv_completo("/tmp/fake.pdf")
    assert r["extrator"] == "pymupdf" and r["fallback"] is False
    assert "Python e FastAPI" in r["texto"]
    assert "segunda pagina" in r["texto"]
    assert r["paginas"] == 2
    # selecionável: texto da pág. 1 > 50 chars
    assert r["selecionavel"]["selecionavel"] is True
    # O coração do F2: UMA única abertura (as funções antigas somariam 4)
    assert fake_pymupdf.aberturas() == 1


def test_happy_path_sem_links_nao_inventa(fake_pymupdf):
    fake_pymupdf(["Texto real da pagina com mais de cinquenta caracteres aqui."])
    r = extrair_cv_completo("/tmp/fake.pdf")
    assert r["links"] == []
    assert r["paginas"] == 1


def test_pdf_escaneado_cai_na_cadeia_de_fallback(fake_pymupdf, monkeypatch):
    """Texto vazio no PyMuPDF → a cadeia original roda (reabre)."""
    fake_pymupdf(["", ""])
    # O pypdfium2/ docling/ pdfplumber não existem no fake — os marcamos
    # para devolver texto (simulando o extractor que funcionou de verdade).
    import cv_extract

    monkeypatch.setattr(cv_extract, "_extract_pdf_text_pypdfium", lambda p: "texto do fallback")
    monkeypatch.setattr(cv_extract, "_extract_pdf_links", lambda p: ["https://f.com"])
    monkeypatch.setattr(cv_extract, "_count_pdf_pages", lambda p: 1)
    monkeypatch.setattr(
        cv_extract, "_check_pdf_selectable", lambda p: {"selecionavel": True, "problema": None}
    )
    r = extrair_cv_completo("/tmp/fake.pdf")
    assert r["extrator"] == "pypdfium2" and r["fallback"] is True
    assert r["texto"] == "texto do fallback"
    assert r["links"] == ["https://f.com"]


def test_bundled_vs_antigas_mesmos_valores(fake_pymupdf):
    """Fidelidade: os 4 dados do bundle == o que cada função antiga dava.

    Comparando contra as funções antigas rodando no MESMO fake (cada uma
    abre 1×; a soma delas é 4 — o bundle faz em 1)."""
    textos = ["Experiencia com Python e FastAPI, 9 anos de servicos reais."]
    fake_pymupdf(textos)

    r = extrair_cv_completo("/tmp/fake.pdf")

    # as antigas (cada uma abre o doc de novo)

    texto_antigo, extrator_antigo, _ = _extract_cv_text("/tmp/fake.pdf", ".pdf")
    links_antigos = _extract_pdf_links("/tmp/fake.pdf")
    paginas_antigas = _count_pdf_pages("/tmp/fake.pdf")
    sel_antigas = _check_pdf_selectable("/tmp/fake.pdf")

    assert r["texto"] == texto_antigo
    assert r["extrator"] == extrator_antigo
    assert r["links"] == links_antigos
    assert r["paginas"] == paginas_antigas
    assert r["selecionavel"] == sel_antigas


def test_checklist_reusa_pdf_info_sem_reabrir(fake_pymupdf, monkeypatch):
    """`pdf_info` no checklist → NÃO chama _check_pdf_selectable/_count_pdf_pages
    (seria reabrir o PDF que o bundle já leu). Sem `pdf_info`, reabre (compat)."""
    fake_pymupdf(["Texto real da pagina com mais de cinquenta caracteres aqui."])
    r = extrair_cv_completo("/tmp/fake.pdf")
    import cv_prompts

    chamadas: list[str] = []

    # lambdas DEVOLVEM valores válidos (o checklist usa os retornos) E registram
    def _sel(p):
        chamadas.append("sel")
        return {"selecionavel": True, "problema": None}

    def _pag(p):
        chamadas.append("pag")
        return 1

    monkeypatch.setattr(cv_prompts, "_check_pdf_selectable", _sel)
    monkeypatch.setattr(cv_prompts, "_count_pdf_pages", _pag)

    class _L:
        def info(self, *_a):
            pass

    _montar_checklist_guia("/tmp/fake.pdf", ".pdf", "CV.pdf", r["texto"], [], _L(), pdf_info=r)
    assert chamadas == [], "com pdf_info o checklist não reabre o PDF"
    # e sem pdf_info, reabre (compat com chamadas antigas)
    chamadas.clear()
    _montar_checklist_guia("/tmp/fake.pdf", ".pdf", "CV.pdf", r["texto"], [], _L(), pdf_info=None)
    assert "sel" in chamadas and "pag" in chamadas
