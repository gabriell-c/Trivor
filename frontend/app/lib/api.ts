// Centraliza a URL do backend para evitar hardcoded URLs espalhadas pelo frontend.
// Em produção, configure NEXT_PUBLIC_API_URL via variável de ambiente; sem ela,
// o fallback silencioso 127.0.0.1:8000 vira um log em dev para não passar
// despercebido (backend errado em produção por .env esquecido).
export const API_BASE_URL =
  typeof process !== 'undefined' && process.env?.NEXT_PUBLIC_API_URL
    ? process.env.NEXT_PUBLIC_API_URL
    : 'http://127.0.0.1:8000'

if (process.env.NODE_ENV === 'development' && !(typeof process !== 'undefined' && process.env?.NEXT_PUBLIC_API_URL)) {
  console.info(`[Trivor] Backend em ${API_BASE_URL} — defina NEXT_PUBLIC_API_URL para apontar em outro endereço.`)
}

// ── Autenticação opcional por token (F6a) ─────────────────────────────────
// Quando o backend roda com TRIVOR_AUTH_TOKEN ativo, TODA chamada exige o
// header X-Trivor-Token (ou Bearer). O token do cliente vem da variável
// build-time NEXT_PUBLIC_TRIVOR_TOKEN: sem ele, o header não é enviado e
// o fluxo é 100% o de hoje (backend sem token = sem header necessário).
export const TRIVOR_TOKEN =
  typeof process !== 'undefined' && process.env?.NEXT_PUBLIC_TRIVOR_TOKEN
    ? process.env.NEXT_PUBLIC_TRIVOR_TOKEN
    : ''

/**
 * fetch central do backend: injeta o token de auth (quando configurado)
 * sem alterar o resto do init (body/headers/...). Use em vez de `fetch`
 * para qualquer rota do Trivor — a lógica de auth vive em UM lugar.
 */
export function apiFetch(url: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers)
  if (TRIVOR_TOKEN && !headers.has('X-Trivor-Token')) {
    headers.set('X-Trivor-Token', TRIVOR_TOKEN)
  }
  return fetch(url, { ...init, headers })
}
