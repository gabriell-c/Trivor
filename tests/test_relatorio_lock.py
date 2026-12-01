"""Relatório (apply/common/relatorio.py) — atomicidade do .bak + lock de arquivo.

Cobre a correção de concorrência: dois bots (gupy + nerdin, por exemplo)
rodando ao mesmo tempo faziam um read-modify-write sobre o MESMO
`candidaturas.json` e um perdia a entrada do outro (dedup global quebrava →
re-candidatar vagas já enviadas).

  - `salvar` grava `.bak` de forma ATÔMICA (.bak.tmp + os.replace) — um
    crash no meio não deixa o backup truncado (que é o freio contra
    "histórico vazio");
  - `lock_relatorio()` (sidecar `.lock`, msvcrt.locking no Windows /
    fcntl.flock no POSIX) serializa o read-modify-write de `registrar`;
  - o lock é seguro para uso SEQUENCIAL (adquirir → soltar → adquirir).

Sem browser/LLM: o módulo é puro (stdlib) e carregado por path.
"""

import importlib.util
import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
APPLY = ROOT / "apply"


def _carregar_caminho(caminho: Path, nome: str):
    spec = importlib.util.spec_from_file_location(nome, caminho)
    mod = importlib.util.module_from_spec(spec)
    # registra ANTES do exec: @dataclass(frozen=True) resolve cls.__module__
    # por sys.modules (ausente → AttributeError no import)
    sys.modules[nome] = mod
    spec.loader.exec_module(mod)
    return mod


relatorio = _carregar_caminho(APPLY / "common" / "relatorio.py", "apply_relatorio_teste")


@pytest.fixture
def rel(tmp_path):
    """Relatorio apontando para um arquivo em tmp (isolado do repositório)."""
    return relatorio.Relatorio(arquivo=tmp_path / "candidaturas.json", site="Teste")


# ── (i) .bak escrito atomicamente ─────────────────────────────────────────────


def test_bak_escrito_via_tmp_e_replace(monkeypatch, rel):
    # Grava os pares (origem, destino) que passam por os.replace
    originais: list[tuple[Path, Path]] = []
    real_replace = os.replace

    def gravador(origem, destino):
        originais.append((Path(origem), Path(destino)))
        return real_replace(origem, destino)

    monkeypatch.setattr(relatorio.os, "replace", gravador)
    rel.salvar({"candidaturas": [{"vaga": "A"}], "ja_candidatado": ["a"]})

    # o alvo principal E o .bak passam por os.replace (atômico, ambos via .tmp)
    destinos = {str(d) for _, d in originais}
    assert str(rel.arquivo) in destinos  # .tmp → candidato.json
    assert str(rel._bak) in destinos  # .bak.tmp → candidato.json.bak

    # nenhum .tmp/.bak.tmp sobrou (consumido pelo replace)
    assert not rel._tmp.exists()
    assert not rel._bak_tmp.exists()
    # .bak tem o mesmo conteúdo do arquivo principal
    assert json.loads(rel._bak.read_text(encoding="utf-8")) == rel.carregar()


def test_bak_integro_fallback_corrompimento(monkeypatch, rel):
    # O .bak é o FREIO contra "histórico vazio": se o arquivo principal fica
    # CORROMPIDO (sync truncado na OneDrive), carregar() cai no último bom
    # .bak em vez de recomeçar vazio (o que faria re-candidatar vagas
    # já enviadas). Ataque: grava uma entrada boa, corrompe o principal,
    # e o .bak (gravado atomicamente) deve ser o que carregar() recupera.
    rel.registrar({"vaga": "A", "link": "a", "status": "enviado"})
    rel.arquivo.write_text("isso não é JSON válido {", encoding="utf-8")
    dados = rel.carregar()
    assert any(c.get("link") == "a" for c in dados["candidaturas"])  # veio do .bak


# ── (ii) dois registros concurrentes não perdem entrada ──────────────────────


def test_registrar_concorrente_nao_perde_entada(tmp_path):
    rel = relatorio.Relatorio(arquivo=tmp_path / "candidaturas.json", site="Teste")
    erros: list[BaseException] = []

    def registrar(lote: int, n: int = 3):
        for i in range(n):
            try:
                rel.registrar({"vaga": f"L{lote}-{i}", "link": f"l{lote}-{i}", "status": "enviado"})
            # BaseException de propósito: o teste precisa VER qualquer falha
            # da thread (inclusive KeyboardInterrupt/SystemExit), não engolir.
            except BaseException as exc:
                erros.append(exc)

    ts = [
        threading.Thread(target=registrar, args=(1,)),
        threading.Thread(target=registrar, args=(2,)),
    ]
    for t in ts:
        t.start()
    for t in ts:
        t.join()

    assert not erros
    final = rel.carregar()
    links = {c["link"] for c in final["candidaturas"]}
    # 2 lotes × 3 = 6 entradas, nenhuma perdida (lost-update)
    assert len(links) == 6
    assert "l1-0" in links and "l2-2" in links


def test_lock_serializa_read_modify_write(tmp_path):
    # Sem lock, o read→sleep→save de dois bots se sobrepõe e um sobrescreve
    # o outro. Com lock_relatorio(), a seção crítica é serializada: os dois
    # itens sobrevivem.
    arquivo = tmp_path / "candidaturas.json"
    arquivo.write_text(json.dumps({"candidaturas": [], "ja_candidatado": []}), encoding="utf-8")

    def read_append_save(novo: str, dormir: float):
        with relatorio.lock_relatorio(arquivo):
            dados = json.loads(arquivo.read_text(encoding="utf-8"))
            time.sleep(dormir)  # alarga a janela de race
            dados["candidaturas"].append(novo)
            arquivo.write_text(json.dumps(dados), encoding="utf-8")

    ts = [
        threading.Thread(target=read_append_save, args=("X", 0.05)),
        threading.Thread(target=read_append_save, args=("Y", 0.05)),
    ]
    for t in ts:
        t.start()
    for t in ts:
        t.join()

    dados = json.loads(arquivo.read_text(encoding="utf-8"))
    assert sorted(dados["candidaturas"]) == ["X", "Y"]  # nenhum sobrescreveu o outro


# ── (iii) uso sequencial (reentrância) seguro ───────────────────────────────


def test_lock_sequencial_na_mesma_thread(rel):
    # Uso SEQUENCIAL (adquirir → soltar → adquirir de novo) NÃO pode dar
    # deadlock/timeout: cada `with` libera ao sair antes do próximo. O lock é
    # não-reentrante de propósito (evita nesting acidental que esconderia
    # um read-modify-write) — mas sequential funciona.
    for _ in range(3):
        with relatorio.lock_relatorio(rel.arquivo):
            pass  # só adquirir/soltar; registrar() lockeia por dentro
    # registrar() (que adquire o lock internamente) em sequência também ok
    for i in range(3):
        rel.registrar({"vaga": f"S{i}", "link": f"s{i}", "status": "enviado"})
    assert {c["link"] for c in rel.carregar()["candidaturas"]} == {"s0", "s1", "s2"}


def test_relatorio_lock_metodo_e_lock_relatorio_coincidem(rel):
    # `Relatorio.lock()` devolve o MESMO gerenciador de `lock_relatorio`;
    # dois usos SEQUENCIAIS (não aninhados) do mesmo arquivo não dead-lockam.
    com1 = rel.lock()
    com2 = relatorio.lock_relatorio(rel.arquivo)
    assert type(com1) is type(com2)
    with com1:
        pass
    with com2:
        pass  # adquirir/soltar sem erro
    rel.registrar({"vaga": "M", "link": "m", "status": "enviado"})  # fora de qualquer lock
    assert any(c.get("link") == "m" for c in rel.carregar()["candidaturas"])
