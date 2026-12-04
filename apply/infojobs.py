"""
infojobs.py — Automação completa do InfoJobs
Fluxo: Login → Buscar vagas → Fechar modal → Responder killer questions → Candidatar

VERSÃO v1.5:
  - LLM: somente provedores cadastrados na UI do Trivor (config.yaml → ia,
    ativo em 1º, demais em ordem de cadastro) — sem chaves LLM no .env
    · Nenhum cadastrado, ou todos falharem → fallback local (zero API)

VERSÃO v1.4:
  - Salvamento de respostas e carta de apresentação no relatório
  - _fallback_local_carta inteligente por categoria de vaga

VERSÃO v1.3:
  - Fallback local inteligente para perguntas abertas

VERSÃO v1.1/1.2:
  - Killer questions de múltipla escolha corrigidas
  - Fallback local para múltipla escolha
"""

import contextlib
import os
import re
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from common import dryrun, loginonly, pagelens, perfil, segredo
from common import llm as _llm_lib
from common.browser import aba_morta, reabrir_aba
from dotenv import load_dotenv
from playwright.sync_api import Page, sync_playwright

# F6c: .env cifrado (TRIVOR_FERNET_KEY) → tmp plaintext 0600; sem chave →
# None (auto-detect de sempre).
load_dotenv(segredo.hidratar_env())


# ══════════════════════════════════════════════════════════════════════════════
#  PERFIL DO CANDIDATO
# ══════════════════════════════════════════════════════════════════════════════


def _perfil_ctx(config: dict) -> str:
    """Contexto completo do candidato (common/perfil.py) — substitui o bloco
    estático antigo: a IA vê tudo que o usuário mantém na aba Perfil do Trivor
    (config.yaml + .env), com a lista de exclusões e regras de resposta."""
    return perfil.contexto_perfil(config)


# ══════════════════════════════════════════════════════════════════════════════
#  UTILITÁRIOS
# ══════════════════════════════════════════════════════════════════════════════


def carregar_config() -> dict:
    # F6c: lê cifrado se TRIVOR_FERNET_KEY ativo; sem chave, plain (no-op).
    return segredo.ler_yaml_secreto("config.yaml")


def log(msg: str):
    print(f"  {msg}")


_esperas_cfg: dict | None = None  # delay padrão lido uma vez por run


def esperar(page: Page, segundos: float | None = None):
    global _esperas_cfg
    s = segundos
    if s is None:
        if _esperas_cfg is None:
            _esperas_cfg = carregar_config()
        s = (_esperas_cfg.get("automacao") or {}).get("delay_entre_acoes", 1.5)
    page.wait_for_timeout(int(s * 1000))


# ══════════════════════════════════════════════════════════════════════════════
#  LLM ROUTER — somente provedores cadastrados na UI (config.yaml → ia)
#
#  Roteador: common.llm.chamar_ia — ativo em 1º, demais em ordem de
#  cadastro. Nenhum cadastrado ou todos falharem → None (fallback local).
# ══════════════════════════════════════════════════════════════════════════════


def _chamar_llm(
    prompt: str, config: dict, contexto: str = "", temperatura: float = 0.4
) -> str | None:
    """Roteador LLM: somente provedores cadastrados na UI (aba IA do Trivor).

    Nenhum cadastrado ou todos falharem → None (fallback local)."""
    try:
        return _llm_lib.chamar_ia(
            config,
            prompt,
            contexto=contexto,
            temperatura=temperatura,
            log_info=lambda m: log(m),
        )
    except _llm_lib.LLMError as exc:
        log(f"    [LLM] ❌ {exc} → usando fallback local")
        return None


# ══════════════════════════════════════════════════════════════════════════════
#  KILLER QUESTIONS
# ══════════════════════════════════════════════════════════════════════════════

_ATALHOS_RADIO: list[tuple[str, str]] = [
    (r"disponib", "Sim"),
    (r"imediata", "Sim"),
    (r"home\s*office|remoto|trabalhar\s*(de\s*)?casa", "Sim"),
    (r"híbrido|hibrido", "Sim"),
    (r"presencial", "Sim"),
    (r"superior|gradua|faculdade|universidade", "Sim"),
    (r"engenharia\s*de\s*software", "Sim"),
    (r"python", "Sim"),
    (r"javascript|js\b", "Sim"),
    (r"react\b", "Sim"),
    (r"php\b", "Sim"),
    (r"django", "Sim"),
    (r"sql\b|mysql|banco\s*de\s*dados", "Sim"),
    (r"git\b|github", "Sim"),
    (r"html|css\b", "Sim"),
    (r"api\s*rest|restful", "Sim"),
    (r"docker", "Sim"),
    (r"freelanc", "Sim"),
    (r"portfólio|portfolio", "Sim"),
    (r"deficiência|deficiente|pcd", "Não"),
    (r"\b(5|seis|6|sete|7|oito|8|dez|10)\s*anos", "Não"),
    (r"sênior|senior\b", "Não"),
    (r"java\b(?!script)", "Não"),
    (r"\bc#\b|\.net\b", "Não"),
    (r"kotlin|swift\b|flutter", "Não"),
    (r"sap\b|totvs|protheus", "Não"),
]


# ── Atalhos Sim/Não agora dirigidos pela config (config.yaml) ───────────────
# A tabela `_ATALHOS_RADIO` acima continua como FALLBACK: ela é a versão
# hardcoded do autor (skills pessoais dele) e só é usada quando a config NÃO
# traz tecnologias nem palavras de exclusão. Quando há config, as skills
# "Sim" vêm de `tecnologias` e as "Não" vêm de `busca.palavras_excluir`,
# somadas aos marcadores fixos PCD/sênior. Os fatos genéricos do candidato
# (disponibilidade, ensino superior, modelo de trabalho, freelancing...)
# não estão na config, então continuam fixos em qualquer caso.
_ATALHOS_GERAIS: list[tuple[str, str]] = [
    (r"disponib", "Sim"),
    (r"imediata", "Sim"),
    (r"home\s*office|remoto|trabalhar\s*(de\s*)?casa", "Sim"),
    (r"híbrido|hibrido", "Sim"),
    (r"presencial", "Sim"),
    (r"superior|gradua|faculdade|universidade", "Sim"),
    (r"engenharia\s*de\s*software", "Sim"),
    (r"freelanc", "Sim"),
    (r"portfólio|portfolio", "Sim"),
]
_ATALHOS_NAO_FIXOS: list[tuple[str, str]] = [
    (r"deficiência|deficiente|pcd", "Não"),
    (r"\b(5|seis|6|sete|7|oito|8|dez|10)\s*anos", "Não"),
    (r"sênior|senior\b", "Não"),
]


def atalhos_radio(config: dict) -> list[tuple[str, str]]:
    """Atalhos Sim/Não das killer questions — dirigidos pela config.

    - "Sim": cada tecnologia de `tecnologias` (dict nome→nível ou lista).
    - "Não": cada palavra de `busca.palavras_excluir` + os marcadores fixos
      PCD/sênior/anos.
    - Fatos genéricos do candidato (disponibilidade, formação, modelo de
      trabalho) entram sempre, pois não estão na config.

    Se a config não traz tecnologias NEM palavras de exclusão, devolve a
    tabela hardcoded `_ATALHOS_RADIO` (preserva o comportamento original)."""
    techs_raw = config.get("tecnologias") or {}
    techs = [
        str(t).strip() for t in (techs_raw.keys() if isinstance(techs_raw, dict) else techs_raw)
    ]
    techs = [t for t in techs if t]
    excluir = [str(w).strip() for w in ((config.get("busca") or {}).get("palavras_excluir") or [])]
    excluir = [w for w in excluir if w]

    if not techs and not excluir:
        return _ATALHOS_RADIO  # fallback: tabela hardcoded original

    resultado: list[tuple[str, str]] = list(_ATALHOS_GERAIS)
    resultado += [(re.escape(t), "Sim") for t in techs]
    resultado += list(_ATALHOS_NAO_FIXOS)
    resultado += [(re.escape(w), "Não") for w in excluir]
    return resultado


def _eh_pergunta_sim_nao(opcoes: list[dict]) -> bool:
    valores = {o["value"].strip().lower() for o in opcoes}
    return valores <= {"sim", "não", "nao", "yes", "no", "s", "n"}


def _escolher_opcao_multipla_escolha(
    pergunta: str, opcoes: list[dict], config: dict
) -> dict | None:
    lista_opcoes = "\n".join(f"{i + 1}. {o['label'] or o['value']}" for i, o in enumerate(opcoes))
    prompt = f"""Você está respondendo uma pergunta de processo seletivo em nome de um candidato.

PERFIL DO CANDIDATO (responda SOMENTE com base nele; a lista de exclusões vale):
{_perfil_ctx(config)}

PERGUNTA:
{pergunta}

OPÇÕES DISPONÍVEIS:
{lista_opcoes}

INSTRUÇÕES:
- Escolha a opção que melhor representa o candidato com base no perfil acima
- Responda APENAS com o número da opção (ex: "3")
- Não escreva mais nada além do número
- Formação, experiência, CNH, habilitação, senioridade → use SOMENTE o perfil acima
  (itens da lista de exclusões → escolha a opção que nega experiência: "Nenhum", "Não", "0 anos")
- Se pedir se já trabalhou na empresa, escolha "Não"
- Se pedir confirmação/concordância (ex: "li e concordo"), escolha essa opção

Número da opção escolhida:"""

    resposta = _chamar_llm(prompt, config, contexto="multipla_escolha", temperatura=0.0)
    if resposta:
        m = re.search(r"\b(\d+)\b", resposta.strip())
        if m:
            idx = int(m.group(1)) - 1
            if 0 <= idx < len(opcoes):
                log(
                    f"    ✓ LLM escolheu opção {idx + 1}: '{opcoes[idx]['label'] or opcoes[idx]['value']}'"
                )
                return opcoes[idx]
    return None


def _fallback_local_multipla_escolha(pergunta: str, opcoes: list[dict]) -> dict:
    p = pergunta.lower()
    labels_lower = [o["label"].lower() for o in opcoes]

    def achar(termo: str) -> dict | None:
        for i, lbl in enumerate(labels_lower):
            if termo in lbl:
                return opcoes[i]
        return None

    if any(
        x in p for x in ["formação", "escolaridade", "grau de instrução", "nível de escolaridade"]
    ):
        for t in [
            "superior cursando",
            "ensino superior cursando",
            "graduação cursando",
            "superior incompleto",
            "cursando",
        ]:
            r = achar(t)
            if r:
                return r
        for t in ["superior completo", "ensino superior completo", "graduação completa"]:
            r = achar(t)
            if r:
                return r

    if any(
        x in p
        for x in [
            "experiência",
            "tempo de experiência",
            "anos de experiência",
            "experiência requisitada",
            "tempo na área",
        ]
    ):
        for t in [
            "mais de 01 ano",
            "mais de 1 ano",
            "acima de 1 ano",
            "acima de um ano",
            "mais de 2 anos",
            "mais de 3 anos",
        ]:
            r = achar(t)
            if r:
                return r
        for t in ["06 meses", "6 meses a", "6 meses"]:
            r = achar(t)
            if r:
                return r

    if any(x in p for x in ["cnh", "habilitação", "habilitacao", "carteira de motorista"]):
        for t in ["não possuo habilitação", "não possuo cnh", "não possuo", "não tenho"]:
            r = achar(t)
            if r:
                return r

    if any(x in p for x in ["inglês", "ingles", "english", "idioma", "língua"]):
        for t in ["básico", "basico"]:
            r = achar(t)
            if r:
                return r

    if any(
        x in p
        for x in [
            "já trabalhou",
            "trabalhou na empresa",
            "já foi colaborador",
            "ex-funcionário",
            "ex-colaborador",
            "sistema fiesc",
            "trabalhou no grupo",
            "faz parte do grupo",
        ]
    ):
        r = achar("não")
        if r:
            return r

    if any(
        x in p
        for x in [
            "declaro",
            "concordo",
            "li e concordo",
            "estou ciente",
            "aceito",
            "confirmo",
            "compreendo",
            "ciência",
        ]
    ):
        for t in ["li e concordo", "concordo", "aceito", "estou ciente", "sim"]:
            r = achar(t)
            if r:
                return r

    if any(
        x in p
        for x in [
            "bolsista",
            "bolsa",
            "cnpq",
            "ipt",
            "fapesp",
            "deficiência",
            "deficiente",
            "pcd",
            "reabilitado",
        ]
    ):
        r = achar("não")
        if r:
            return r

    if any(x in p for x in ["disponibilidade", "disponível", "início imediato"]):
        for t in ["sim", "imediata", "disponível"]:
            r = achar(t)
            if r:
                return r

    melhor = max(opcoes, key=lambda o: o.get("score", 0))
    if melhor.get("score", 0) > 0:
        return melhor

    log(f"    ⚠️  Fallback local sem regra para: '{pergunta[:60]}' — usando 1ª opção")
    return opcoes[0]


def pegar_texto_pergunta_infojobs(page: Page, id_killerquestion: str) -> str:
    try:
        texto = page.evaluate(f"""
            (() => {{
                const el = document.querySelector("[data-idkillerquestion='{id_killerquestion}']");
                if (!el) return '';
                let node = el;
                for (let i = 0; i < 8; i++) {{
                    node = node.parentElement;
                    if (!node) break;
                    if (node.classList && node.classList.contains('mb-32')) {{
                        const prev = node.previousElementSibling;
                        if (prev) return prev.innerText.trim();
                    }}
                }}
                return '';
            }})()
        """)
        return (texto or "").strip()
    except Exception:
        return ""


def _coletar_opcoes_grupo(page: Page, radios: list) -> list[dict]:
    opcoes = []
    for radio in radios:
        try:
            answer_id = radio.get_attribute("id") or ""
            value = radio.get_attribute("value") or ""
            score = int(radio.get_attribute("data-score") or "0")
            max_score = int(radio.get_attribute("data-maxscore") or "0")
            label_text = ""
            if answer_id:
                try:
                    lbl = page.query_selector(f"label[for='{answer_id}']")
                    if lbl:
                        label_text = lbl.inner_text().strip()
                except Exception:
                    pass
            opcoes.append(
                {
                    "answer_id": answer_id,
                    "value": value,
                    "label": label_text or value,
                    "score": score,
                    "max_score": max_score,
                    "element": radio,
                }
            )
        except Exception:
            continue
    return opcoes


def _clicar_opcao(page: Page, opcao: dict) -> bool:
    answer_id = opcao.get("answer_id", "")
    if answer_id:
        try:
            label = page.query_selector(f"label[for='{answer_id}']")
            if label:
                label.click()
                return True
        except Exception:
            pass
        try:
            opcao["element"].click(force=True)
            return True
        except Exception:
            pass
    return False


def responder_killer_questions(page: Page, config: dict) -> tuple[bool, dict]:
    """Retorna (encontrou: bool, respostas: dict[pergunta → resposta])."""
    respostas_salvas: dict[str, str] = {}

    try:
        form = page.query_selector("#KillerQuestionsForm")
        if not form:
            return False, respostas_salvas

        log("  📝 Killer questions detectadas, respondendo...")

        radios_grupos: dict[str, list] = {}
        for radio in page.query_selector_all("input[type='radio'][data-idkillerquestiontype]"):
            name = radio.get_attribute("name") or ""
            radios_grupos.setdefault(name, []).append(radio)

        for name, radio_els in radios_grupos.items():
            try:
                opcoes = _coletar_opcoes_grupo(page, radio_els)
                if not opcoes:
                    continue

                id_kq = radio_els[0].get_attribute("data-idkillerquestion") or ""
                pergunta = pegar_texto_pergunta_infojobs(page, id_kq) or name

                log(f"    ❓ {pergunta[:90]}")
                log(f"       Opções: {[o['label'][:30] for o in opcoes]}")

                if _eh_pergunta_sim_nao(opcoes):
                    resposta_str = None
                    for padrao, resp in atalhos_radio(config):
                        if re.search(padrao, pergunta.lower()):
                            resposta_str = resp
                            break

                    if not resposta_str:
                        prompt = f"""Responda APENAS com "Sim" ou "Não" (sem aspas, sem mais nada).

PERFIL DO CANDIDATO (responda SOMENTE com base nele; a lista de exclusões vale):
{_perfil_ctx(config)}

PERGUNTA: {pergunta}

Regras:
- "Sim" se o candidato genuinamente tem a habilidade/experiência/característica pedida
- "Não" se não tem
- Em caso de dúvida sobre concordância com termos, responda "Sim"

Resposta:"""
                        resp_llm = _chamar_llm(prompt, config, contexto="sim_nao", temperatura=0.0)
                        resposta_str = "Sim" if resp_llm and "sim" in resp_llm.lower() else "Não"

                    log(f"       → {resposta_str}")
                    respostas_salvas[pergunta] = resposta_str

                    clicou = False
                    for opcao in opcoes:
                        if opcao["value"].strip().lower() == resposta_str.lower():
                            _clicar_opcao(page, opcao)
                            clicou = True
                            break
                    if not clicou and opcoes:
                        _clicar_opcao(page, opcoes[-1])

                else:
                    opcao_escolhida = _escolher_opcao_multipla_escolha(pergunta, opcoes, config)
                    if not opcao_escolhida:
                        opcao_escolhida = _fallback_local_multipla_escolha(pergunta, opcoes)
                        log(f"       → Fallback local: '{opcao_escolhida['label'][:50]}'")
                    respostas_salvas[pergunta] = (
                        opcao_escolhida["label"] or opcao_escolhida["value"]
                    )
                    _clicar_opcao(page, opcao_escolhida)

                esperar(page, 0.4)

            except Exception as e:
                log(f"    ⚠️  Erro ao responder grupo '{name}': {e}")
                try:
                    fb = _coletar_opcoes_grupo(page, radio_els)
                    if fb:
                        _clicar_opcao(page, fb[-1])
                except Exception:
                    pass

        for textarea in page.query_selector_all("textarea[data-idkillerquestiontype]"):
            try:
                id_kq = textarea.get_attribute("data-idkillerquestion") or ""
                pergunta = pegar_texto_pergunta_infojobs(page, id_kq)
                if not pergunta:
                    pergunta = textarea.get_attribute("placeholder") or "Descreva sua experiência"

                log(f"    📝 Respondendo aberta: {pergunta[:80]}...")
                resposta = responder_pergunta_aberta(pergunta, config)
                textarea.click(force=True)
                textarea.fill(resposta)
                respostas_salvas[pergunta] = resposta
                log(f"       → {resposta[:80]}...")
                esperar(page, 0.5)

            except Exception as e:
                log(f"    ⚠️  Erro ao responder textarea: {e}")

        return True, respostas_salvas

    except Exception as e:
        log(f"  ⚠️  Erro ao processar killer questions: {e}")
        return False, respostas_salvas


# ══════════════════════════════════════════════════════════════════════════════
#  PERGUNTAS ABERTAS
# ══════════════════════════════════════════════════════════════════════════════


def _fallback_local_pergunta_aberta(pergunta: str) -> str:
    p = pergunta.lower()

    if any(
        x in p
        for x in [
            "conhecimento",
            "habilidade",
            "skill",
            "experiência técnica",
            "principais conhecimentos",
            "conhece",
            "domina",
            "sabe",
        ]
    ):
        return (
            "Tenho experiência sólida com Python, Django e React para desenvolvimento "
            "full stack, além de PHP, JavaScript, MySQL e APIs RESTful. Trabalho com "
            "Git, Docker e autenticação JWT em projetos reais desde 2022."
        )
    if any(
        x in p
        for x in [
            "por que",
            "porque",
            "motivação",
            "motivo",
            "interesse na vaga",
            "por qual razão",
            "o que te atrai",
            "o que te motivou",
        ]
    ):
        return (
            "Busco minha primeira experiência CLT para crescer como desenvolvedor em "
            "ambiente colaborativo. A vaga se alinha com meu stack atual e quero "
            "contribuir com o que já desenvolvi como freelancer."
        )
    if any(
        x in p
        for x in [
            "experiência profissional",
            "trajetória",
            "carreira",
            "histórico profissional",
            "fale sobre você",
            "conte sobre você",
            "se apresente",
            "apresentação",
        ]
    ):
        return (
            "Atuo como desenvolvedor web freelancer desde novembro de 2022, com foco "
            "em Python/Django, PHP e React. Desenvolvi sistemas de e-commerce, APIs "
            "RESTful, chatbots com IA e aplicações financeiras. Atualmente cursando "
            "Engenharia de Software na Estácio."
        )
    if any(
        x in p
        for x in [
            "formação",
            "escolaridade",
            "curso",
            "graduação",
            "faculdade",
            "universidade",
            "estuda",
        ]
    ):
        return "Engenharia de Software (cursando, 1º semestre) — Estácio de Sá, EAD."
    if any(x in p for x in ["pretensão", "salário", "remuneração", "expectativa salarial"]):
        return "R$ 3000"
    if any(
        x in p
        for x in [
            "horário",
            "turno",
            "período",
            "manhã",
            "tarde",
            "noite",
            "disponibilidade de horário",
            "qual horário",
        ]
    ):
        return "Tenho disponibilidade integral — manhã, tarde e noite."
    if any(
        x in p
        for x in [
            "cidade",
            "local",
            "deslocamento",
            "distância",
            "mora",
            "reside",
            "onde mora",
            "localização",
        ]
    ):
        return "Moro em Ribeirão Preto/SP e aceito remoto, híbrido ou presencial."
    if any(
        x in p
        for x in [
            "diferencial",
            "ponto forte",
            "destaque",
            "qualidade",
            "o que te diferencia",
            "por que te contratar",
        ]
    ):
        return (
            "Meu diferencial é a capacidade de entregar soluções completas de forma "
            "autônoma — do banco de dados à interface — com código limpo e foco em "
            "resultado. Tenho experiência real com IA, automação e APIs escaláveis."
        )
    if any(
        x in p
        for x in [
            "projeto",
            "portfólio",
            "portfolio",
            "o que já fez",
            "o que desenvolveu",
            "trabalhos anteriores",
        ]
    ):
        return (
            "Desenvolvi um chatbot com IA (Python/Django) que automatizou 80% do "
            "atendimento, um sistema financeiro completo (React/PHP/Docker) e uma "
            "API RESTful de e-commerce com autenticação JWT. Portfólio: "
            "portfolio--gabriel.vercel.app"
        )
    if any(
        x in p
        for x in [
            "ferramenta",
            "tecnologia",
            "linguagem",
            "framework",
            "stack",
            "qual linguagem",
            "qual tecnologia",
        ]
    ):
        return (
            "Trabalho com Python, Django, PHP, Laravel, JavaScript, React, MySQL, "
            "PostgreSQL, Docker, Git e APIs RESTful. Tenho certificações em HTML5, "
            "CSS3, JS, PHP e Django."
        )
    if any(x in p for x in ["inglês", "ingles", "idioma", "língua", "english"]):
        return "Inglês básico — consigo ler documentação técnica sem dificuldade."
    if any(
        x in p
        for x in ["equipe", "time", "colaboração", "trabalho em grupo", "colegas", "comunicação"]
    ):
        return (
            "Como freelancer trabalhei diretamente com clientes, alinhando expectativas "
            "e entregando dentro do prazo. Estou acostumado a comunicação clara e "
            "gestão de prioridades de forma autônoma."
        )
    if any(
        x in p
        for x in [
            "desafio",
            "dificuldade",
            "obstáculo",
            "problema que resolveu",
            "situação difícil",
        ]
    ):
        return (
            "Um dos maiores desafios foi integrar NLP e LLMs num chatbot para atender "
            "automaticamente clientes de e-commerce. Resolvi com pesquisa, testes "
            "iterativos e documentação constante, chegando a 80% de automação."
        )
    if any(
        x in p
        for x in [
            "objetivo",
            "plano",
            "meta",
            "onde quer chegar",
            "onde se vê",
            "futuro profissional",
        ]
    ):
        return (
            "Quero crescer como desenvolvedor full stack em ambiente colaborativo, "
            "aprofundar conhecimentos em arquitetura de software e contribuir com "
            "projetos que gerem impacto real."
        )
    if any(
        x in p
        for x in ["quando pode começar", "início", "disponibilidade", "quando estaria disponível"]
    ):
        return "Tenho disponibilidade imediata para início."

    return (
        "Tenho ~3 anos de experiência como desenvolvedor freelancer, com foco em "
        "Python, Django, React e PHP. Desenvolvo APIs, automações e interfaces "
        "completas, e busco minha primeira oportunidade CLT para crescer em equipe."
    )


def responder_pergunta_aberta(pergunta: str, config: dict) -> str:
    pergunta_lower = pergunta.lower()
    div = config.get("diversidade", {})
    candidato = config.get("candidato", {})

    if any(p in pergunta_lower for p in ["salari", "pretens", "remuner", "valor", "expectativa"]):
        eh_pj = any(
            p in pergunta_lower for p in ["pj", "pessoa jurídica", "pessoa juridica", "mei"]
        )
        return (
            f"R$ {candidato.get('pretensao_pj_mensal', '4500')}/mês"
            if eh_pj
            else f"R$ {candidato.get('pretensao_clt', '3000')}"
        )
    if any(p in pergunta_lower for p in ["indicad", "matrícula", "recomendad"]):
        return "Não"
    if any(p in pergunta_lower for p in ["deficiência", "deficiente", "pcd", "acessibilidade"]):
        return "Não possuo deficiência" if not div.get("pcd") else "Sim, possuo deficiência"
    if any(p in pergunta_lower for p in ["raça", "cor", "étnico", "etnia"]):
        return div.get("raca_cor", "Pardo")
    if any(p in pergunta_lower for p in ["gênero", "genero", "identidade de gênero"]):
        return div.get("genero", "Homem cisgênero")
    if any(p in pergunta_lower for p in ["orientação sexual", "orientacao sexual"]):
        return div.get("orientacao_sexual", "Heterossexual")
    if any(p in pergunta_lower for p in ["cnh", "carteira de habilitação", "habilitação"]):
        return "Não possuo CNH"
    if any(p in pergunta_lower for p in ["disponibilidade", "início", "quando pode começar"]):
        return "Disponibilidade imediata"
    if any(p in pergunta_lower for p in ["inglês", "ingles", "english"]):
        return "Nível básico, com boa capacidade de leitura técnica"

    prompt = f"""Você vai responder uma pergunta de processo seletivo em nome de um candidato de TI júnior.

PERFIL DO CANDIDATO (responda SOMENTE com base nele; a lista de exclusões vale):
{_perfil_ctx(config)}

PERGUNTA:
{pergunta}

REGRAS DE ESCRITA (MUITO IMPORTANTES):
- Escreva em português, tom profissional mas natural — como uma pessoa real escreveria
- NÃO use frases que pareçam geradas por IA como: "Certamente", "Com prazer", "Excelente pergunta"
- NÃO comece com "Sim" ou "Não" direto — desenvolva a resposta
- Seja honesto sobre o nível (júnior), mas mostre entusiasmo e disposição para aprender
- Entre 3 e 6 frases, máximo 400 caracteres
- Use linguagem direta, sem exageros, sem adjetivos desnecessários
- Não mencione o nome do candidato

Resposta:"""

    resposta = _chamar_llm(prompt, config, contexto="aberta", temperatura=0.6)
    return resposta or _fallback_local_pergunta_aberta(pergunta)


# ══════════════════════════════════════════════════════════════════════════════
#  CARTA DE APRESENTAÇÃO
# ══════════════════════════════════════════════════════════════════════════════


def _fallback_local_carta(titulo: str, descricao: str) -> str:
    """Carta personalizada por categoria quando todas as APIs falham."""
    t = (titulo + " " + descricao).lower()

    if any(
        x in t
        for x in [
            "suporte",
            "help desk",
            "helpdesk",
            "service desk",
            "field service",
            "assistente de ti",
            "atendimento técnico",
            "sustentação",
            "noc",
        ]
    ):
        return (
            "Tenho ~3 anos de experiência em desenvolvimento web com Python e React, "
            "o que me deu base sólida para atuar em suporte técnico: diagnostico "
            "problemas de sistemas, APIs e banco de dados com agilidade. Desenvolvi "
            "um chatbot que automatizou 80% do atendimento. Disponibilidade imediata."
        )
    if any(
        x in t
        for x in [
            "infraestrutura",
            "redes",
            "cloud",
            "devops",
            "sre",
            "sysadmin",
            "linux",
            "aws",
            "azure",
            "kubernetes",
        ]
    ):
        return (
            "Trabalho com Docker e containerização desde 2023, apliquei em produção "
            "no projeto GoMoney. Tenho familiaridade com Linux, Git e automação de "
            "processos. Busco aprofundar minha atuação em infraestrutura e cloud. "
            "Disponibilidade imediata."
        )
    if any(
        x in t
        for x in [
            "dados",
            "data",
            "bi",
            "business intelligence",
            "analytics",
            "power bi",
            "tableau",
            "etl",
            "pandas",
            "numpy",
            "cientista",
            "analista de dados",
        ]
    ):
        return (
            "Utilizo Python com Pandas e NumPy em projetos de processamento de dados "
            "e já desenvolvi dashboards com Chart.js integrados a MySQL. Tenho "
            "experiência com modelagem relacional e consultas complexas. "
            "Disponibilidade imediata."
        )
    if any(x in t for x in ["python", "django", "flask", "fastapi"]):
        return (
            "Desenvolvedor Python desde 2022 com projetos em produção usando Django "
            "e DRF. Construí API RESTful de e-commerce com JWT e chatbot com LLMs "
            "que automatizou 80% do atendimento. Disponibilidade imediata."
        )
    if any(x in t for x in ["php", "laravel", "wordpress", "codeigniter"]):
        return (
            "Trabalho com PHP desde 2022, desenvolvendo sistemas web e APIs RESTful. "
            "No GoMoney construí o backend com JWT, CRUD completo e MySQL. Tenho "
            "certificação PHP avançado (B7Web). Disponibilidade imediata."
        )
    if any(
        x in t
        for x in [
            "frontend",
            "front-end",
            "front end",
            "react",
            "vue",
            "angular",
            "next",
            "typescript",
            "javascript",
        ]
    ):
        return (
            "Desenvolvedor frontend com foco em React e TypeScript desde 2022. "
            "Construí e-commerce completo com Tailwind CSS e JWT, além de dashboards "
            "com Chart.js no GoMoney. Código limpo e componentizado. "
            "Disponibilidade imediata."
        )
    if any(x in t for x in ["full stack", "fullstack", "full-stack"]):
        return (
            "Desenvolvedor Full Stack com ~3 anos em Python/Django e React. Construí "
            "APIs RESTful, chatbot com IA (80% de automação) e sistema financeiro "
            "completo com Docker e JWT. Do banco de dados à interface. "
            "Disponibilidade imediata."
        )
    if any(x in t for x in ["mobile", "android", "ios", "flutter", "react native"]):
        return (
            "Minha base em React e APIs RESTful me permite evoluir rapidamente para "
            "React Native. Tenho experiência com JWT e consumo de APIs que são "
            "fundamentais no mobile. Disponibilidade imediata."
        )
    if any(
        x in t for x in ["qa", "qualidade", "testes", "quality assurance", "selenium", "cypress"]
    ):
        return (
            "Minha experiência full stack me deu visão clara sobre pontos de falha "
            "em APIs, banco de dados e interfaces. Já apliquei validação manual e "
            "automatizada nos meus projetos. Disponibilidade imediata."
        )
    if any(x in t for x in ["sap", "totvs", "erp", "protheus", "dynamics"]):
        return (
            "Tenho experiência em sistemas empresariais com Python, PHP e MySQL — "
            "modelagem de dados, integrações e automação de processos. Aprendo "
            "stacks específicas com rapidez. Disponibilidade imediata."
        )
    if any(x in t for x in ["estágio", "estagio", "trainee", "jovem aprendiz"]):
        return (
            "Estou cursando Engenharia de Software (1º semestre, Estácio) e tenho "
            "~3 anos de experiência prática como freelancer em Python, React e PHP. "
            "Busco minha primeira experiência formal. Disponibilidade imediata."
        )
    if any(
        x in t
        for x in ["administrativo", "governança", "gestão", "processos", "compliance", "business"]
    ):
        return (
            "Tenho experiência em automação de processos que reduziu erros em 30% "
            "e automatizou 80% de tarefas manuais. Visão técnica e de negócios "
            "combinadas. Disponibilidade imediata."
        )

    return (
        "Desenvolvedor Full Stack com ~3 anos em Python, Django, React e PHP. "
        "Desenvolvi APIs RESTful, chatbot com IA (80% automação) e sistema "
        "financeiro completo com Docker e JWT. Busco primeira experiência CLT. "
        "Disponibilidade imediata."
    )


def gerar_carta_apresentacao(titulo: str, descricao: str, config: dict) -> str:
    prompt = f"""Escreva uma carta de apresentação para uma candidatura de emprego.

PERFIL DO CANDIDATO (responda SOMENTE com base nele; a lista de exclusões vale):
{_perfil_ctx(config)}

VAGA:
Título: {titulo}
Descrição: {descricao[:600]}

REGRAS (MUITO IMPORTANTES):
- Máximo 800 caracteres (o campo aceita até 1000)
- Tom profissional, direto e natural — como uma pessoa real escreveria
- NÃO use frases genéricas de IA: "Venho por meio desta", "Prezado(a)", "Atenciosamente"
- NÃO use saudações formais de carta — vai direto ao ponto
- Destaque 1 ou 2 experiências/projetos relevantes para ESSA vaga específica
- Mencione disponibilidade e motivação de forma breve
- Seja honesto com o nível júnior, mas mostre resultado concreto
- Não mencione o nome do candidato

Carta:"""

    resposta = _chamar_llm(prompt, config, contexto="carta", temperatura=0.6)
    return resposta or _fallback_local_carta(titulo, descricao)


# ══════════════════════════════════════════════════════════════════════════════
#  LOGIN
# ══════════════════════════════════════════════════════════════════════════════


def fazer_login(page: Page, config: dict) -> bool:
    log("🔐 Fazendo login no InfoJobs...")
    email = os.environ.get("INFOJOBS_EMAIL")
    senha = os.environ.get("INFOJOBS_SENHA")
    if not email or not senha:
        log("❌ INFOJOBS_EMAIL ou INFOJOBS_SENHA não encontrados no .env!")
        return False
    try:
        page.goto(config["infojobs"]["url_login"], timeout=15000, wait_until="domcontentloaded")
        esperar(page, 2)
        for seletor in [
            "#onetrust-accept-btn-handler",
            "button:has-text('Aceitar todos')",
            "button:has-text('Aceitar')",
            ".js_cookiesAccept",
        ]:
            try:
                btn = page.query_selector(seletor)
                if btn and btn.is_visible():
                    btn.click()
                    log("  ✓ Popup de cookies fechado")
                    esperar(page, 1)
                    break
            except Exception:
                pass
        page.fill("#Email", email)
        esperar(page, 0.5)
        page.click(".js_loginButton")
        esperar(page, 2)
        campo_senha = page.query_selector("#Password")
        if campo_senha:
            campo_senha.fill(senha)
            esperar(page, 0.5)
            page.click(".js_loginButton")
            esperar(page, 3)
        if "login" in page.url.lower() or "account" in page.url.lower():
            log("❌ Falha no login. Verifique INFOJOBS_EMAIL e INFOJOBS_SENHA no .env")
            return False
        log("✅ Login realizado!")
        return True
    except Exception as e:
        log(f"❌ Erro no login: {e}")
        return False


# ══════════════════════════════════════════════════════════════════════════════
#  BUSCAR VAGAS
# ══════════════════════════════════════════════════════════════════════════════


def buscar_vagas_infojobs(page: Page, config: dict) -> list:
    palavras = config["busca"]["palavras_chave"]
    excluir = config["busca"]["palavras_excluir"]
    vagas_encontradas = []
    links_vistos = set()
    log("🔍 Buscando vagas no InfoJobs...\n")

    for palavra in palavras:
        try:
            url = f"{config['infojobs']['url_busca']}?palabra={palavra.replace(' ', '+')}"
            page.goto(url, timeout=15000, wait_until="domcontentloaded")
            esperar(page, 2)
            cards = page.query_selector_all(".js_rowCard")
            log(f"  [{palavra}] {len(cards)} vagas encontradas")
            for card in cards:
                try:
                    texto_card = (card.inner_text() or "").lower()
                    # fronteira de palavra: "java" não cai em "Javascript"
                    if perfil.titulo_excluido(texto_card, excluir):
                        continue
                    link_el = card.query_selector(".js_cardLink") or card.query_selector(
                        "a[href*='vaga-de']"
                    )
                    if not link_el:
                        continue
                    href = link_el.get_attribute("data-href") or link_el.get_attribute("href") or ""
                    if not href:
                        continue
                    if href.startswith("/"):
                        link = "https://www.infojobs.com.br" + href
                    elif href.startswith("http"):
                        link = href
                    else:
                        link = "https://www.infojobs.com.br/" + href
                    if link in links_vistos:
                        continue
                    links_vistos.add(link)
                    titulo_el = card.query_selector("h2")
                    titulo = titulo_el.inner_text().strip() if titulo_el else palavra
                    local = ""
                    for linha in texto_card.split("\n"):
                        if " - " in linha and any(
                            uf in linha.upper()
                            for uf in ["SP", "RJ", "MG", "PR", "SC", "RS", "GO", "BA", "CE", "PE"]
                        ):
                            local = linha.strip()
                            break
                    vagas_encontradas.append(
                        {"titulo": titulo, "link": link, "local": local, "palavra_chave": palavra}
                    )
                    log(f"    ✅ {titulo} | {local}")
                except Exception as e:
                    log(f"    ⚠️  Erro num card: {e}")
        except Exception as e:
            log(f"⚠️  Erro buscando '{palavra}': {e}")

    log(f"\n📋 Total de vagas novas: {len(vagas_encontradas)}")
    return vagas_encontradas


# ══════════════════════════════════════════════════════════════════════════════
#  FECHAR MODAL
# ══════════════════════════════════════════════════════════════════════════════


def fechar_modal_se_existir(page: Page):
    for seletor in [
        "#modalCreateAlert [data-dismiss='modal']",
        ".modal.show [data-dismiss='modal']",
        ".modal.show [data-bs-dismiss='modal']",
        ".modal.show .modal-header .btn",
        ".toast.show .js_toastClose",
    ]:
        try:
            el = page.query_selector(seletor)
            if el and el.is_visible():
                el.click()
                log("  ✓ Modal/popup fechado")
                esperar(page, 0.8)
                break
        except Exception:
            pass


def fechar_banner_cookie(page: Page):
    """Didomi: o banner de consentimento intercepta TODOS os cliques da página.

    Sem fechá-lo, o primeiro clique no botão trava 30s com
    'subtree intercepts pointer events' (#didomi-popup). Aceitar cookies
    é inofensivo — não envia candidatura. O consent persiste em cookie,
    então só aparece na primeira navegação de um perfil novo.
    """
    for seletor in [
        "#didomi-notice-agree-button",
        "#didomi-accept-button",
        "button.didomi-button--accept",
    ]:
        try:
            el = page.query_selector(seletor)
            if el and el.is_visible():
                el.click()
                log("  ✓ Banner de cookie fechado")
                esperar(page, 0.8)
                return
        except Exception:
            pass


# ══════════════════════════════════════════════════════════════════════════════
#  CARTA — helper de envio
# ══════════════════════════════════════════════════════════════════════════════


def tentar_enviar_carta(page: Page, titulo: str, descricao: str, config: dict) -> str:
    carta_gerada = ""
    try:
        btn_carta = page.query_selector("#btnLetterToCompany")
        if not btn_carta or not btn_carta.is_visible():
            return carta_gerada
        log("  ✉️  Carta de apresentação disponível, anexando...")
        btn_carta.click()
        esperar(page, 1.5)
        textarea_carta = page.query_selector("#LetterToCompany")
        if not textarea_carta:
            return carta_gerada
        carta_gerada = gerar_carta_apresentacao(titulo, descricao, config)
        textarea_carta.click(force=True)
        textarea_carta.fill(carta_gerada)
        log(f"  ✓ Carta gerada: {carta_gerada[:80]}...")
        esperar(page, 0.5)
        btn_anexar = page.query_selector("#btnSendLetterToCompanyModal")
        if btn_anexar and btn_anexar.is_visible():
            btn_anexar.click()
            esperar(page, 2)
            log("  ✅ Carta anexada!")
    except Exception as e:
        log(f"  ⚠️  Erro ao enviar carta: {e}")
    return carta_gerada


# ══════════════════════════════════════════════════════════════════════════════
#  FLUXO DE CANDIDATURA
# ══════════════════════════════════════════════════════════════════════════════


def candidatar_vaga_infojobs(page: Page, vaga: dict, config: dict) -> dict:
    resultado = {
        "vaga": vaga["titulo"],
        "link": vaga["link"],
        "local": vaga.get("local", ""),
        "site": "InfoJobs",
        "status": "erro",
        "data": datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m/%Y"),
        "horario": datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%H:%M:%S"),
        "curriculo": "perfil InfoJobs",
        "respostas": {},
        "carta": "",
    }
    try:
        log(f"\n🚀 Abrindo vaga: {vaga['titulo']}")
        page.goto(vaga["link"], timeout=15000, wait_until="domcontentloaded")
        esperar(page, 2)
        fechar_modal_se_existir(page)
        fechar_banner_cookie(page)

        btn_candidatar = None
        for seletor in [
            "a.js_btApplyVacancy",
            "a[data-iv]",
            "a:has-text('CANDIDATAR-ME')",
            "a:has-text('Candidatar-me')",
            "button:has-text('CANDIDATAR-ME')",
        ]:
            try:
                el = page.query_selector(seletor)
                if el and el.is_visible():
                    btn_candidatar = el
                    break
            except Exception:
                pass

        if not btn_candidatar:
            log("  ❌ Botão 'Candidatar-me' não encontrado")
            resultado["status"] = "botao_nao_encontrado"
            return resultado

        btn_candidatar.click()
        esperar(page, 2)

        aviso = page.query_selector("#WarningVacancyToast")
        if aviso and aviso.is_visible():
            log("  ⏭️  Já candidatado anteriormente, pulando...")
            resultado["status"] = "ja_candidatado"
            return resultado

        fechar_modal_se_existir(page)
        esperar(page, 1)
        fechar_banner_cookie(page)  # banner reaparece na página das perguntas

        descricao = ""
        try:
            desc_el = page.query_selector(".js_vacancyDataPanels p")
            if desc_el:
                descricao = desc_el.inner_text().strip()[:800]
        except Exception:
            pass

        if dryrun.ativo():
            log(
                "  [dry-run] formulário com perguntas carregado — parando antes de preencher (nada enviado)"
            )
            resultado["status"] = dryrun.STATUS
            return resultado
        _, respostas_kq = responder_killer_questions(page, config)
        resultado["respostas"] = respostas_kq

        # Supervisor de tela: overlay que o flow clássico não conhece (layout
        # mudou, modal novo apareceu entre KQ e submit). Camada de texto e
        # captcha correm SEM LLM; só overlay "estranho" chama o LLM.
        def _chamar_resgate(prompt: str, max_tokens: int = 300) -> str:
            return (
                _chamar_llm(prompt, config, contexto=vaga.get("titulo", ""), temperatura=0.4) or ""
            )

        bloqueio = pagelens.tratar_bloqueio_pw(page, chamar=_chamar_resgate, log=log)
        if bloqueio["tipo"] == "fechou":
            if bloqueio["el"] is not None:
                with contextlib.suppress(Exception):
                    bloqueio["el"].click()
            log(f"  [bloqueio] modal fechado antes do submit: {bloqueio['detalhe'][:80]}")
            esperar(page, 1.5)
        elif bloqueio["tipo"] == "captcha":
            log(
                f"  [bloqueio] desafio humano no meio do flow — aguardando: "
                f"{bloqueio['detalhe'][:80]}"
            )
            esperar(page, 10)

        # F5: porta de seleção compartilhada p/ o botão de concluir os KQ.
        # Nativo (#btnKillerQuestionsAccept) é o happy path; se o site
        # renomeou o id, o resgate do próprio bot (mesmo _chamar_resgate do
        # supervisor de overlay) lê a tela e acha o botão que CONFIRMA.
        from common import wizard

        wizard.executar_passo(
            page,
            wizard.WizardStep(
                ["#btnKillerQuestionsAccept"],
                objetivo=(
                    "botão que CONFIRMA/CONCLUI as perguntas killer e continua "
                    "o fluxo de candidatura (NUNCA 'Voltar'/'Cancelar')"
                ),
                chamar=_chamar_resgate,
                log=log,
                nome="concluir-kq",
                # O fluxo original não tinha espera pós-clique aqui — o poll
                # de confirmação logo abaixo fornece o pacing (preservado).
                delay_pós_segundos=0,
            ),
            "click",
        )

        # "enviado" exige a tela de confirmação do site — ter clicado no
        # botão não prova envio (o formulário pode fechar sem enviar). A
        # tela às vezes demora mais que 3 s fixos: se faz poll por até
        # 15 s, para não contar "enviado" como "sem confirmação".
        confirmacao = None
        for _ in range(15):
            for seletor in ["div.text-success h3", "h3:has-text('Você se candidatou')"]:
                try:
                    confirmacao = page.query_selector(seletor)
                    if confirmacao:
                        break
                except Exception:
                    pass
            if confirmacao:
                break
            page.wait_for_timeout(1000)

        if confirmacao:
            log("  ✅ Candidatura enviada!")
            resultado["status"] = "enviado"
            fechar_modal_se_existir(page)
            resultado["carta"] = tentar_enviar_carta(page, vaga["titulo"], descricao, config)
        else:
            # Parada "invisível": sem confirmação e sem botão — tenta o
            # supervisor de novo (overlay pode estar escondendo a tela de ok).
            bloqueio2 = pagelens.tratar_bloqueio_pw(page, chamar=_chamar_resgate, log=log)
            if bloqueio2["tipo"] == "fechou":
                if bloqueio2["el"] is not None:
                    with contextlib.suppress(Exception):
                        bloqueio2["el"].click()
                esperar(page, 3)
                for seletor in ["div.text-success h3", "h3:has-text('Você se candidatou')"]:
                    with contextlib.suppress(Exception):
                        if page.query_selector(seletor):
                            log("  ✅ Candidatura enviada (após resgate do overlay)!")
                            resultado["status"] = "enviado"
                            break
            else:
                log(
                    f"  [bloqueio] sem confirmação após resgate: "
                    f"{bloqueio2['detalhe'][:80] or 'tela livre (mudou o layout?)'}"
                )
            if resultado["status"] != "enviado":
                if bloqueio2["tipo"] in ("indeciso", "captcha"):
                    resultado["status"] = (
                        "modal_nao_resolvido"
                        if bloqueio2["tipo"] == "indeciso"
                        else "captcha_nao_resolvido"
                    )
                else:
                    log("  ⚠️  Candidatura pode ter sido enviada — sem confirmação clara")
                    resultado["status"] = "preenchido_sem_confirmacao"
            fechar_modal_se_existir(page)

    except Exception as e:
        log(f"  ❌ Erro: {e}")
        resultado["status"] = f"erro: {e!s}"

    return resultado


# ══════════════════════════════════════════════════════════════════════════════
#  LOG / RELATÓRIO
# ══════════════════════════════════════════════════════════════════════════════

# Fonte única do histórico (common/relatorio.py): leitor cru da blacklist
# + escritor (atômico + .bak) — os nomes locais seguem iguais nos call
# sites, a lógica vive no módulo compartilhado.
from common.relatorio import Relatorio, links_ja_candidatados

RELATORIO_INFOJOBS = Relatorio(arquivo=Path("relatorio") / "candidaturas.json", site="InfoJobs")


def _formatar_respostas_txt(respostas: dict) -> str:
    if not respostas:
        return "    (sem killer questions)\n"
    linhas = []
    for pergunta, resposta in respostas.items():
        linhas.append(f"    ❓ {pergunta}")
        for linha in str(resposta).splitlines():
            linhas.append(f"       → {linha}")
    return "\n".join(linhas) + "\n"


def _formatar_carta_txt(carta: str) -> str:
    if not carta:
        return "    (sem carta de apresentação)\n"
    linhas = ["    ✉️  Carta de Apresentação:"]
    palavras = carta.split()
    linha_atual = "    "
    for palavra in palavras:
        if len(linha_atual) + len(palavra) + 1 > 84:
            linhas.append(linha_atual.rstrip())
            linha_atual = "    " + palavra + " "
        else:
            linha_atual += palavra + " "
    if linha_atual.strip():
        linhas.append(linha_atual.rstrip())
    return "\n".join(linhas) + "\n"


def salvar_log(candidaturas_novas: list):
    os.makedirs("relatorio", exist_ok=True)
    hoje = datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%Y-%m-%d")

    # ── JSON — contrato {candidaturas, ja_candidatado}, escrita atômica +
    # .bak (Relatorio): se o arquivo travar na OneDrive, a versão anterior
    # continua íntegra para os outros bots; a escrita direta antiga podia
    # deixar o JSON cortado — e JSON cortado zerava a dedup global.
    # O lock (sidecar .lock) serializa o read-modify-write: dois bots
    # rodando ao mesmo tempo (ex: gupy + infojobs) não perdem a entrada
    # um do outro.
    with RELATORIO_INFOJOBS.lock():
        rel = RELATORIO_INFOJOBS.carregar()
        for c in candidaturas_novas:
            if not isinstance(c, dict):
                continue
            rel["candidaturas"].append(c)
            if c.get("status") == "enviado" and c.get("link"):
                if c["link"] not in rel["ja_candidatado"]:
                    rel["ja_candidatado"].append(c["link"])
        RELATORIO_INFOJOBS.salvar(rel)
    todas_candidaturas = rel["candidaturas"]
    ja_candidatado_atualizado = rel["ja_candidatado"]

    resumo = f"relatorio/infojobs_{hoje}.txt"
    enviadas = [c for c in candidaturas_novas if c["status"] == "enviado"]

    with open(resumo, "a", encoding="utf-8") as f:
        if f.tell() == 0:
            f.write(f"📊 INFOJOBS — {hoje}\n{'=' * 50}\n\n")
            f.write(f"✅ Enviadas: {len(enviadas)}/{len(candidaturas_novas)}\n\n")
        for c in candidaturas_novas:
            f.write(f"[{c['status'].upper()}] {c['vaga']} | {c.get('local', '')}\n")
            f.write(f"  🔗 {c['link']}\n")
            f.write(f"  🕐 {c.get('data', '')} {c.get('horario', '')}\n\n")
            f.write("  📋 Respostas das Killer Questions:\n")
            f.write(_formatar_respostas_txt(c.get("respostas", {})))
            f.write("\n")
            f.write(_formatar_carta_txt(c.get("carta", "")))
            f.write("\n" + "-" * 50 + "\n\n")

    print(f"\n  📄 Relatório salvo: {resumo}")
    print(
        f"  📝 Total histórico: {len(todas_candidaturas)} candidaturas | "
        f"{len(ja_candidatado_atualizado)} links na blacklist"
    )


# ══════════════════════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════════════════════


def main():
    print("""
╔══════════════════════════════════════════╗
║       🤖 JOB HUNTER — INFOJOBS  v1.5    ║
╚══════════════════════════════════════════╝
    """)

    config = carregar_config()

    # Botão "Logar" da UI (só-login): o que importa é a sessão — o check de
    # IA abaixo vale para o fluxo de candidatura.
    if not loginonly.ativo():
        # IA: somente provedores cadastrados na UI (config.yaml → ia, aba IA)
        if not _llm_lib.providers_ativos(config):
            print("❌ Sem IA configurada: cadastre um provedor na aba IA do Trivor")
            return

    if not os.environ.get("INFOJOBS_SENHA"):
        print("❌ INFOJOBS_SENHA não configurada no .env!")
        if loginonly.ativo():
            print("    [só-login] sem credencial não dá para garantir a sessão — falha")
            raise SystemExit(1)
        return

    ja_candidatados = links_ja_candidatados()
    print(f"  📋 Links já candidatados na blacklist: {len(ja_candidatados)}")

    cdp_port = int(config.get("automacao", {}).get("cdp_port", 9333))
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=(config.get("automacao") or {}).get("headless", False),
            args=[f"--remote-debugging-port={cdp_port}"],
        )
        # Leitor estrutural (crawl4ai anexa nesta porta e lê a página viva)
        pagelens.habilitar_leitor(f"http://127.0.0.1:{cdp_port}")
        print(f"  🔎 Leitor estrutural: CDP porta {cdp_port}")
        context = browser.new_context(
            viewport={"width": 1920, "height": 1080},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0",
        )
        page = context.new_page()

        if not fazer_login(page, config):
            browser.close()
            if loginonly.ativo():
                print(
                    "❌ [só-login] login InfoJobs falhou — verifique INFOJOBS_EMAIL/INFOJOBS_SENHA no .env"
                )
                raise SystemExit(1)
            return

        # Botão "Validar credenciais" da UI: sem sessão persistente neste
        # bot — o login por .env acabou de dar certo, isso é o status
        if loginonly.ativo():
            print("✅ Credenciais InfoJobs validadas — modo só-login, encerrando")
            browser.close()
            return

        vagas = buscar_vagas_infojobs(page, config)
        vagas_novas = [v for v in vagas if v["link"] not in ja_candidatados]

        # Cota diária já desconta as vagas enviadas hoje — antes, um bot que
        # rodou mais cedo no dia reabria a cota inteira.
        automacao = config.get("automacao") or {}
        max_dia = int(automacao.get("max_candidaturas_por_dia", 10))
        enviadas_hoje = RELATORIO_INFOJOBS.hoje(RELATORIO_INFOJOBS.carregar())
        restantes = max(0, max_dia - enviadas_hoje)
        if enviadas_hoje:
            print(
                f"⏳ InfoJobs já enviou {enviadas_hoje} hoje — cota de {max_dia} deixa {restantes}"
            )
        vagas_novas = vagas_novas[:restantes]

        print(f"\n🎯 Vagas para candidatar: {len(vagas_novas)}")
        print("=" * 50)

        candidaturas = []
        try:
            for i, vaga in enumerate(vagas_novas, 1):
                # Tab cravou (anti-bot do site): o browser segue vivo, só a
                # página morreu — reabre no mesmo contexto (o login persiste)
                # e continua: cada vaga navega pelo próprio link.
                if aba_morta(page):
                    print(f"⚠️ Tab travou — reabrendo e seguindo pela vaga {i}")
                    page = reabrir_aba(page)
                print(f"\n[{i}/{len(vagas_novas)}]")
                resultado = candidatar_vaga_infojobs(page, vaga, config)
                if dryrun.ativo():
                    if resultado.get("status") == dryrun.STATUS:
                        print("[dry-run] cheguei no formulário — parando sem salvar nada")
                        break
                    print(
                        f"[dry-run] {resultado.get('status')} — sem chegar no formulário; tentando a próxima vaga"
                    )
                    continue
                candidaturas.append(resultado)
                salvar_log([resultado])
                time.sleep((config.get("automacao") or {}).get("delay_entre_vagas", 1.5))
        finally:
            browser.close()

    print("\n" + "=" * 50)
    enviadas = [c for c in candidaturas if c["status"] == "enviado"]
    print(f"✅ Enviadas: {len(enviadas)}/{len(candidaturas)}")
    print("\n🏁 Finalizado!")


if __name__ == "__main__":
    main()
