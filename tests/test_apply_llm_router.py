"""Roteador de LLM (apply/common/llm.py) + wrapper do Indeed (indeed_ia.py).

Cobre o parâmetro `messages` (conversação multi-turno) que o bug anterior
deixava sem suporte: `indeed_ia.chamar_llm` era chamado com `messages=[...]`
mas o `chamar_ia` só aceitava `prompt: str` → TypeError engolido → toda
resposta por campo caía no índice 0 e a carta de apresentação nunca era
gerada.

  - `chat`/`chamar_ia` encaminham `messages` ao endpoint OpenAI-compatível;
  - no endpoint Anthropic, mensagens system são extraídas e juntas no
    parâmetro `system`;
  - `indeed_ia.chamar_llm(messages=...)` não lança mais TypeError e
    encaminha as messages;
  - compatibilidade de trás-para-frente: `prompt` string segue igual.

Sem provedor real: `llm._post` (urllib) é monkeypatchado com um gravador;
o `indeed_ia` é carregado por spec com stubs (common/indeed_regras/yaml/
dotenv) para NUNCA puxar a pilha de browser.
"""

import importlib.util
import sys
import types
from pathlib import Path

ROOT = Path(__file__).parent.parent
APPLY = ROOT / "apply"


def _carregar_caminho(caminho: Path, nome: str):
    spec = importlib.util.spec_from_file_location(nome, caminho)
    mod = importlib.util.module_from_spec(spec)
    # registra ANTES do exec: módulos com @dataclass resolvem cls.__module__
    # por sys.modules (ausente → AttributeError no import)
    sys.modules[nome] = mod
    spec.loader.exec_module(mod)
    return mod


# common/llm.py é puro (stdlib + urllib) — carrega por path, sem config.
llm = _carregar_caminho(APPLY / "common" / "llm.py", "apply_llm_teste")


# ── Provedores de teste ──────────────────────────────────────────────────────

PROV_OPENAI = {
    "id": "g",
    "tipo": "openai",
    "base_url": "http://llm.test/v1",
    "api_key": "k",
    "modelo": "m",
}
PROV_ANTHROPIC = {
    "id": "a",
    "tipo": "anthropic",
    "base_url": "http://anthropic.test",
    "api_key": "k",
    "modelo": "claude",
}
_CONFIG = {
    "candidato": {"nome": "Candidato Teste", "pretensao_clt": "3000"},
    "diversidade": {"pcd": False},
    "localizacao": {
        "aceita_remoto": True,
        "aceita_hibrido": True,
        "aceita_presencial": True,
        "aceita_mudanca": True,
    },
    "tecnologias": {"python": "Avançado"},
    "ia": {
        "ativo": "g",
        "providers": [
            {
                "id": "g",
                "tipo": "openai",
                "base_url": "http://llm.test/v1",
                "api_key": "k",
                "modelo": "m",
                "temperatura": 0.1,
                "max_tokens": 100,
            }
        ],
    },
}


def _gravador_post(resposta):
    """Monkeypatch de `llm._post` — grava (url, payload) e devolve `resposta`."""
    chamadas: list[tuple[str, dict]] = []

    def fake_post(url: str, headers: dict, payload: dict, timeout: int = 90) -> dict:
        chamadas.append((url, payload))
        return resposta

    return chamadas, fake_post


# ── (i) OpenAI-compatível encaminha `messages` ───────────────────────────────


def test_chat_messages_openai_encaminha_intacto(monkeypatch):
    chamadas, fake = _gravador_post({"choices": [{"message": {"content": "resposta"}}]})
    monkeypatch.setattr(llm, "_post", fake)
    msgs = [
        {"role": "system", "content": "S"},
        {"role": "user", "content": "Q"},
    ]
    saida = llm.chat(dict(PROV_OPENAI), None, 0.2, 100, messages=msgs)
    assert saida == "resposta"
    url, payload = chamadas[0]
    assert url.endswith("/chat/completions")
    # No endpoint openai, `messages` vai como array (system incluso, nativo)
    assert payload["messages"] == msgs


def test_chamar_ia_fazenda_de_fallback_tambem_encaminha(monkeypatch):
    # 2º provedor só é tentado se o 1º falha — mas `messages` precisa estar
    # disponível em TODA a cadeia, não só no 1º.
    chamadas, fake = _gravador_post({"choices": [{"message": {"content": "ok"}}]})
    monkeypatch.setattr(llm, "_post", fake)
    config = {
        "ia": {
            "ativo": "g",
            "providers": [
                dict(PROV_OPENAI, id="g", base_url="http://um.test/v1"),
                dict(PROV_OPENAI, id="h", base_url="http://dois.test/v1"),
            ],
        }
    }
    msgs = [{"role": "user", "content": "oi"}]
    assert llm.chamar_ia(config, None, messages=msgs) == "ok"
    # só o 1º (ativo) responde no happy path
    assert len(chamadas) == 1
    assert chamadas[0][0].endswith("/chat/completions")
    assert chamadas[0][1]["messages"] == msgs


# ── (ii) Anthropic separa o system ──────────────────────────────────────────


def test_chat_messages_anthropic_separa_system(monkeypatch):
    chamadas, fake = _gravador_post({"content": [{"text": "ok"}]})
    monkeypatch.setattr(llm, "_post", fake)
    msgs = [
        {"role": "system", "content": "S1"},
        {"role": "user", "content": "U1"},
        {"role": "system", "content": "S2"},
        {"role": "user", "content": "U2"},
    ]
    assert llm.chat(dict(PROV_ANTHROPIC), None, 0.1, 50, messages=msgs) == "ok"
    url, payload = chamadas[0]
    assert url.endswith("/v1/messages")
    # system JUNTA no parâmetro `system`; o resto segue em `messages`
    assert payload.get("system") == "S1\n\nS2"
    assert payload["messages"] == [
        {"role": "user", "content": "U1"},
        {"role": "user", "content": "U2"},
    ]


def test_chat_anthropic_sem_system_nao_cria_param(monkeypatch):
    chamadas, fake = _gravador_post({"content": [{"text": "ok"}]})
    monkeypatch.setattr(llm, "_post", fake)
    msgs = [{"role": "user", "content": "só user"}]
    llm.chat(dict(PROV_ANTHROPIC), None, 0.1, 50, messages=msgs)
    _, payload = chamadas[0]
    assert "system" not in payload
    assert payload["messages"] == msgs


# ── (iv) string-prompt de trás-para-frente inalterado ───────────────────────


def test_chat_string_prompt_openai_invariado(monkeypatch):
    chamadas, fake = _gravador_post({"choices": [{"message": {"content": "x"}}]})
    monkeypatch.setattr(llm, "_post", fake)
    llm.chat(dict(PROV_OPENAI), "oi", 0.5, 500)  # chamada original (sem messages)
    _, payload = chamadas[0]
    assert payload["messages"] == [{"role": "user", "content": "oi"}]
    assert payload["max_tokens"] == 500


def test_chat_string_prompt_anthropic_invariado(monkeypatch):
    chamadas, fake = _gravador_post({"content": [{"text": "x"}]})
    monkeypatch.setattr(llm, "_post", fake)
    llm.chat(dict(PROV_ANTHROPIC), "oi", 0.5, 500)
    url, payload = chamadas[0]
    assert url.endswith("/v1/messages")
    assert payload["messages"] == [{"role": "user", "content": "oi"}]
    assert "system" not in payload


# ── (iii) indeed_ia.chamar_llm(messages=...) ────────────────────────────────


def _carregar_indeed_ia(monkeypatch, tmp_path):
    """Carrega indeed_ia.py por spec com stubs — NUNCA puxa o browser.

    - `common` fake: aponta `llm` para o módulo real (carregado por path),
      `perfil` para o real (puro) e `pagelens` para um stub (só é usado
      dentro de funções que o teste não chama).
    - `indeed_regras`, `yaml` e `dotenv` stubs — import-time só.
    """
    perfil = _carregar_caminho(APPLY / "common" / "perfil.py", "apply_perfil_teste")
    # segredo.py é standalone (só stdlib + cryptography tardio): lê o config
    # cifrado quando TRIVOR_FERNET_KEY está ativa; sem chave, devolve o plain
    # yaml.safe_load (aqui, o stub). Carregado por path como o perfil.
    segredo = _carregar_caminho(APPLY / "common" / "segredo.py", "apply_segredo_teste")

    fake_common = types.ModuleType("common")
    fake_common.llm = llm
    fake_common.perfil = perfil
    fake_common.pagelens = types.ModuleType("common.pagelens")
    fake_common.segredo = segredo

    stub_regras = types.ModuleType("indeed_regras")
    stub_regras._contem_pergunta_filiacao = lambda *a, **k: False
    stub_regras._PerguntaFiliacaoDetectada = type("_PerguntaFiliacaoDetectada", (Exception,), {})
    stub_regras._resolver_por_regra = lambda *a, **k: (False, None)

    stub_yaml = types.ModuleType("yaml")
    stub_yaml.safe_load = lambda _f: _CONFIG

    stub_dotenv = types.ModuleType("dotenv")
    stub_dotenv.load_dotenv = lambda *a, **k: None

    monkeypatch.setitem(sys.modules, "common", fake_common)
    monkeypatch.setitem(sys.modules, "indeed_regras", stub_regras)
    monkeypatch.setitem(sys.modules, "yaml", stub_yaml)
    monkeypatch.setitem(sys.modules, "dotenv", stub_dotenv)

    # indeed_ia abre "config.yaml" relativo — aponta p/ um tmp vazio
    (tmp_path / "config.yaml").write_text("# stub\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    return _carregar_caminho(APPLY / "indeed_ia.py", "apply_indeed_ia_teste")


def test_indeed_ia_chamar_llm_aceita_messages_e_encaminha(monkeypatch, tmp_path):
    ia = _carregar_indeed_ia(monkeypatch, tmp_path)
    # `llm._post` é o mesmo objeto que o `ia._llm_lib` usa
    chamadas, fake = _gravador_post({"choices": [{"message": {"content": "FINAL: 1"}}]})
    monkeypatch.setattr(llm, "_post", fake)

    # Antes da correção isso era TypeError (assinatura sem `messages`)
    resultado = ia.chamar_llm(
        messages=[
            {"role": "system", "content": "S"},
            {"role": "user", "content": "Q"},
        ],
        max_tokens=500,
        temperature=0.0,
    )
    assert resultado == "FINAL: 1"
    assert len(chamadas) == 1
    _, payload = chamadas[0]
    # as duas mensagens (system+user) chegaram no array `messages`
    assert payload["messages"] == [
        {"role": "system", "content": "S"},
        {"role": "user", "content": "Q"},
    ]
    assert payload["max_tokens"] == 500


def test_indeed_ia_chamar_llm_prompt_string_mantido(monkeypatch, tmp_path):
    ia = _carregar_indeed_ia(monkeypatch, tmp_path)
    chamadas, fake = _gravador_post({"choices": [{"message": {"content": "carta"}}]})
    monkeypatch.setattr(llm, "_post", fake)
    # chamada antiga, só prompt string — continua funcionando
    assert ia.chamar_llm("escreva a carta", max_tokens=400, temperature=0.4) == "carta"
    _, payload = chamadas[0]
    assert payload["messages"] == [{"role": "user", "content": "escreva a carta"}]
