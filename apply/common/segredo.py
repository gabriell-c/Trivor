"""F6c — criptografia opcional (Fernet) de PII em disco.

O Trivor guarda PII em três lugares: `apply/config.yaml` (candidato,
pretensões), as **sessões de login** (cookies dos portais:
`indeed_session.pkl`, `google_session.pkl`, `solides_session.json`) e
o `.env` das credenciais. Hoje tudo é texto/plaintext no disco.

Este módulo adiciona criptografia **opt-in**:
- Sem `TRIVOR_FERNET_KEY` no ambiente → **zero mudança**: todas as
  funções são no-op e o conteúdo vai/ve em plaintext, exatamente como
  hoje. Nada quebra para quem não ativa.
- Com `TRIVOR_FERNET_KEY` (Fernet: `cryptography.fernet`, em base64) →
  o conteúdo é cifrado com o prefixo `TRIV1:`. Quem lê sem a chave
  continua lendo plaintext (migração gradual, não quebra o bot).

O módulo é standalone (não importa `common/__init__` — que puxa
browser/camoufox) e o `cryptography` é importado tarde: sem ele
instalado, cai em no-op com um aviso (não quebra o fluxo).

Uso:
  from common import segredo
  config = segredo.ler_yaml_secreto("config.yaml")
  segredo.gravar_yaml_secreto("config.yaml", config)
  cookies = segredo.ler_bin_secreto("indeed_session.pkl")
  segredo.gravar_bin_secreto("indeed_session.pkl", pickle.dumps(cookies))
  # Sólides (Playwright storage_state exige arquivo JSON plaintext):
  estado = segredo.hidratar_storage_state("solides_session.json")  # -> path
  ctx = browser.new_context(storage_state=estado, ...)

O backend (`apply_admin`) carrega este módulo por caminho de arquivo
(importlib), no mesmo padrão de `perfil.py`/`llm.py`, porque o
`common/__init__` não cabe no processo do backend.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
from pathlib import Path

# Magic prefix do payload cifrado (permite "migração gradual": ler sem
# a chave continua aceitando o plaintext antigo).
_MAGIC = b"TRIV1:"


def _chave() -> str:
    return (os.getenv("TRIVOR_FERNET_KEY") or "").strip()


def _fernet():
    """Retorna um Fernet ou None (sem chave / sem cryptography)."""
    key = _chave()
    if not key:
        return None
    try:
        from cryptography.fernet import Fernet

        return Fernet(key.encode("utf-8"))
    except Exception:
        return None


def ativo() -> bool:
    """True quando a criptografia está de fato ativa (chave + lib)."""
    return _fernet() is not None


def _codificar(dados: bytes) -> bytes:
    f = _fernet()
    if f is None:
        return dados  # no-op: sem chave / sem lib
    return _MAGIC + f.encrypt(dados)


def _decodificar(dados: bytes) -> bytes:
    if not dados.startswith(_MAGIC):
        return dados  # plaintext antigo (ou sem chave) → uso direto
    f = _fernet()
    if f is None:
        raise RuntimeError(
            "Conteúdo cifrado detectado (TRIV1:) mas TRIVOR_FERNET_KEY ausente — "
            "impossível decifrar. Defina a chave no ambiente."
        )
    return f.decrypt(dados[len(_MAGIC) :])


def _gravar_atomico(caminho, dados: bytes) -> None:
    p = Path(caminho)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(dados)
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


# ── YAML (config.yaml) ─────────────────────────────────────────────────────


def ler_yaml_secreto(caminho) -> dict | None:
    """Lê um YAML que pode estar cifrado. Sem chave → plain `yaml.safe_load`.
    Retorna None quando o arquivo vazio/ausente (mesmo do yaml.safe_load)."""
    import yaml

    p = Path(caminho)
    if not p.is_file():
        return None
    texto = _decodificar(p.read_bytes()).decode("utf-8")
    if not texto.strip():
        return None
    return yaml.safe_load(texto)


def gravar_yaml_secreto(caminho, dados: dict) -> None:
    """Escreve um dict como YAML (cifrado se TRIVOR_FERNET_KEY ativo)."""
    import yaml

    texto = yaml.safe_dump(dados, allow_unicode=True, sort_keys=False)
    _gravar_atomico(caminho, _codificar(texto.encode("utf-8")))


# ── Binário (sessões: pickle de cookies) ────────────────────────────────────


def ler_bin_secreto(caminho) -> bytes:
    """Lê bytes que podem estar cifrados. Arquivo inexistente → b''."""
    p = Path(caminho)
    if not p.is_file():
        return b""
    return _decodificar(p.read_bytes())


def gravar_bin_secreto(caminho, dados: bytes) -> None:
    """Escreve bytes cifrados (se a chave ativa)."""
    _gravar_atomico(caminho, _codificar(dados))


# ── Playwright storage_state (Sólides) ──────────────────────────────────────


def hidratar_storage_state(caminho) -> str:
    """Retorna um caminho de JSON **plaintext** pronto p/ `new_context
    (storage_state=...)`. Se o arquivo está cifrado, decifra para um
    tmp 0600; se já é plaintext (ou sem chave), devolve o próprio
    caminho (sem cópia — não muda o comportamento de hoje)."""
    p = Path(caminho)
    bruto = p.read_bytes() if p.is_file() else b""
    decifrado = _decodificar(bruto)
    if decifrado == bruto:
        return str(p)
    fd, tmp = tempfile.mkstemp(prefix="trivor-estado-", suffix=".json")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(decifrado)
        with contextlib.suppress(OSError):
            os.chmod(tmp, 0o600)
        return tmp
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        return str(p)


def recifrar_storage_state(caminho) -> None:
    """Após `context.storage_state(path=caminho)` (Playwright escreveu
    plaintext), re-cifra o arquivo in-place (só tem efeito com chave)."""
    p = Path(caminho)
    if not p.is_file():
        return
    _gravar_atomico(caminho, _codificar(p.read_bytes()))


# ── .env (credenciais dos bots: GUPY_EMAIL/_SENHA, INFOJOBS_*, CPF…) ─────


def hidratar_env(caminho: str | None = None) -> str | None:
    """Dá ao `load_dotenv` um .env em PLAINTEXT para ler (F6c).

    - `caminho` ausente → localiza o `.env` como o próprio
      `find_dotenv()` (sobe de CWD até achar) — é assim que os bots
      correm (CWD=apply/, .env do apply ou da raiz).
    - `.env` ausente OU plaintext → `None` (`load_dotenv(None)`
      auto-detecta, exatamente o comportamento de `load_dotenv()`
      de sempre — zero mudança sem chave).
    - `.env` CIFRADO (TRIV1:) + chave ativa → decifra para um tmp
      0600 e devolve o caminho: credenciais entram na memória pelo
      tmp; o arquivo cifrado continua no disco.
    - `.env` cifrado + chave AUSENTE → `RuntimeError` claro."""
    if caminho is None:
        try:
            from dotenv import find_dotenv

            caminho = find_dotenv() or ".env"
        except ImportError:
            caminho = ".env"
    p = Path(caminho)
    if not p.is_file():
        return None
    bruto = p.read_bytes()
    decifrado = _decodificar(bruto)
    if decifrado == bruto:
        return None
    fd, tmp = tempfile.mkstemp(prefix="trivor-env-", suffix=".env")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(decifrado)
        with contextlib.suppress(OSError):
            os.chmod(tmp, 0o600)
        return tmp
    except Exception:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def recifrar_env(caminho) -> None:
    """Após um .env ser gravado em plaintext (backend `save_env`),
    re-cifra in-place (só tem efeito quando TRIVOR_FERNET_KEY ativa)."""
    p = Path(caminho)
    if not p.is_file():
        return
    _gravar_atomico(caminho, _codificar(p.read_bytes()))


__all__ = [
    "ativo",
    "gravar_bin_secreto",
    "gravar_yaml_secreto",
    "hidratar_env",
    "hidratar_storage_state",
    "ler_bin_secreto",
    "ler_yaml_secreto",
    "recifrar_env",
    "recifrar_storage_state",
]
