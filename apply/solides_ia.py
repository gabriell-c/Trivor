"""Camada de IA do bot Sólides — LLM via UI + perfil do candidato.

Extraído de solides.py sem mudança de comportamento:
  • Roteador chamar_llm: somente provedores cadastrados na UI (config.yaml → ia)
  • PERFIL_COMPLETO (perfil comum + extras Sólides)
  • Nível de habilidade (NIVEL_HABILIDADE + ia_nivel_habilidade)
  • Killer questions (radio/texto)

Módulo autossuficiente: re-lê config.yaml/.env no import (mesmo processo →
mesmos valores). O bot re-importa tudo via star import — os nomes no escopo
de solides.py seguem iguais para os call sites.
"""

from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from common import llm as _llm_lib
from common import perfil, segredo
from dotenv import load_dotenv

# ── Bootstrap autossuficiente (mesmo processo → mesmos valores do bot) ──
# F6c: .env cifrado (TRIVOR_FERNET_KEY) → tmp plaintext 0600; sem chave →
# None (auto-detect de sempre).
load_dotenv(segredo.hidratar_env())

# F6c: lê o config.yaml cifrado quando TRIVOR_FERNET_KEY está ativo;
# sem a chave, é o plain `yaml.safe_load` de sempre (no-op).
CONFIG: dict = segredo.ler_yaml_secreto("config.yaml")

TZ = ZoneInfo("America/Sao_Paulo")
CANDIDATO = CONFIG["candidato"]
DIVERSIDADE = CONFIG.get("diversidade", {})
LOCALIZACAO = CONFIG.get("localizacao", {})
PALAVRAS_EXCLUIR = [p.lower() for p in CONFIG["busca"].get("palavras_excluir", [])]

# ---------------------------------------------------------------------------
# Logging (cópias exatas do bot — o bot re-importa via star)
# ---------------------------------------------------------------------------


def _now() -> str:
    return datetime.now(TZ).strftime("%H:%M:%S")


def log(msg: str, level: str = "INFO") -> None:
    print(f"[{_now()}] [{level}] {msg}")


def log_ok(msg: str) -> None:
    log(msg, "✅")


def log_err(msg: str) -> None:
    log(msg, "❌")


def log_skip(msg: str) -> None:
    log(msg, "⏭️ ")


def log_info(msg: str) -> None:
    log(msg, "ℹ️ ")


def log_warn(msg: str) -> None:
    log(msg, "⚠️ ")


__all__ = [
    "NIVEL_HABILIDADE",
    "PERFIL_COMPLETO",
    "_nivel_para_texto",
    "_now",
    "_perfil_extras_solides",
    "chamar_llm",
    "ia_nivel_habilidade",
    "ia_responder_killer_question_radio",
    "ia_responder_killer_question_texto",
    "log",
    "log_err",
    "log_info",
    "log_ok",
    "log_skip",
    "log_warn",
]

# ═══════════════════════════════════════════════════════════════
#  LLM — somente provedores cadastrados na UI (config.yaml → ia)
# ═══════════════════════════════════════════════════════════════


def chamar_llm(prompt: str, max_tokens: int = 300, temperature: float = 0.1) -> str:
    """LLM do Sólides: somente provedores cadastrados na UI (aba IA do Trivor).

    Sem cadastro, ou todos falharem, levanta LLMError — os chamadores
    (nível de habilidade / killer questions) têm fallbacks determinísticos."""
    return _llm_lib.chamar_ia(
        CONFIG,
        prompt,
        temperatura=temperature,
        max_tokens=max_tokens,
        log_info=lambda m: log_warn(m),
    )


# ═══════════════════════════════════════════════════════════════
#  PERFIL COMPLETO DO CANDIDATO (para o LLM)
# ═══════════════════════════════════════════════════════════════


def _perfil_extras_solides() -> str:
    """O que o contexto comum não cobre: valores dos select do site Sólides.
    O resto (identidade, formação, experiências, exclusões, pretensões) vem
    do perfil completo — common/perfil.py — editado na aba Perfil do Trivor."""
    pcd = DIVERSIDADE.get("pcd")
    ind = str(DIVERSIDADE.get("indicacao") or "").lower()
    return (
        "── EXTRAS SÓLIDES (valores dos select do site) ──\n"
        f"Gênero: {DIVERSIDADE.get('genero', 'Homem cisgênero')} → valor select: cisgenero\n"
        f"Orientação sexual: {DIVERSIDADE.get('orientacao_sexual', 'Heterossexual')} → valor: heterossexual\n"
        "Sexo: Masculino → valor select: male\n"
        f"PCD: {'SIM' if pcd else 'NÃO'}\n"
        f"Indicado: {'SIM' if ind and 'espont' not in ind else 'NÃO'}\n"
        "Instagram: https://www.instagram.com/gabri3l.cardoso"
    )


PERFIL_COMPLETO = perfil.contexto_perfil(CONFIG) + "\n\n" + _perfil_extras_solides()


# ═══════════════════════════════════════════════════════════════
#  IA — NÍVEL DE HABILIDADE
# ═══════════════════════════════════════════════════════════════

NIVEL_HABILIDADE: dict[str, int] = {
    # Avançado
    "python": 3,
    "php": 3,
    "javascript": 3,
    "js": 3,
    "html": 3,
    "html5": 3,
    "css": 3,
    "css3": 3,
    "mysql": 3,
    "bootstrap": 3,
    "tailwind": 3,
    "tailwind css": 3,
    "api rest": 3,
    "api restful": 3,
    "rest": 3,
    "git": 3,
    "github": 3,
    "windows": 3,
    "programação php": 3,
    "performance de sites": 3,
    "segurança de sites": 2,
    "segurança de sites e sistemas": 2,
    # Intermediário
    "react": 2,
    "postgresql": 2,
    "django": 2,
    "django rest": 2,
    "django rest framework": 2,
    "drf": 2,
    "flask": 2,
    "typescript": 2,
    "programação de temas wordpress": 2,
    "programação de plugins wordpress": 2,
    "wordpress": 2,
    # Básico
    "docker": 1,
    "numpy": 1,
    "pandas": 1,
    "redis": 1,
    "espanhol": 1,
    "inglês": 2,
    # Nenhum
    ".net": 0,
    "c#": 0,
    "java": 0,
    "spring": 0,
    "c++": 0,
    "kotlin": 0,
    "swift": 0,
    "flutter": 0,
    "angular": 0,
    "vue": 0,
}


def _nivel_para_texto(nivel: int) -> str:
    return {0: "Nenhum", 1: "Básico", 2: "Intermediário", 3: "Avançado"}.get(nivel, "Nenhum")


def ia_nivel_habilidade(nome_habilidade: str, contexto_vaga: str = "") -> int:
    nome_lower = nome_habilidade.lower().strip()

    # Lista negativa: determinístico, não depende da IA — item excluído → Nenhum.
    if perfil.tech_excluida(nome_habilidade, PALAVRAS_EXCLUIR):
        log_info(f"    [HABILIDADE EXCLUÍDA] '{nome_habilidade}' → Nenhum (lista negativa)")
        return 0

    for chave, nivel in NIVEL_HABILIDADE.items():
        if chave in nome_lower or nome_lower in chave:
            log_info(f"    [HABILIDADE DIRETA] '{nome_habilidade}' → {_nivel_para_texto(nivel)}")
            return nivel

    prompt = (
        f"Você é um assistente que avalia o nível de habilidade de um candidato.\n\n"
        f"PERFIL DO CANDIDATO:\n{PERFIL_COMPLETO}\n\n"
        f"HABILIDADE A AVALIAR: '{nome_habilidade}'\n"
        f"CONTEXTO DA VAGA: {contexto_vaga[:200]}\n\n"
        f"Avalie o nível do candidato nessa habilidade.\n"
        f"Considere conhecimentos implícitos: se é algo relacionado ao que ele já sabe,\n"
        f"como 'Performance de Sites' para um dev web, pode ser avançado.\n"
        f"A LISTA DE EXCLUSÕES do perfil vale: qualquer item dela → responda 0.\n\n"
        f"Responda APENAS com um número:\n"
        f"0 = Nenhum\n"
        f"1 = Básico\n"
        f"2 = Intermediário\n"
        f"3 = Avançado\n\n"
        f"RESPOSTA (apenas o número 0, 1, 2 ou 3):"
    )
    try:
        resposta = chamar_llm(prompt, max_tokens=5, temperature=0.0).strip()
        m = re.search(r"\b([0-3])\b", resposta)
        if m:
            nivel = int(m.group(1))
            log_info(f"    [HABILIDADE IA] '{nome_habilidade}' → {_nivel_para_texto(nivel)}")
            return nivel
    except Exception as exc:
        log_warn(f"    [HABILIDADE IA] erro: {exc} — assumindo Básico")

    return 1


def ia_responder_killer_question_radio(pergunta: str) -> str:
    pergunta_lower = pergunta.lower()

    CONFIRMAR_SIM = [
        "compreende",
        "está ciente",
        "está de acordo",
        "concorda",
        "aceita",
        "tem ciência",
        "você sabe que",
        "confirma",
        "tem disponibilidade",
        "disponibilidade para",
        "aceita trabalhar",
        "disposto a",
    ]
    if any(p in pergunta_lower for p in CONFIRMAR_SIM):
        log_info("    [killer] Pergunta de confirmação → Sim")
        return "Sim"

    loc = LOCALIZACAO
    if any(p in pergunta_lower for p in ["remoto", "home office", "trabalho remoto"]):
        return "Sim" if loc.get("aceita_remoto") else "Não"
    if "híbrido" in pergunta_lower or "hibrido" in pergunta_lower:
        return "Sim" if loc.get("aceita_hibrido") else "Não"
    if "presencial" in pergunta_lower:
        return "Sim" if loc.get("aceita_presencial") else "Não"

    prompt = (
        f"Responda APENAS com 'Sim' ou 'Não' (sem mais nada).\n\n"
        f"PERFIL DO CANDIDATO:\n{PERFIL_COMPLETO}\n\n"
        f"PERGUNTA: {pergunta}\n\n"
        f"REGRAS:\n"
        f"- Responda SOMENTE com base no perfil acima (identidade, formação, exclusões)\n"
        f"- Se a pergunta pede experiência/habilidade que o candidato TEM → Sim\n"
        f"- Item da LISTA DE EXCLUSÕES do perfil → Não (nunca se apresente com ele)\n"
        f"- Se pede experiência que NÃO TEM → Não\n"
        f"- Em caso de dúvida (sem tocar em exclusão) → Sim (melhor tentar do que desistir)\n\n"
        f"RESPOSTA (apenas Sim ou Não):"
    )
    try:
        r = chamar_llm(prompt, max_tokens=5, temperature=0.0).strip()
        # Só a resposta EM SI decide: ^sim\b não casa com "simplifique",
        # nem "sei" (a regra antiga startswith("s") virava Sim falso).
        m = re.match(r"(?i)^\s*(sim|n[ãa]o|no)\b", r)
        if m:
            return "Sim" if m.group(1).lower() == "sim" else "Não"
        log_warn(
            f"    [killer] resposta do LLM fora do formato ({r[:40]!r}) — regra de dúvida → Sim"
        )
        return "Sim"
    except Exception:
        # LLM fora: mesma regra do prompt ("em dúvida → Sim, melhor tentar
        # que desistir") — agora o fallback fica visível no log em vez de
        # silencioso.
        log_warn("    [killer] LLM indisponível na pergunta — regra de dúvida → Sim")
        return "Sim"


def ia_responder_killer_question_texto(pergunta: str, contexto_vaga: str = "") -> str:
    pergunta_lower = pergunta.lower()

    if any(
        p in pergunta_lower for p in ["pretens", "salarial", "remuner", "expectativa", "salário"]
    ):
        eh_pj = any(p in pergunta_lower for p in ["pj", "pessoa jurídica", "mei"])
        eh_hora = "hora" in pergunta_lower
        if eh_pj and eh_hora:
            return f"R$ {CANDIDATO.get('pretensao_pj_hora', '22')}/hora"
        elif eh_pj:
            return f"R$ {CANDIDATO.get('pretensao_pj_mensal', '4500')}/mês"
        return f"R$ {CANDIDATO.get('pretensao_clt', '3000')}"

    if any(p in pergunta_lower for p in ["indicad", "recomendad"]):
        return "Não fui indicado, candidatura espontânea."

    if any(p in pergunta_lower for p in ["deficiência", "pcd", "deficiente"]):
        return "Não possuo deficiência."

    prompt = (
        f"Responda a pergunta abaixo de forma direta e profissional em nome do candidato.\n\n"
        f"PERFIL DO CANDIDATO:\n{PERFIL_COMPLETO}\n\n"
        f"CONTEXTO DA VAGA: {contexto_vaga[:300]}\n\n"
        f"PERGUNTA: {pergunta}\n\n"
        f"REGRAS:\n"
        f"- Tom natural, profissional, direto\n"
        f"- Máximo 3 frases\n"
        f"- NÃO use frases de IA genéricas\n"
        f"- Se não tem experiência com algo, seja honesto\n"
        f"- Se pede experiência em algo que tem, mencione brevemente\n\n"
        f"RESPOSTA:"
    )
    try:
        return chamar_llm(prompt, max_tokens=200, temperature=0.4)
    except Exception:
        # LLM fora: fallback NEUTRO — não fabrica disponibilidade nem
        # experiência que o candidato não declarou (a resposta antiga
        # afirmava "disponibilidade imediata" do nada).
        log_warn("    [killer] LLM indisponível na pergunta aberta — resposta neutra")
        return "Gostaria de alinhar os detalhes da vaga em entrevista."
