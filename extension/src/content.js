/**
 * Trivor — LinkedIn Profile Exporter
 * Content Script v3.6 — Extração SEM navegar para /details/
 *
 * Estratégia: extrair TUDO da página principal do perfil,
 * clicando em "Exibir todos" e fazendo scroll para carregar conteúdo lazy.
 */
"use strict";

const $$ = (sel, ctx = document) => Array.from(ctx.querySelectorAll(sel));
const $ = (sel, ctx = document) => ctx.querySelector(sel);
const clean = (s = "") => (s || "").replace(/\s+/g, " ").trim();
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// Abortar extração: definido quando o popup envia { action: "ABORT" } e
// verificado nas fronteiras de passo (rounds de expansão, seções), de
// modo que o passo em curso termina e os próximos são pulados.
let shouldStop = false;

const SKIP_KEYWORDS = [
  "editar",
  "edit",
  "añadir",
  "add",
  "criar",
  "criar novo",
  "seguir",
  "follow",
  "conectar",
  "connect",
  "curtir",
  "like",
  "enviar",
  "send",
  "salvar",
  "save",
  "agendar",
  "schedule",
  "configurar",
  "settings",
  "gerenciar",
  "manage",
  "publicar",
  "publish",
  "descartar",
  "discard",
  "cancelar",
  "cancel",
  "remover",
  "remove",
];

function detectLang() {
  const l = (document.documentElement.lang || "").toLowerCase();
  if (l.startsWith("pt")) return "pt";
  if (l.startsWith("es")) return "es";
  return "en";
}

function getNodeText(node) {
  if (!node) return "";
  const c = node.cloneNode(true);
  $$("script,style,noscript,svg,img,button,a,link,meta,iframe", c).forEach(
    (e) => e.remove(),
  );
  return clean(c.innerText || c.textContent || "");
}

// =========================================================================
// 1. Expandir botões "…mais" / "ler mais" (seguro)
// =========================================================================
async function expandAllTextButtons() {
  const EXPAND = [
    "… mais",
    "…mais",
    "ler mais",
    "read more",
    "leer más",
    "ver mais",
    "show more",
    "mostrar mais",
    "mostrar más",
    "ver tudo",
    "see all",
    "view all",
    "show all",
  ];

  if (/\/edit\//i.test(location.href)) return 0;
  let clicked = 0;
  for (let round = 0; round < 10; round++) {
    // Aborta na fronteira do próximo round: cliques já despachados terminam,
    // mas novas rodadas de expansão são puladas quando shouldStop está ativo.
    if (shouldStop) break;
    let found = false;
    $$("button", document)
      .filter((b) => {
        if (b.disabled || b.offsetParent === null) return false;
        if (b.closest('[data-testid="dialog"]') !== null) return false;
        if (b.closest("form") !== null) return false;
        const text = clean(b.innerText || "").toLowerCase();
        return (
          EXPAND.some(
            (kw) =>
              text === kw.toLowerCase() ||
              text.endsWith(" " + kw.toLowerCase()) ||
              text.includes("…" + kw.toLowerCase()),
          ) &&
          !SKIP_KEYWORDS.some((kw) => text.includes(kw) && text.length < 40)
        );
      })
      .forEach((b) => {
        try {
          b.click();
          clicked++;
          found = true;
        } catch (err) {
          console.warn("[Trivor] Clique no botão de expansão falhou:", err);
        }
      });

    $$('[aria-expanded="false"]', document).forEach((el) => {
      if (el.closest('[data-testid="dialog"]') !== null) return;
      if (el.closest("form") !== null) return;
      const label = (el.getAttribute("aria-label") || "").toLowerCase();
      if (
        /(mais|more|expand|all|todos|ver tudo)/i.test(label) &&
        !SKIP_KEYWORDS.some((kw) => label.includes(kw))
      ) {
        try {
          el.click();
          clicked++;
          found = true;
        } catch (err) {
          console.warn("[Trivor] Clique em aria-expanded falhou:", err);
        }
      }
    });
    if (!found && round > 3) break;
    await sleep(80);
  }
  await sleep(200);
  return clicked;
}

// =========================================================================
// 2. Scroll para carregar conteúdo lazy
// =========================================================================
async function scrollToLoad(maxScrolls = 15) {
  for (let i = 0; i < maxScrolls; i++) {
    window.scrollTo(0, document.body.scrollHeight);
    await sleep(400);
    // Para se não houver mais conteúdo para carregar
    if (document.documentElement.scrollHeight <= window.innerHeight + 2000)
      break;
  }
  window.scrollTo(0, 0);
  await sleep(300);
}

// =========================================================================
// 3. Aguardar elemento aparecer
// =========================================================================
function waitForSelector(sel, timeout = 10000) {
  return new Promise((resolve) => {
    const start = Date.now();
    const check = () => {
      if ($(sel)) {
        resolve(true);
        return;
      }
      if (Date.now() - start > timeout) {
        resolve(false);
        return;
      }
      setTimeout(check, 300);
    };
    check();
  });
}

// =========================================================================
// 4. Extrair seção "Sobre"
// =========================================================================
function extractAbout() {
  const el = $$("span").find((s) => {
    const text = clean(s.innerText || "").toLowerCase();
    return text.startsWith("sobre") || text.startsWith("about");
  });
  if (!el) return "";
  const sec = el.closest("section") || el.parentElement;
  if (!sec) return "";
  // Pega o texto após o heading "Sobre"
  let found = false;
  let result = "";
  const walker = document.createTreeWalker(sec, NodeFilter.SHOW_TEXT, null);
  let node;
  while ((node = walker.nextNode())) {
    const t = clean(node.textContent);
    if (!found) {
      if (
        t.toLowerCase().includes("sobre") ||
        t.toLowerCase().includes("about")
      )
        found = true;
      continue;
    }
    if (t.length > 3 && result.length < 3000) result += t + " ";
  }
  return clean(result);
}

// =========================================================================
// 5. Extrair experiências da página principal
// =========================================================================
function extractExperiences() {
  const items = [];
  const cards = $$('[data-testid="experience-card"], [class*="experience"]');
  if (cards.length === 0) {
    // Fallback
    const sections = $$("section");
    for (const sec of sections) {
      const text = getNodeText(sec);
      if (
        text.includes("Empresa") ||
        text.includes("Cargo") ||
        /\d{4}/.test(text)
      ) {
        const lines = text.split("\n").filter((l) => clean(l).length > 3);
        if (lines.length >= 2) items.push(text);
      }
    }
  } else {
    for (const card of cards) {
      const text = getNodeText(card);
      if (
        text.length > 20 &&
        text.length < 2000 &&
        !/exibir|ver mais|ler mais/i.test(text)
      ) {
        items.push(text);
      }
    }
  }
  return items;
}

// =========================================================================
// 6. Extrair atividades (sem navegar — apenas texto visível na home)
// =========================================================================
function extractActivities() {
  const items = [];
  // Procura a seção "Atividade recente" no perfil
  const actSec = $$('section, [class*="section"]').find((sec) => {
    const t = getNodeText(sec).toLowerCase();
    return t.includes("atividade recente") || t.includes("recent activity");
  });
  if (actSec) {
    const cards = $$('li, [class*="card"], [class*="artifact"]', actSec);
    for (const card of cards) {
      const text = getNodeText(card);
      if (
        text.length > 20 &&
        text.length < 1500 &&
        !/exibir|ver mais|ler mais|mostrar mais/i.test(text)
      ) {
        items.push(text);
      }
    }
  }
  return items;
}

// =========================================================================
// 7. Extração principal — TUDO em uma página só
// =========================================================================
async function extractMainPage() {
  const lang = detectLang();

  // Coleta dados do topo
  const nameEl = $("h1, .text-heading-xlarge", document);
  const headlineEl = $(".text-body-medium.break-words", document);
  const locEl = $(".text-body-small.inline.t-black--light", document);

  // Expande botões "...mais" na página (NUNCA clica "Exibir todos" globalmente — isso navega para outras páginas)
  const expansions = await expandAllTextButtons();
  await scrollToLoad(10);
  await sleep(800);

  let expansions2 = 0;
  if (!shouldStop) {
    // Aborta na fronteira do próximo passo: se Stop foi acionado durante a
    // primeira passada, a segunda (expansão + scroll) é pulada.
    // Segunda passada de expansão após scroll
    expansions2 = await expandAllTextButtons();
    await scrollToLoad(5);
    await sleep(500);
  }

  const data = {
    nome: nameEl ? clean(nameEl.innerText) : "",
    headline: headlineEl ? clean(headlineEl.innerText) : "",
    localizacao: locEl ? clean(locEl.innerText) : "",
    sobre: extractAbout(),
    experiencias: extractExperiences(),
    atividades: extractActivities(),
    idioma: lang,
    expansoes: expansions + expansions2,
  };

  // Modal de preferências de emprego
  const detailsBtn = $$("a, button").find((el) => {
    if (el.closest('[data-testid="dialog"]') !== null) return false;
    const t = clean(el.innerText || "").toLowerCase();
    return t === "exibir detalhes" || t === "view details";
  });
  if (detailsBtn && !shouldStop) {
    try {
      detailsBtn.click();
      await sleep(1000);
      const dialog = $('dialog[open], [role="dialog"]', document);
      if (dialog) {
        data.preferencias_emprego = getNodeText(dialog);
        const closeBtn = $(
          'button[aria-label="Fechar"], button[aria-label="Close"]',
          dialog,
        );
        if (closeBtn) {
          closeBtn.click();
          await sleep(500);
        } else {
          document.dispatchEvent(
            new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
          );
          await sleep(300);
        }
      }
    } catch (err) {
      console.warn("[Trivor] Falha ao abrir detalhes de preferências:", err);
    }
  }

  // Agora extrai cada seção clicando em "Exibir todos" e scrollando.
  // Ordem: Formação, Certificações, Projetos, Habilidades, Cursos, Idiomas.
  const sectionSteps = [
    ["formação acadêmica", "education", "educacao"],
    ["certificações", "certification", "certificacoes"],
    ["projetos", "project", "projetos"],
    ["competências", "skill", "habilidades"],
    ["cursos", "course", "cursos"],
    ["idiomas", "language", "idiomas"],
  ];
  for (const [titleKeyword, dataTestId, key] of sectionSteps) {
    // Aborta na fronteira do próximo passo de seção: a seção em curso
    // termina, mas as seções restantes são puladas quando Stop foi acionado.
    if (shouldStop) break;
    data[key] = await extractSectionWithExpand(titleKeyword, dataTestId);
  }

  return data;
}

/**
 * Encontra uma seção pelo título, clica "Exibir todos", scrolla e extrai
 */
async function extractSectionWithExpand(titleKeyword, dataTestId) {
  // 1. Encontra a seção — prioridade para o data-testid, fallback para texto do título
  let targetSection = $(
    `[data-testid*="${dataTestId}-section"], [data-section="${dataTestId}"]`,
  );
  if (!targetSection) {
    const sections = $$('section, [class*="section"]');
    targetSection = sections.find((sec) => {
      const text = getNodeText(sec).toLowerCase();
      return text.includes(titleKeyword.toLowerCase());
    }) || null;
  }

  if (!targetSection) return [];

  // 2. Clica em "Exibir todos" se existir
  const showAllPatterns = [
    /exibir todos os?\s*\d+/i,
    /exibir todos/i,
    /ver todos os?\s*\d+/i,
    /exibir tudo/i,
    /view all/i,
  ];
  const allBtns = $$("button, a", targetSection);
  for (const btn of allBtns) {
    const text = clean(
      btn.innerText || btn.getAttribute("aria-label") || "",
    ).toLowerCase();
    if (showAllPatterns.some((p) => p.test(text))) {
      // Não clica links que navigam para fora do perfil
      const href = (btn.getAttribute("href") || "").toLowerCase();
      if (
        href &&
        (href.includes("/recent-activity/") || href.includes("/edit/"))
      )
        continue;
      try {
        btn.click();
        await sleep(1000);
        break;
      } catch (err) {
        console.warn("[Trivor] Clique em 'Exibir todos' da seção falhou:", err);
      }
    }
  }

  // 3. Scroll para carregar conteúdo
  await scrollToLoad(10);
  await waitForSelector('[data-testid*="card"], [class*="card"]', 8000);
  await sleep(1000);

  // 4. Extrai os cards APENAS desta seção — escopar para o documento inteiro
  //    misturaria cards de todas as seções (experiência, cursos, idiomas...).
  //    Se "Exibir todos" abriu um diálogo com a lista completa, usa o diálogo como escopo.
  let scope = targetSection;
  const dialogCard = $('dialog[open] [data-testid*="card"], [role="dialog"] [data-testid*="card"]', document);
  if (dialogCard) {
    scope = dialogCard.closest('dialog[open], [role="dialog"]') || scope;
  }

  const cards = $$(
    `[data-testid*="${dataTestId}-card"], [data-testid*="card"], ` +
      `[class*="card"], [class*="artifact"]`,
    scope,
  );

  const items = [];
  for (const card of cards) {
    const text = getNodeText(card);
    if (
      text.length > 20 &&
      text.length < 2000 &&
      !/exibir|ver todos|ler mais|mostrar mais/i.test(text)
    ) {
      items.push(text);
    }
  }

  return items;
}

// =========================================================================
// 8. Handler principal
// =========================================================================
async function extractCurrentStep(step) {
  if (/\/edit\//i.test(location.href)) {
    return { success: false, error: "Página de edição detectada." };
  }

  try {
    if (step === "MAIN") {
      // Nova extração: descarta aborto de execução anterior
      shouldStop = false;
      const data = await extractMainPage();
      return { success: true, data };
    }

    // Etapas posteriores não são mais necessárias — tudo é extraído na MAIN
    return { success: true, data: {} };
  } catch (err) {
    return { success: false, error: err.message || String(err) };
  }
}

// O manifest já injeta este script em /in/* e /feed/*, e o popup pode
// re-injetá-lo via chrome.scripting — registra o listener uma vez só.
if (!window.__trivorContentInstalled__) {
  window.__trivorContentInstalled__ = true;

  chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
    if (request.action === "ABORT") {
      // Stop acionado no popup: as fronteiras de passo (expandAllTextButtons,
      // seções) verificam shouldStop e encerram a extração entre passos.
      shouldStop = true;
      sendResponse({ success: true });
      return;
    }
    if (request.action === "EXTRACT_STEP") {
      // Proteção: se a URL mudou para fora do perfil, aborta
      const currentUrl = location.href;
      if (
        /\/recent-activity\//i.test(currentUrl) ||
        /\/edit\//i.test(currentUrl)
      ) {
        sendResponse({
          success: false,
          error: "URL inesperada detectada: " + currentUrl,
        });
        return false;
      }
      extractCurrentStep(request.step)
        .then((result) => sendResponse(result))
        .catch((err) => sendResponse({ success: false, error: err.message }));
      return true;
    }
  });
}
