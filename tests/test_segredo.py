"""Testes do F6c — criptografia opcional (Fernet) de PII em disco.

`apply/common/segredo.py`: opt-in via TRIVOR_FERNET_KEY.
- Sem chave (nem lib) → NO-OP: tudo em plaintext, exatamente como hoje.
- Com chave → conteúdo vai cifrado (prefixo TRIV1:), PII não aparece
  em bruto no disco; leitura decifra.
- Migração gradual: arquivo plaintext antigo + chave ativa → lê ok;
  arquivo cifrado + chave ausente → erro claro (não lê lixo).
- storage_state (Playwright exige JSON plaintext): hidratar_storage_state
  devolve o próprio caminho sem chave; com chave decifra para um tmp 0600.

O módulo é carregado por path de arquivo (mesmo padrão do backend): o
`common/__init__` puxa browser/camoufox e não pode ser importado em teste.
"""

import importlib.util
import json
import pickle
import sys
from pathlib import Path

import pytest

APPLY_DIR = Path(__file__).parent.parent / "apply"
sys.path.insert(0, str(APPLY_DIR))


def _segredo():
    """Carrega segredo.py por path (evita o __init__ pesado do common)."""
    spec = importlib.util.spec_from_file_location(
        "segredo_test", APPLY_DIR / "common" / "segredo.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _chave_fake():
    from cryptography.fernet import Fernet

    return Fernet.generate_key().decode()


# ── Sem chave: no-op (o comportamento de hoje não muda) ─────────────────


def test_sem_chave_e_noop(monkeypatch, tmp_path):
    monkeypatch.delenv("TRIVOR_FERNET_KEY", raising=False)
    seg = _segredo()
    assert seg.ativo() is False

    cfg = tmp_path / "config.yaml"
    seg.gravar_yaml_secreto(cfg, {"candidato": "Maria"})
    # sem chave: arquivo é YAML plain (o bot lê com yaml.safe_load de sempre)
    texto = cfg.read_text(encoding="utf-8")
    assert "Maria" in texto and not texto.startswith("TRIV1:")
    assert seg.ler_yaml_secreto(cfg) == {"candidato": "Maria"}

    binar = tmp_path / "sessao.pkl"
    seg.gravar_bin_secreto(binar, b"\x00cookie")
    assert binar.read_bytes() == b"\x00cookie"


def test_arquivo_inexistente_retorna_vazio(monkeypatch, tmp_path):
    monkeypatch.delenv("TRIVOR_FERNET_KEY", raising=False)
    seg = _segredo()
    assert seg.ler_yaml_secreto(tmp_path / "nao_existe.yaml") is None
    assert seg.ler_bin_secreto(tmp_path / "nao_existe.pkl") == b""


# ── Com chave: cifra de verdade (PII não aparece em bruto) ───────────────


def test_com_chave_cifra_yaml_e_binario(monkeypatch, tmp_path):
    monkeypatch.setenv("TRIVOR_FERNET_KEY", _chave_fake())
    seg = _segredo()
    assert seg.ativo() is True

    cfg = tmp_path / "config.yaml"
    seg.gravar_yaml_secreto(cfg, {"candidato": "CPF-SENSIVEL"})
    bruto = cfg.read_bytes()
    assert bruto.startswith(b"TRIV1:")
    assert b"CPF-SENSIVEL" not in bruto, "PII não pode aparecer em bruto"
    assert seg.ler_yaml_secreto(cfg) == {"candidato": "CPF-SENSIVEL"}

    binar = tmp_path / "sessao.pkl"
    payload = pickle.dumps([{"nome": "cookie-sensivel"}])
    seg.gravar_bin_secreto(binar, payload)
    bruto_b = binar.read_bytes()
    assert b"cookie-sensivel" not in bruto_b
    assert pickle.loads(seg.ler_bin_secreto(binar)) == [{"nome": "cookie-sensivel"}]


def test_migracao_gradual_texto_antigo_lido_com_chave(monkeypatch, tmp_path):
    """Arquivo plaintext antigo + chave ativa → lê normalmente (não quebra)."""
    monkeypatch.setenv("TRIVOR_FERNET_KEY", _chave_fake())
    seg = _segredo()
    cfg = tmp_path / "config.yaml"
    cfg.write_text("candidato: Maria", encoding="utf-8")  # antigo, plain
    assert seg.ler_yaml_secreto(cfg) == {"candidato": "Maria"}
    # gravar re-cifra in-place
    seg.gravar_yaml_secreto(cfg, {"candidato": "Maria"})
    assert cfg.read_bytes().startswith(b"TRIV1:")


def test_cifrado_sem_chave_da_erro_claro(monkeypatch, tmp_path):
    """Arquivo Cifrado + chave ausente → não lê lixo: erro explícito."""
    with_chave = _chave_fake()

    # gera um arquivo cifrado usando a chave
    monkeypatch.setenv("TRIVOR_FERNET_KEY", with_chave)
    seg = _segredo()
    cfg = tmp_path / "config.yaml"
    seg.gravar_yaml_secreto(cfg, {"candidato": "x"})
    assert cfg.read_bytes().startswith(b"TRIV1:")

    # agora SEM chave: erro claro, não crash silencioso
    monkeypatch.delenv("TRIVOR_FERNET_KEY", raising=False)
    seg2 = _segredo()
    with pytest.raises(RuntimeError, match="TRIVOR_FERNET_KEY"):
        seg2.ler_yaml_secreto(cfg)


# ── storage_state (Playwright exige JSON plaintext) ───────────────────────


def test_hidratar_storage_state_sem_chave_retorna_mesmo_caminho(monkeypatch, tmp_path):
    monkeypatch.delenv("TRIVOR_FERNET_KEY", raising=False)
    seg = _segredo()
    estado = tmp_path / "solides_session.json"
    estado.write_text(json.dumps({"cookies": []}), encoding="utf-8")
    assert seg.hidratar_storage_state(estado) == str(estado)


def test_hidratar_storage_state_com_chave_decifra_para_tmp(monkeypatch, tmp_path):
    monkeypatch.setenv("TRIVOR_FERNET_KEY", _chave_fake())
    seg = _segredo()
    # escreve um "estado" cifrado (simulando recifrar_storage_state)
    estado = tmp_path / "solides_session.json"
    estado.write_text(json.dumps({"cookies": [{"name": "s"}]}), encoding="utf-8")
    seg.recifrar_storage_state(estado)
    assert estado.read_bytes().startswith(b"TRIV1:")

    caminho = seg.hidratar_storage_state(estado)
    # devolve um tmp em plaintext (o Playwright lê o JSON)
    assert Path(caminho).read_text(encoding="utf-8") == json.dumps({"cookies": [{"name": "s"}]})
    if caminho != str(estado):
        assert Path(caminho).exists()  # tmp válido


# ── .env (credenciais dos bots: GUPY_SENHA, INFOJOBS_EMAIL…) ──────────────


def test_hidratar_env_sem_chave_retorna_none(monkeypatch, tmp_path):
    """Sem chave: .env plaintext → None (load_dotenv auto-detecta, no-op)."""
    monkeypatch.delenv("TRIVOR_FERNET_KEY", raising=False)
    seg = _segredo()
    env = tmp_path / "apply.env"
    env.write_text("GUPY_SENHA=abc\n", encoding="utf-8")
    assert seg.hidratar_env(str(env)) is None  # plaintext não é copiado


def test_hidratar_env_ausente_retorna_none(monkeypatch, tmp_path):
    monkeypatch.delenv("TRIVOR_FERNET_KEY", raising=False)
    seg = _segredo()
    assert seg.hidratar_env(str(tmp_path / "nao_existe.env")) is None


def test_hidratar_env_cifrado_decifra_para_tmp(monkeypatch, tmp_path):
    """Com chave: .env cifrado → tmp plaintext 0600 (o load_dotenv lê)."""
    monkeypatch.setenv("TRIVOR_FERNET_KEY", _chave_fake())
    seg = _segredo()
    env = tmp_path / "apply.env"
    env.write_text("GUPY_SENHA=credencial-real\n", encoding="utf-8")
    seg.recifrar_env(env)
    bruto = env.read_bytes()
    assert bruto.startswith(b"TRIV1:")
    assert b"credencial-real" not in bruto, "PII não pode ficar em bruto no disco"

    caminho = seg.hidratar_env(str(env))
    assert caminho is not None, "cifrado + chave deve devolver um tmp legível"
    texto = Path(caminho).read_text(encoding="utf-8")
    assert "GUPY_SENHA=credencial-real" in texto


def test_hidratar_env_cifrado_sem_chave_erro_claro(monkeypatch, tmp_path):
    """Cifrado + chave ausente → RuntimeError claro (não lê lixo)."""
    # cifra com uma chave…
    monkeypatch.setenv("TRIVOR_FERNET_KEY", _chave_fake())
    seg = _segredo()
    env = tmp_path / "apply.env"
    env.write_text("X=1\n", encoding="utf-8")
    seg.recifrar_env(env)
    assert env.read_bytes().startswith(b"TRIV1:")
    # …e lê sem a chave
    monkeypatch.delenv("TRIVOR_FERNET_KEY", raising=True)
    seg2 = _segredo()
    with pytest.raises(RuntimeError, match="TRIVOR_FERNET_KEY"):
        seg2.hidratar_env(str(env))
