'use client'
import { useState, useMemo, useRef, useEffect } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import {
  BarChart3,
  Search,
  Briefcase,
  Clock,
  TrendingUp,
  Info,
  Filter,
  Download,
  CheckCircle2,
  XCircle,
  AlertCircle,
  RefreshCw,
  Zap,
  Activity,
  ArrowUpRight,
  ArrowDownRight,
  ChevronDown,
  ChevronUp,
  MapPin as MapPinIcon,
  ExternalLink,
  Globe,
  UserCheck,
  Upload,
} from 'lucide-react'
// Primitivas de UI pelo barrel canônico (F3): 1 import em vez de 5 caminhos
// diferentes. As variantes locais (Kbd/StatusPill do api-settings, etc.)
// permanecem fora — ver docs em ../components/ui.
import { CustomInput, CustomSelect, CustomButton, TagInput, scoreTone } from '../components/ui'
import { getBestProvider } from '../hooks/useIaProviders'
import { API_BASE_URL, apiFetch } from '../lib/api'
import { friendlyError, isAbortError } from '../lib/errors'
import type { MarketAnalysisResult, MarketJob, MarketCvFitResult, MarketPipelineProgress } from '../types/analysis'

// Moeda → símbolo exibido. Moedas fora do mapeamento mostram o próprio
// código (evita "R$" para EUR/GBP/etc.); vazia → padrão real (Brasil).
function currencySymbol(code?: string): string {
  if (code === 'USD') return 'US$'
  if (code === 'EUR') return '€'
  if (code === 'GBP') return '£'
  if (code === 'BRL' || !code) return 'R$'
  return code
}

export default function MarketIntelligencePage() {
  const [jobTitle, setJobTitle] = useState('')
  const [targetStack, setTargetStack] = useState<string[]>([])
  const [negativeKeywords, setNegativeKeywords] = useState<string[]>([])
  const [seniority, setSeniority] = useState('Nenhum')
  const [timeWindow, setTimeWindow] = useState('30 dias')
  const [activeTab, setActiveTab] = useState<'config' | 'results' | 'jobs' | 'fit'>('config')
  const [loading, setLoading] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [exportFormat, setExportFormat] = useState<'pdf' | 'docx' | 'md'>('pdf')
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<MarketAnalysisResult | null>(null)
  /* Expansão de vaga-chave por ID estável da vaga (URL, ou composição
   * source+título+empresa quando não há URL) — não por índice posicional.
   * Assim trocar os filtros não faz a vaga expandida "pular" para outro
   * item nem reabrir de surpresa: o estado acompanha a identidade da vaga. */
  const [expandedJob, setExpandedJob] = useState<string | null>(null)
  const [jobFilter, setJobFilter] = useState<'all' | 'relevant' | 'discarded'>('all')
  const [jobSourceFilter, setJobSourceFilter] = useState('all')
  const [jobSearchText, setJobSearchText] = useState('')
  const [jobPage, setJobPage] = useState(0)
  const [reqTechPage, setReqTechPage] = useState(0)
  const [niceTechPage, setNiceTechPage] = useState(0)
  const [softSkillPage, setSoftSkillPage] = useState(0)
  const [certPage, setCertPage] = useState(0)
  const [langPage, setLangPage] = useState(0)
  const STAT_PAGE_SIZE = 10
  const JOB_PAGE_SIZE = 15

  // Fit do CV contra a base de mercado (determinístico, sem LLM)
  const [fitFile, setFitFile] = useState<File | null>(null)
  const [fitLoading, setFitLoading] = useState(false)
  const [fitError, setFitError] = useState<string | null>(null)
  const [fitResult, setFitResult] = useState<MarketCvFitResult | null>(null)

  // AbortController da análise: unmount/saída da página corta a chamada longa
  // (LLM + busca JSearch) para não vazar fetches órfãos.
  const analysisAbortRef = useRef<AbortController | null>(null)
  useEffect(() => () => { analysisAbortRef.current?.abort() }, [])

  // Progresso ao vivo do pipeline (F4): a análise dura minutos; a UI faz
  // poll em /api/market/progress enquanto `loading` mostra estágio +
  // contadores em vez de um "analisando…" cego. O card é gateado em
  // `loading`, então o progresso de um run anterior nunca aparece — o
  // reset acontece no início de runAnalysis (evento, contexto legítimo),
  // nunca no corpo do effect (regra do Next 16: sem setState síncrono).
  const [progress, setProgress] = useState<MarketPipelineProgress | null>(null)
  useEffect(() => {
    if (!loading) return
    let ativo = true
    const tick = async () => {
      try {
        const r = await apiFetch(`${API_BASE_URL}/api/market/progress`)
        const data = await r.json().catch(() => null)
        if (ativo) setProgress((data?.progress as MarketPipelineProgress | null) ?? null)
      } catch {
        /* progresso é conveniência — falha de rede não bloqueia a análise */
      }
    }
    tick()
    const id = window.setInterval(tick, 4000)
    return () => { ativo = false; window.clearInterval(id) }
  }, [loading])

  const runCvFit = async () => {
    if (!fitFile) { setFitError('Selecione o arquivo do seu CV (.pdf, .docx ou .txt).')
      return
    }
    setFitLoading(true)
    setFitError(null)
    try {
      const formData = new FormData()
      formData.append('cv_file', fitFile)
      formData.append('limit', '15')
      const res = await apiFetch(`${API_BASE_URL}/api/market/cv-fit`, { method: 'POST', body: formData })
      const data = (await res.json().catch(() => null)) as (MarketCvFitResult & { detail?: string }) | null
      if (!res.ok) {
        const detail = data?.detail
        throw new Error(typeof detail === 'string' ? detail : `Falha ao calcular fit (HTTP ${res.status})`)
      }
      setFitResult(data as MarketCvFitResult)
    } catch (err) {
      setFitError(friendlyError(err, 'Falha ao calcular o fit do CV com o mercado.'))
    } finally {
      setFitLoading(false)
    }
  }

  // Location: simples Nacional/Internacional
  const [isInternational, setIsInternational] = useState(false)

  const runAnalysis = async () => {
    if (!jobTitle.trim()) { setError('Preencha o título da vaga.')
      return
    }
    /* Escopo sempre tem valor (Nacional/Internacional) — não há guard
     * "selecione o escopo": o valor vem do par de botões, nunca fica vazio. */
    const loc = isInternational ? 'Remoto Internacional' : 'Remoto Nacional'

    setLoading(true)
    setError(null)
    setResult(null)
    setProgress(null) // zera o progresso do run anterior (evento, não effect)

    // Aborte a corrida anterior (se o usuário re-rodou rápido) para a
    // resposta atrasada não sobrescrever a nova.
    analysisAbortRef.current?.abort()
    const controller = new AbortController()
    analysisAbortRef.current = controller

    const formData = new FormData()
    formData.set('job_title', jobTitle.trim())
    formData.set('target_stack', targetStack.join(', '))
    formData.set('negative_keywords', negativeKeywords.join(', '))
    formData.set('seniority', seniority)
    formData.set('location', loc)
    formData.set('time_window', timeWindow)

    // Envia credenciais do provider configurado para a IA
    const marketProvider = getBestProvider(['market'])
    if (marketProvider) {
      formData.set('api_key', marketProvider.apiKey)
      formData.set('api_url', marketProvider.apiUrl)
      formData.set('model_name', marketProvider.modelName)
    }

    // O pool de chaves JSearch fica no backend: variável JSEARCH_API_KEY do
    // .env + registros (prefixo/hash) na aba Configurações → Busca de Vagas.
    // O texto puro não é mais persistido, então o frontend não envia chaves.

    try {
      const res = await apiFetch(`${API_BASE_URL}/api/market/analyze`, { method: 'POST', body: formData, signal: controller.signal })
      const data = await res.json().catch(() => null)
      if (!res.ok) {
        const detail = data?.detail
        throw new Error(typeof detail === 'string' ? detail : `Erro HTTP ${res.status}: falha na análise de mercado.`)
      }
      if (!data) throw new Error('Resposta inválida na análise de mercado.')
      setResult(data)
      setActiveTab('results')
    } catch (err) {
      // Abort intencional (novo unmount/re-execução) não é falha: silencioso.
      if (isAbortError(err)) return
      // Só pinta erro se esta corrida ainda é a ativa (não uma corrida antiga).
      if (analysisAbortRef.current === controller) {
        setError(friendlyError(err, 'Erro desconhecido na análise de mercado.'))
      }
    } finally {
      if (analysisAbortRef.current === controller) setLoading(false)
    }
  }

  const handleExport = async () => {
    if (!result) return
    setExporting(true)
    try {
      const formData = new FormData()
      formData.set('format', exportFormat)
      formData.set('job_title', result.report.summary.job_title)
      formData.set('seniority', result.report.summary.seniority)
      formData.set('location', result.report.summary.location)
      formData.set('model_name', result.model)
      formData.set('report_json', JSON.stringify(result.report))
      const res = await apiFetch(`${API_BASE_URL}/api/export/market`, { method: 'POST', body: formData })
      if (!res.ok) throw new Error('Falha ao exportar')
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `analise_mercado_${result.report.summary.job_title.toLowerCase().replace(/\s+/g, '_')}.${exportFormat === 'pdf' ? 'pdf' : exportFormat === 'docx' ? 'docx' : 'md'}`
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      URL.revokeObjectURL(url)
    } catch (err) {
      setError(friendlyError(err, 'Erro ao exportar o relatório de mercado.'))
    } finally {
      setExporting(false)
    }
  }

  const R = result?.report

  // Performance: lista filtrada calculada 1× por mudança de estado (não a cada
  // render, como no IIFE antigo), guardando o índice original (idx) nas
  // allJobs para manter chaves/expansão estáveis sem indexOf O(n²).
  const jobList = useMemo(() => {
    const allJobs = R?.sample_jobs ?? R?.vagas ?? []
    const q = jobSearchText.trim().toLowerCase()
    return allJobs
      .map((job, idx) => ({ job, idx }))
      .filter(({ job }) => {
        if (jobFilter === 'relevant' && !job.is_relevant) return false
        if (jobFilter === 'discarded' && job.is_relevant) return false
        if (jobSourceFilter !== 'all' && job.source !== jobSourceFilter) return false
        if (q && !job.title.toLowerCase().includes(q) && !job.company.toLowerCase().includes(q)) return false
        return true
      })
  }, [R, jobFilter, jobSourceFilter, jobSearchText])
  /* ID estável da vaga p/ o estado de expansão: URL quando existe (mesma
   * vaga nas várias análises = mesma expansão), senão composição
   * source+título+empresa+índice (o índice só entra quando não há URL, o
   * que limita a instabilidade ao cenário em que não há identidade forte).
   * O DOM continua usando o idx (único por render). */
  const keyJob = (job: MarketJob, idx: number) =>
    job.source_url || `job:${job.source}::${job.title}::${job.company}::${idx}`
  const jobTotalPages = Math.max(1, Math.ceil(jobList.length / JOB_PAGE_SIZE))
  const jobPaginated = jobList.slice(jobPage * JOB_PAGE_SIZE, (jobPage + 1) * JOB_PAGE_SIZE)

  return (
    <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 10 }} className="w-full max-w-4xl mx-auto z-10 space-y-6">
      {/* Header */}
      <div className="text-center space-y-2">
        <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-purple-500/10 border border-purple-500/20 text-purple-400 text-xs font-semibold tracking-wider">
          <BarChart3 className="w-3.5 h-3.5 text-purple-400" />
          Intelligence
        </div>
        <h1 className="text-3xl md:text-4xl font-extrabold tracking-tight text-white">Inteligência de Mercado</h1>
        <p className="text-slate-400 text-sm md:text-base max-w-lg mx-auto">Analise vagas reais do mercado, identifique tendências e gaps de skill para seu perfil.</p>
      </div>

      {/* Tabs */}
      <div className="flex items-center justify-center gap-2">
        {([
          { id: 'config' as const, label: 'Configurar', icon: <Filter className="w-3.5 h-3.5" /> },
          { id: 'results' as const, label: 'Resultados', icon: <TrendingUp className="w-3.5 h-3.5" /> },
          { id: 'jobs' as const, label: 'Vagas Analisadas', icon: <Briefcase className="w-3.5 h-3.5" /> },
          { id: 'fit' as const, label: 'Meu CV × Mercado', icon: <UserCheck className="w-3.5 h-3.5" /> },
        ].map(tab => (
          <button key={tab.id} onClick={() => setActiveTab(tab.id)}
            className={`flex items-center gap-2 px-4 py-2.5 rounded-2xl text-xs font-bold transition-all ${
              activeTab === tab.id ? 'bg-purple-600 text-white shadow-lg shadow-purple-600/30 border border-purple-500' : 'bg-slate-800/60 text-slate-400 hover:text-slate-200 border border-slate-700/60'
            }`}>
            {tab.icon} {tab.label}
            {tab.id === 'results' && R && <span className="ml-1 px-1.5 py-0.5 rounded-full bg-purple-500/30 text-[12px]">{R.summary.relevant_jobs_analyzed}</span>}
          </button>
        )))}
      </div>

      {/* Config Tab */}
      {activeTab === 'config' && (
        <div className="rounded-3xl bg-slate-900/60 backdrop-blur-xl border border-slate-800 p-6 md:p-8 space-y-6">
          <h2 className="text-sm font-bold text-slate-300 uppercase tracking-wider">Parâmetros da Análise</h2>

          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2">Área / Cargo-Alvo</label>
            <div className="relative">
              <Search className="absolute left-4 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-500" />
              <CustomInput type="text" placeholder="Ex: Desenvolvedor Backend Python" value={jobTitle} onChange={setJobTitle} className="w-full pl-11" />
            </div>
          </div>

          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2">Stack / Skills Principais</label>
            <TagInput value={targetStack} onChange={setTargetStack} placeholder="Ex: Python, FastAPI, PostgreSQL (Enter ou vírgula)" className="w-full" />
          </div>

          <div>
            <label className="block text-xs font-semibold text-slate-400 mb-2">Palavras-chave Negativas (excluir vagas)</label>
            <TagInput value={negativeKeywords} onChange={setNegativeKeywords} placeholder="Ex: java, intern, estágio (Enter ou vírgula)" className="w-full" />
            <p className="text-[12px] text-slate-500 mt-1">Vagas que contiverem essas palavras serão excluídas da análise.</p>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div>
              <label className="block text-xs font-semibold text-slate-400 mb-2">Senioridade</label>
              <CustomSelect value={seniority} onChange={setSeniority} options={['Nenhum', 'Estágio', 'Júnior', 'Pleno', 'Sênior', 'Especialista'].map(s => ({ value: s, label: s }))} placeholder="Nível..." />
            </div>
            <div>
              <label className="block text-xs font-semibold text-slate-400 mb-2">Janela Temporal</label>
              <CustomSelect value={timeWindow} onChange={setTimeWindow} options={['7 dias', '15 dias', '30 dias', '60 dias', '90 dias'].map(w => ({ value: w, label: w }))} placeholder="Período..." />
            </div>
            <div>
              <label className="block text-xs font-semibold text-slate-400 mb-2">Escopo Geográfico</label>
              <div className="flex gap-2">
                <button
                  onClick={() => setIsInternational(false)}
                  className={`flex-1 px-3 py-2 rounded-xl text-xs font-medium transition-all ${
                    !isInternational
                      ? 'bg-purple-600 text-white'
                      : 'bg-slate-800/60 text-slate-400 hover:text-white border border-slate-700/60'
                  }`}>
                  🇧🇷 Nacional
                </button>
                <button
                  onClick={() => setIsInternational(true)}
                  className={`flex-1 px-3 py-2 rounded-xl text-xs font-medium transition-all ${
                    isInternational
                      ? 'bg-purple-600 text-white'
                      : 'bg-slate-800/60 text-slate-400 hover:text-white border border-slate-700/60'
                  }`}>
                  🌍 Internacional
                </button>
              </div>
              <p className="text-[12px] text-slate-500 mt-1">
                {isInternational ? 'Vagas em inglês, dólar/euro, exterior.' : 'Vagas em português, real, Brasil.'}
              </p>
            </div>
          </div>

          <div className="flex items-start gap-3 p-4 rounded-2xl bg-purple-500/5 border border-purple-500/15">
            <Info className="w-5 h-5 text-purple-400 flex-shrink-0 mt-0.5" />
            <div className="text-xs text-purple-300/80">
              A análise utilizará IA para classificar relevância das vagas e extrair dados estruturados. O resultado incluirá ranking de habilidades, anos de experiência, modalidades e score de confiança.
            </div>
          </div>

          {error && (
            <div className="flex items-center gap-2 px-4 py-3 rounded-2xl bg-rose-500/10 border border-rose-500/20 text-rose-400 text-xs">
              <XCircle className="w-4 h-4 flex-shrink-0" />
              <span className="flex-1">{error}</span>
              <button
                onClick={runAnalysis}
                disabled={loading}
                className="flex items-center gap-1 px-2 py-1 rounded-lg bg-rose-500/20 hover:bg-rose-500/30 text-rose-300 text-xs transition-colors disabled:opacity-50"
              >
                <RefreshCw className="w-3 h-3" /> Tentar novamente
              </button>
            </div>
          )}

          <CustomButton onClick={runAnalysis} loading={loading} disabled={loading || !jobTitle.trim()} className="w-full">
            <TrendingUp className="w-4 h-4" />
            {loading ? 'Analisando Mercado...' : 'Analisar Mercado'}
          </CustomButton>
        </div>
      )}

      {/* Progresso ao vivo do pipeline (F4): estágio + contadores enquanto
       * a análise de minutos roda; a UI faz poll em /api/market/progress. */}
      {loading && (
        <div className="rounded-3xl bg-indigo-500/5 backdrop-blur-xl border border-indigo-500/20 p-5 md:p-6 space-y-3" aria-live="polite">
          <div className="flex items-center gap-3">
            <Activity className="w-5 h-5 text-indigo-400 animate-pulse flex-shrink-0" />
            <div className="text-sm font-semibold text-indigo-200">
              {progress ? progress.stage_message : 'Preparando a análise…'}
            </div>
          </div>
          {progress && (progress.jobs_analyzed != null || progress.jobs_loaded != null) && (
            <div className="text-xs text-indigo-300/80">
              {progress.jobs_analyzed != null && progress.jobs_loaded != null
                ? `IA analisando ${progress.jobs_analyzed}/${progress.jobs_loaded} vagas`
                : progress.jobs_loaded != null
                  ? `${progress.jobs_loaded} vagas coletadas`
                  : 'Coletando vagas…'}
            </div>
          )}
        </div>
      )}

      {/* Skeleton loading while analysis runs */}
      {loading && (
        <div className="rounded-3xl bg-slate-900/60 backdrop-blur-xl border border-slate-800 p-6 md:p-8 space-y-4">
          <div className="h-4 bg-slate-700/50 rounded-full w-1/3 animate-pulse" />
          <div className="space-y-3">
            {[1, 2, 3, 4].map(i => (
              <div key={i} className="flex gap-4 items-center">
                <div className="h-10 bg-slate-700/50 rounded-xl w-16 animate-pulse" />
                <div className="flex-1 space-y-2">
                  <div className="h-3 bg-slate-700/50 rounded-full w-3/4 animate-pulse" />
                  <div className="h-3 bg-slate-700/50 rounded-full w-1/2 animate-pulse" />
                </div>
              </div>
            ))}
          </div>
          <div className="h-4 bg-slate-700/50 rounded-full w-1/4 animate-pulse mt-6" />
          <div className="grid grid-cols-2 gap-3">
            {[1, 2, 3, 4].map(i => (
              <div key={i} className="h-16 bg-slate-700/50 rounded-xl animate-pulse" />
            ))}
          </div>
        </div>
      )}

      {/* Results Tab */}
      {activeTab === 'results' && R && R.statistics && (
        <div className="space-y-6">
          {/* Diagnóstico: se 0 vagas coletadas */}
          {(R.summary.jsearch_status === 'no_jobs_found' || R.summary.jsearch_message) && (
            <div className="flex items-start gap-3 px-4 py-4 rounded-2xl bg-amber-500/10 border border-amber-500/20 text-amber-300 text-xs">
              <AlertCircle className="w-5 h-5 flex-shrink-0 mt-0.5" />
              <div className="flex-1 space-y-1">
                <p className="font-semibold text-amber-200">Nenhuma vaga encontrada na busca</p>
                <p className="text-amber-300/80">{R.summary.jsearch_message}</p>
                <p className="text-amber-400/70 mt-1">Dicas: verifique se as chaves da JSearch estão válidas e com créditos, amplie a janela temporal (ex: 90 dias) ou remova filtros de stack/senioridade.</p>
              </div>
            </div>
          )}

          {/* Download bar */}
          <div className="flex items-center justify-between rounded-2xl bg-slate-900/60 border border-slate-800 p-3">
            <div className="flex items-center gap-2">
              <Download className="w-4 h-4 text-purple-400" />
              <span className="text-xs text-slate-400">Exportar análise</span>
            </div>
            <div className="flex items-center gap-2">
              <CustomSelect
                value={exportFormat}
                onChange={v => setExportFormat(v as 'pdf' | 'docx' | 'md')}
                options={[
                  { value: 'pdf', label: 'PDF' },
                  { value: 'docx', label: 'DOCX' },
                  { value: 'md', label: 'Markdown' },
                ]}
                className="w-28"
              />
              <button
                onClick={handleExport}
                disabled={exporting}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-purple-600 hover:bg-purple-500 disabled:bg-slate-700 disabled:cursor-not-allowed text-white text-xs font-medium transition-colors"
              >
                {exporting ? (
                  <>
                    <RefreshCw className="w-3 h-3 animate-spin" />
                    Exportando...
                  </>
                ) : (
                  <>
                    <Download className="w-3 h-3" />
                    Baixar
                  </>
                )}
              </button>
            </div>
          </div>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            <div className="rounded-2xl bg-slate-900/60 border border-slate-800 p-4">
              <p className="text-[12px] text-slate-500 uppercase font-bold tracking-wider">Vagas Analisadas</p>
              <p className="text-2xl font-black text-white mt-1">{R.summary.relevant_jobs_analyzed}</p>
              <p className="text-[12px] text-slate-500 mt-0.5">{R.summary.pre_filtered_count} passaram filtro → {R.summary.total_jobs_scanned} coletadas</p>
            </div>
            <div className="rounded-2xl bg-slate-900/60 border border-slate-800 p-4">
              <p className="text-[12px] text-slate-500 uppercase font-bold tracking-wider">Confiança</p>
              <p className={`text-2xl font-black mt-1 ${R.summary.confidence_score === 'Alta' ? 'text-emerald-400' : R.summary.confidence_score === 'Média' ? 'text-amber-400' : 'text-rose-400'}`}>{R.summary.confidence_score}</p>
            </div>
            <div className="rounded-2xl bg-slate-900/60 border border-slate-800 p-4">
              <p className="text-[12px] text-slate-500 uppercase font-bold tracking-wider">Exp. Média (Anos)</p>
              <p className="text-2xl font-black text-purple-300 mt-1">{R.statistics.exp_years_median}</p>
              <p className="text-[12px] text-slate-500 mt-0.5">Mediana</p>
            </div>
            <div className="rounded-2xl bg-slate-900/60 border border-slate-800 p-4">
              <p className="text-[12px] text-slate-500 uppercase font-bold tracking-wider">Pré-filtradas</p>
              <p className="text-2xl font-black text-slate-500 mt-1">{R.summary.pre_filtered_count}</p>
              <p className="text-[12px] text-slate-500 mt-0.5">analisadas pela IA</p>
            </div>
            <div className="rounded-2xl bg-slate-900/60 border border-slate-800 p-4">
              <p className="text-[12px] text-slate-500 uppercase font-bold tracking-wider">Descartadas</p>
              <p className="text-2xl font-black text-slate-500 mt-1">{R.summary.discarded_jobs}</p>
              <p className="text-[12px] text-slate-500 mt-0.5">pela IA</p>
            </div>

            {/* Rejection reasons removed from summary tab */}
          </div>

          {/* Required Technologies */}
          <div className="rounded-3xl bg-slate-900/60 backdrop-blur-xl border border-slate-800 p-6 space-y-4">
            <h3 className="text-sm font-bold text-slate-200 flex items-center gap-2"><ArrowUpRight className="w-4 h-4 text-emerald-400" />Habilidades Mais Exigidas (Obrigatórias)</h3>
            <div className="space-y-2">
              {R.statistics.required_technologies.slice(reqTechPage * STAT_PAGE_SIZE, (reqTechPage + 1) * STAT_PAGE_SIZE).map((tech, i) => (
                <div key={tech.name} className="flex items-center gap-3">
                  <span className="text-xs text-slate-500 w-5 text-center">{reqTechPage * STAT_PAGE_SIZE + i + 1}</span>
                  <span className="text-xs font-semibold text-slate-200 w-32 truncate" title={tech.name}>{tech.name}</span>
                  <div className="flex-1 h-2 bg-slate-800 rounded-full overflow-hidden">
                    <div className="h-full bg-gradient-to-r from-emerald-500 to-emerald-400 rounded-full transition-all duration-500" style={{ width: `${Math.min(tech.percentage, 100)}%` }} />
                  </div>
                  <span className="text-xs text-slate-400 w-16 text-right">{tech.percentage}%</span>
                  <span className="text-xs text-slate-500 w-12 text-right">{tech.count}</span>
                </div>
              ))}
              {R.statistics.required_technologies.length === 0 && <p className="text-xs text-slate-500">Nenhuma habilidade obrigatória extraída.</p>}
            </div>
            {R.statistics.required_technologies.length > STAT_PAGE_SIZE && (
              <div className="flex items-center justify-center gap-2 pt-2 border-t border-slate-800">
                <button onClick={() => setReqTechPage(p => Math.max(0, p - 1))} disabled={reqTechPage === 0}
                  className="px-3 py-1.5 rounded-xl text-xs font-medium bg-slate-800 text-slate-400 hover:bg-slate-700 disabled:opacity-30 disabled:cursor-not-allowed transition-all">
                  Anterior
                </button>
                <span className="text-xs text-slate-500">{reqTechPage + 1} / {Math.ceil(R.statistics.required_technologies.length / STAT_PAGE_SIZE)}</span>
                <button onClick={() => setReqTechPage(p => p + 1)} disabled={(reqTechPage + 1) * STAT_PAGE_SIZE >= R.statistics.required_technologies.length}
                  className="px-3 py-1.5 rounded-xl text-xs font-medium bg-slate-800 text-slate-400 hover:bg-slate-700 disabled:opacity-30 disabled:cursor-not-allowed transition-all">
                  Próximo
                </button>
              </div>
            )}
          </div>

          {/* Desirable Technologies */}
          <div className="rounded-3xl bg-slate-900/60 backdrop-blur-xl border border-slate-800 p-6 space-y-4">
            <h3 className="text-sm font-bold text-slate-200 flex items-center gap-2"><ArrowDownRight className="w-4 h-4 text-amber-400" />Habilidades Diferenciais (Desejáveis)</h3>
            <div className="space-y-2">
              {R.statistics.desirable_technologies.slice(niceTechPage * STAT_PAGE_SIZE, (niceTechPage + 1) * STAT_PAGE_SIZE).map((tech, i) => (
                <div key={tech.name} className="flex items-center gap-3">
                  <span className="text-xs text-slate-500 w-5 text-center">{niceTechPage * STAT_PAGE_SIZE + i + 1}</span>
                  <span className="text-xs font-semibold text-slate-200 w-32 truncate" title={tech.name}>{tech.name}</span>
                  <div className="flex-1 h-2 bg-slate-800 rounded-full overflow-hidden">
                    <div className="h-full bg-gradient-to-r from-amber-500 to-amber-400 rounded-full transition-all duration-500" style={{ width: `${Math.min(tech.percentage, 100)}%` }} />
                  </div>
                  <span className="text-xs text-slate-400 w-16 text-right">{tech.percentage}%</span>
                  <span className="text-xs text-slate-500 w-12 text-right">{tech.count}</span>
                </div>
              ))}
              {R.statistics.desirable_technologies.length === 0 && <p className="text-xs text-slate-500">Nenhuma habilidade diferenciada extraída.</p>}
            </div>
            {R.statistics.desirable_technologies.length > STAT_PAGE_SIZE && (
              <div className="flex items-center justify-center gap-2 pt-2 border-t border-slate-800">
                <button onClick={() => setNiceTechPage(p => Math.max(0, p - 1))} disabled={niceTechPage === 0}
                  className="px-3 py-1.5 rounded-xl text-xs font-medium bg-slate-800 text-slate-400 hover:bg-slate-700 disabled:opacity-30 disabled:cursor-not-allowed transition-all">
                  Anterior
                </button>
                <span className="text-xs text-slate-500">{niceTechPage + 1} / {Math.ceil(R.statistics.desirable_technologies.length / STAT_PAGE_SIZE)}</span>
                <button onClick={() => setNiceTechPage(p => p + 1)} disabled={(niceTechPage + 1) * STAT_PAGE_SIZE >= R.statistics.desirable_technologies.length}
                  className="px-3 py-1.5 rounded-xl text-xs font-medium bg-slate-800 text-slate-400 hover:bg-slate-700 disabled:opacity-30 disabled:cursor-not-allowed transition-all">
                  Próximo
                </button>
              </div>
            )}
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
            <div className="rounded-3xl bg-slate-900/60 backdrop-blur-xl border border-slate-800 p-6">
              <h3 className="text-sm font-bold text-slate-200 mb-4 flex items-center gap-2"><Briefcase className="w-4 h-4 text-indigo-400" />Modalidades Mais Comuns</h3>
              <div className="space-y-2">
                {R.statistics.modalities.map(mod => (
                  <div key={mod.name} className="flex items-center gap-3">
                    <span className="text-xs font-semibold text-slate-300 w-28 truncate" title={mod.name}>{mod.name}</span>
                    <div className="flex-1 h-2 bg-slate-800 rounded-full overflow-hidden">
                      <div className="h-full bg-gradient-to-r from-indigo-500 to-indigo-400 rounded-full transition-all duration-500" style={{ width: `${mod.percentage}%` }} />
                    </div>
                    <span className="text-xs text-slate-500 w-12 text-right">{mod.percentage}%</span>
                  </div>
                ))}
                {R.statistics.modalities.length === 0 && <p className="text-xs text-slate-500">Nenhuma modalidade extraída.</p>}
              </div>
            </div>
            <div className="rounded-3xl bg-slate-900/60 backdrop-blur-xl border border-slate-800 p-6">
              <h3 className="text-sm font-bold text-slate-200 mb-4 flex items-center gap-2"><Clock className="w-4 h-4 text-orange-400" />Distribuição de Experiência</h3>
              <div className="grid grid-cols-2 gap-3">
                {Object.entries(R.statistics.exp_years_distribution).map(([label, count]) => (
                  <div key={label} className="p-3 rounded-2xl bg-slate-950/60 border border-slate-800 text-center">
                    <p className="text-lg font-black text-orange-300">{count}</p>
                    <p className="text-[12px] text-slate-500">{label}</p>
                  </div>
                ))}
              </div>
              <div className="mt-4 p-3 rounded-xl bg-purple-500/10 border border-purple-500/20 text-center">
                <p className="text-[12px] text-purple-400 uppercase font-semibold">Mediana</p>
                <p className="text-xl font-black text-white">{R.statistics.exp_years_median} anos</p>
              </div>
            </div>
          </div>

          {/* Soft Skills & Certifications */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
            <div className="rounded-3xl bg-slate-900/60 backdrop-blur-xl border border-slate-800 p-6">
              <h3 className="text-sm font-bold text-slate-200 mb-4">Soft Skills Mais Cobradas</h3>
              <div className="flex flex-wrap gap-2">
                {R.statistics.top_soft_skills.slice(softSkillPage * STAT_PAGE_SIZE, (softSkillPage + 1) * STAT_PAGE_SIZE).length > 0
                  ? R.statistics.top_soft_skills.slice(softSkillPage * STAT_PAGE_SIZE, (softSkillPage + 1) * STAT_PAGE_SIZE).map(s => (
                    <span key={s.name} className="px-3 py-1.5 rounded-xl text-xs font-medium bg-cyan-500/10 border border-cyan-500/20 text-cyan-300">{s.name} <span className="text-cyan-500 ml-1">{s.count}x</span></span>
                  ))
                  : <p className="text-xs text-slate-500">Nenhuma soft skill extraída.</p>
                }
              </div>
              {R.statistics.top_soft_skills.length > STAT_PAGE_SIZE && (
                <div className="flex items-center justify-center gap-2 mt-3 pt-3 border-t border-slate-800">
                  <button onClick={() => setSoftSkillPage(p => Math.max(0, p - 1))} disabled={softSkillPage === 0}
                    className="px-3 py-1.5 rounded-xl text-xs font-medium bg-slate-800 text-slate-400 hover:bg-slate-700 disabled:opacity-30 disabled:cursor-not-allowed transition-all">
                    Anterior
                  </button>
                  <span className="text-xs text-slate-500">{softSkillPage + 1} / {Math.ceil(R.statistics.top_soft_skills.length / STAT_PAGE_SIZE)}</span>
                  <button onClick={() => setSoftSkillPage(p => p + 1)} disabled={(softSkillPage + 1) * STAT_PAGE_SIZE >= R.statistics.top_soft_skills.length}
                    className="px-3 py-1.5 rounded-xl text-xs font-medium bg-slate-800 text-slate-400 hover:bg-slate-700 disabled:opacity-30 disabled:cursor-not-allowed transition-all">
                    Próximo
                  </button>
                </div>
              )}
            </div>
            <div className="rounded-3xl bg-slate-900/60 backdrop-blur-xl border border-slate-800 p-6">
              <h3 className="text-sm font-bold text-slate-200 mb-4">Certificações Mais Citadas</h3>
              <div className="space-y-2">
                {R.statistics.top_certifications.slice(certPage * STAT_PAGE_SIZE, (certPage + 1) * STAT_PAGE_SIZE).length > 0
                  ? R.statistics.top_certifications.slice(certPage * STAT_PAGE_SIZE, (certPage + 1) * STAT_PAGE_SIZE).map(c => (
                    <div key={c.name} className="flex items-center justify-between p-2 rounded-xl bg-slate-950/60">
                      <span className="text-xs text-slate-300">{c.name}</span>
                      <span className="text-[12px] text-slate-500">{c.count}x</span>
                    </div>
                  ))
                  : <p className="text-xs text-slate-500">Nenhuma certificação extraída.</p>
                }
              </div>
              {R.statistics.top_certifications.length > STAT_PAGE_SIZE && (
                <div className="flex items-center justify-center gap-2 mt-3 pt-3 border-t border-slate-800">
                  <button onClick={() => setCertPage(p => Math.max(0, p - 1))} disabled={certPage === 0}
                    className="px-3 py-1.5 rounded-xl text-xs font-medium bg-slate-800 text-slate-400 hover:bg-slate-700 disabled:opacity-30 disabled:cursor-not-allowed transition-all">
                    Anterior
                  </button>
                  <span className="text-xs text-slate-500">{certPage + 1} / {Math.ceil(R.statistics.top_certifications.length / STAT_PAGE_SIZE)}</span>
                  <button onClick={() => setCertPage(p => p + 1)} disabled={(certPage + 1) * STAT_PAGE_SIZE >= R.statistics.top_certifications.length}
                    className="px-3 py-1.5 rounded-xl text-xs font-medium bg-slate-800 text-slate-400 hover:bg-slate-700 disabled:opacity-30 disabled:cursor-not-allowed transition-all">
                    Próximo
                  </button>
                </div>
              )}
            </div>
          </div>

          {/* Idiomas */}
          <div className="rounded-3xl bg-slate-900/60 backdrop-blur-xl border border-slate-800 p-6">
            <h3 className="text-sm font-bold text-slate-200 mb-4 flex items-center gap-2"><Globe className="w-4 h-4 text-indigo-400" />Idiomas Mais Requisitados</h3>
            <div className="space-y-2">
              {R.statistics.top_languages.slice(langPage * STAT_PAGE_SIZE, (langPage + 1) * STAT_PAGE_SIZE).length > 0
                ? R.statistics.top_languages.slice(langPage * STAT_PAGE_SIZE, (langPage + 1) * STAT_PAGE_SIZE).map(l => (
                  <div key={l.name} className="flex items-center justify-between p-2 rounded-xl bg-slate-950/60">
                    <div className="flex items-center gap-2">
                      <span className="text-xs text-slate-300">{l.name}</span>
                      {l.top_level && l.top_level !== 'Não especificado' && (
                        <span className="text-[12px] px-1.5 py-0.5 rounded-md bg-indigo-500/15 text-indigo-300 border border-indigo-500/20">
                          {l.top_level}
                        </span>
                      )}
                    </div>
                    <span className="text-[12px] text-slate-500">{l.count}x</span>
                  </div>
                ))
                : <p className="text-xs text-slate-500">Nenhum idioma extraído.</p>
              }
            </div>
            {R.statistics.top_languages.length > STAT_PAGE_SIZE && (
              <div className="flex items-center justify-center gap-2 mt-3 pt-3 border-t border-slate-800">
                <button onClick={() => setLangPage(p => Math.max(0, p - 1))} disabled={langPage === 0}
                  className="px-3 py-1.5 rounded-xl text-xs font-medium bg-slate-800 text-slate-400 hover:bg-slate-700 disabled:opacity-30 disabled:cursor-not-allowed transition-all">
                  Anterior
                </button>
                <span className="text-xs text-slate-500">{langPage + 1} / {Math.ceil(R.statistics.top_languages.length / STAT_PAGE_SIZE)}</span>
                <button onClick={() => setLangPage(p => p + 1)} disabled={(langPage + 1) * STAT_PAGE_SIZE >= R.statistics.top_languages.length}
                  className="px-3 py-1.5 rounded-xl text-xs font-medium bg-slate-800 text-slate-400 hover:bg-slate-700 disabled:opacity-30 disabled:cursor-not-allowed transition-all">
                  Próximo
                </button>
              </div>
            )}
          </div>

          {/* Confidence */}
          <div className="flex items-start gap-3 p-4 rounded-2xl bg-slate-800/40 border border-slate-700/60">
            <Activity className="w-5 h-5 text-slate-400 flex-shrink-0 mt-0.5" />
            <div>
              <p className="text-xs font-semibold text-slate-300">Score de Confiança: {R.summary.confidence_score}</p>
              <p className="text-xs text-slate-500 mt-1">{R.summary.confidence_reason}</p>
            </div>
          </div>
        </div>
      )}

      {/* Jobs Tab */}
      {activeTab === 'jobs' && R && (
        <div className="rounded-3xl bg-slate-900/60 backdrop-blur-xl border border-slate-800 p-6 space-y-4">
          {/* Header with stats */}
          <div className="flex items-center justify-between flex-wrap gap-3">
            <h3 className="text-sm font-bold text-slate-200 flex items-center gap-2"><Briefcase className="w-4 h-4 text-purple-400" />Vagas Analisadas</h3>
            <div className="flex items-center gap-2 text-xs">
              <span className="px-2 py-1 rounded-lg bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">{R.summary.relevant_jobs_analyzed} relevantes</span>
              <span className="px-2 py-1 rounded-lg bg-rose-500/10 text-rose-400 border border-rose-500/20">{R.summary.discarded_jobs} descartadas</span>
              <span className="px-2 py-1 rounded-lg bg-purple-500/10 text-purple-400 border border-purple-500/20">{R.summary.pre_filtered_count} analisadas</span>
            </div>
          </div>

          {/* Filters */}
          <div className="flex items-center gap-3 flex-wrap">
            <div className="flex items-center gap-1 p-1 rounded-xl bg-slate-800/80 border border-slate-700/60">
              {(['all', 'relevant', 'discarded'] as const).map(f => (
                <button key={f} onClick={() => { setJobFilter(f); setJobPage(0); setExpandedJob(null); }}
                  className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-all ${
                    jobFilter === f ? 'bg-purple-600 text-white' : 'text-slate-400 hover:text-slate-200'
                  }`}>
                  {f === 'all' ? 'Todas' : f === 'relevant' ? 'Relevantes' : 'Descartadas'}
                </button>
              ))}
            </div>
            <CustomSelect
              value={jobSourceFilter}
              onChange={v => { setJobSourceFilter(v); setJobPage(0); setExpandedJob(null); }}
              options={[
                { value: 'all', label: 'Todas as fontes' },
                { value: 'LinkedIn', label: 'LinkedIn' },
                { value: 'Glassdoor', label: 'Glassdoor' },
                { value: 'Indeed', label: 'Indeed' },
                { value: 'Catho', label: 'Catho' },
                { value: 'Empregos.com', label: 'Empregos.com' },
              ]}
              className="w-44"
            />
            <div className="flex-1 relative">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-slate-500" />
              <input type="text" placeholder="Buscar por título ou empresa..."
                aria-label="Buscar por título ou empresa"
                className="w-full pl-9 pr-3 py-1.5 rounded-xl bg-slate-800/80 border border-slate-700/60 text-xs text-white placeholder-slate-500 focus:outline-none focus:ring-1 focus:ring-purple-500"
                value={jobSearchText}
                onChange={e => { setJobSearchText(e.target.value); setJobPage(0); }}
              />
            </div>
          </div>

          {/* Job list */}
          {jobList.length === 0 ? (
            <div className="text-center py-8 text-slate-500 text-sm">Nenhuma vaga corresponde aos filtros.</div>
          ) : (
            <div className="space-y-2">
              {jobPaginated.map(({ job, idx }) => {
                const jk = keyJob(job, idx)
                const isExpanded = expandedJob === jk
                return (
                <div key={idx} className="rounded-2xl bg-slate-950/60 border border-slate-800 overflow-hidden">
                  <div className="p-4">
                    <button
                      onClick={() => setExpandedJob(isExpanded ? null : jk)}
                      aria-expanded={isExpanded}
                      aria-controls={`job-details-${idx}`}
                      className="w-full flex items-start justify-between gap-3 text-left rounded-lg hover:bg-slate-800/30 transition focus:outline-none focus-visible:ring-2 focus-visible:ring-purple-500/50"
                    >
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-2 mb-1">
                          <p className="text-sm font-bold text-white truncate">{job.title}</p>
                          {job.is_relevant
                            ? <CheckCircle2 className="w-4 h-4 text-emerald-400 flex-shrink-0" />
                            : <XCircle className="w-4 h-4 text-rose-400 flex-shrink-0" />
                          }
                          {job.rejection_reason && (
                            <span className="px-2 py-0.5 rounded-md bg-rose-500/10 border border-rose-500/20 text-[12px] text-rose-400 flex-shrink-0" title={job.rejection_reason}>
                              {job.rejection_reason}
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-3 text-[13px] text-slate-500 flex-wrap">
                          <span className="flex items-center gap-1"><Briefcase className="w-3 h-3" />{job.company}</span>
                          <span className="flex items-center gap-1"><MapPinIcon className="w-3 h-3" />{job.location}</span>
                          <span className="flex items-center gap-1"><Clock className="w-3 h-3" />{job.modality}</span>
                          <span className="text-slate-500">· {job.source}</span>
                        </div>
                        <div className="flex flex-wrap gap-1.5 mt-2">
                          {job.requirements.slice(0, 4).map(t => (
                            <span key={t} className="px-1.5 py-0.5 rounded-md bg-emerald-500/10 border border-emerald-500/20 text-[12px] text-emerald-400">{t}</span>
                          ))}
                          {job.nice_to_have.slice(0, 2).map(t => (
                            <span key={t} className="px-1.5 py-0.5 rounded-md bg-amber-500/10 border border-amber-500/20 text-[12px] text-amber-400">{t}</span>
                          ))}
                        </div>
                      </div>
                      <div className="flex-shrink-0">
                        {isExpanded
                          ? <ChevronUp className="w-4 h-4 text-slate-400" />
                          : <ChevronDown className="w-4 h-4 text-slate-400" />
                        }
                      </div>
                    </button>
                    {job.source_url && (
                      <a href={job.source_url} target="_blank" rel="noopener noreferrer"
                        className="mt-2 inline-flex items-center gap-1 text-xs text-purple-400 hover:text-purple-300 transition-colors">
                        <ExternalLink className="w-3 h-3" />Ver vaga
                      </a>
                    )}
                  </div>

                  <AnimatePresence>
                    {isExpanded && (
                      <motion.div
                        id={`job-details-${idx}`}
                        initial={{ height: 0, opacity: 0 }}
                        animate={{ height: 'auto', opacity: 1 }}
                        exit={{ height: 0, opacity: 0 }}
                        transition={{ duration: 0.2 }}
                        className="border-t border-slate-800/60"
                      >
                              <div className="p-4 space-y-4">
                                {/* Description */}
                                <div>
                                  <p className="text-[12px] text-slate-500 uppercase font-bold tracking-wider mb-1">Descrição Completa</p>
                                  <p className="text-xs text-slate-400 leading-relaxed">{job.raw_description}</p>
                                </div>

                                {/* Techs */}
                                <div className="grid grid-cols-2 gap-4">
                                  <div>
                                    <p className="text-[12px] text-slate-500 uppercase font-bold tracking-wider mb-1">Habilidades Exigidas</p>
                                    <div className="flex flex-wrap gap-1.5">
                                      {job.requirements.length > 0 ? job.requirements.map(t => (
                                        <span key={t} className="px-2 py-0.5 rounded-md bg-emerald-500/10 border border-emerald-500/20 text-[12px] text-emerald-400">{t}</span>
                                      )) : <span className="text-[12px] text-slate-500">—</span>}
                                    </div>
                                  </div>
                                  <div>
                                    <p className="text-[12px] text-slate-500 uppercase font-bold tracking-wider mb-1">Diferenciais</p>
                                    <div className="flex flex-wrap gap-1.5">
                                      {job.nice_to_have.length > 0 ? job.nice_to_have.map(t => (
                                        <span key={t} className="px-2 py-0.5 rounded-md bg-amber-500/10 border border-amber-500/20 text-[12px] text-amber-400">{t}</span>
                                      )) : <span className="text-[12px] text-slate-500">—</span>}
                                    </div>
                                  </div>
                                </div>

                                {/* Details grid */}
                                <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                                  <div className="p-2 rounded-xl bg-slate-900/60">
                                    <p className="text-[12px] text-slate-500">Nível</p>
                                    <p className="text-xs text-white font-semibold">{job.role_level || '—'}</p>
                                  </div>
                                  <div className="p-2 rounded-xl bg-slate-900/60">
                                    <p className="text-[12px] text-slate-500">Experiência</p>
                                    <p className="text-xs text-white font-semibold">
                                      {job.exp_years_min ? `${job.exp_years_min}` : '—'}
                                      {job.exp_years_max ? ` - ${job.exp_years_max}` : ''}
                                      {job.exp_years_min || job.exp_years_max ? ' anos' : ''}
                                    </p>
                                  </div>
                                  <div className="p-2 rounded-xl bg-slate-900/60">
                                    <p className="text-[12px] text-slate-500">Salário</p>
                                    <p className="text-xs text-white font-semibold">
                                      {job.salary_min ? `${currencySymbol(job.currency)} ${job.salary_min}` : '—'}
                                      {job.salary_max ? ` - ${currencySymbol(job.currency)} ${job.salary_max}` : ''}
                                    </p>
                                  </div>
                                  <div className="p-2 rounded-xl bg-slate-900/60">
                                    <p className="text-[12px] text-slate-500">Modalidade</p>
                                    <p className="text-xs text-white font-semibold">{job.modality || '—'}</p>
                                  </div>
                                </div>

                                {/* Soft Skills */}
                                {job.soft_skills?.length && (
                                  <div>
                                    <p className="text-[12px] text-slate-500 uppercase font-bold tracking-wider mb-1">Soft Skills</p>
                                    <div className="flex flex-wrap gap-1.5">
                                      {job.soft_skills.map(s => (
                                        <span key={s} className="px-2 py-0.5 rounded-md bg-cyan-500/10 border border-cyan-500/20 text-[12px] text-cyan-300">{s}</span>
                                      ))}
                                    </div>
                                  </div>
                                )}

                                {job.certifications?.length && (
                                  <div>
                                    <p className="text-[12px] text-slate-500 uppercase font-bold tracking-wider mb-1">Certificações</p>
                                    <div className="flex flex-wrap gap-1.5">
                                      {job.certifications.map(c => (
                                        <span key={c} className="px-2 py-0.5 rounded-md bg-purple-500/10 border border-purple-500/20 text-[12px] text-purple-300">{c}</span>
                                      ))}
                                    </div>
                                  </div>
                                )}

                                {/* Go to job button */}
                                <div className="pt-2 border-t border-slate-800/60">
                                  {job.source_url ? (
                                    <a href={job.source_url} target="_blank" rel="noopener noreferrer"
                                      onClick={e => e.stopPropagation()}
                                      className="flex items-center justify-center gap-2 w-full px-4 py-2.5 rounded-xl bg-purple-600/20 border border-purple-500/40 text-sm font-semibold text-purple-300 hover:bg-purple-600/30 transition-colors">
                                      <ExternalLink className="w-4 h-4" />Abrir vaga no {job.source}
                                    </a>
                                  ) : (
                                    <div className="flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-slate-800/40 border border-slate-700/40 text-xs text-slate-500">
                                      <MapPinIcon className="w-3 h-3" />
                                      {job.location} · {job.modality}
                                    </div>
                                  )}
                                </div>
                              </div>
                            </motion.div>
                          )}
                        </AnimatePresence>
                      </div>
                    )
                  })}

                    {/* Pagination */}
                    {jobTotalPages > 1 && (
                      <div className="flex items-center justify-between pt-2">
                        <p className="text-xs text-slate-500">Mostrando {jobPage * JOB_PAGE_SIZE + 1}-{Math.min((jobPage + 1) * JOB_PAGE_SIZE, jobList.length)} de {jobList.length}</p>
                        <div className="flex items-center gap-2">
                          <button onClick={() => setJobPage(p => Math.max(0, p - 1))} disabled={jobPage === 0}
                            className="px-3 py-1.5 rounded-xl bg-slate-800/80 border border-slate-700/60 text-xs text-slate-400 hover:text-white disabled:opacity-40 transition-colors">
                            Anterior
                          </button>
                          <span className="text-xs text-slate-500">{jobPage + 1} / {jobTotalPages}</span>
                          <button onClick={() => setJobPage(p => Math.min(jobTotalPages - 1, p + 1))} disabled={jobPage >= jobTotalPages - 1}
                            className="px-3 py-1.5 rounded-xl bg-slate-800/80 border border-slate-700/60 text-xs text-slate-400 hover:text-white disabled:opacity-40 transition-colors">
                            Próxima
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                )}
        </div>
      )}

      {/* Empty state: relatório existe mas sem estatísticas (nenhuma vaga
          analisada pela IA) — antes a aba de resultados ficava em branco. */}
      {activeTab === 'results' && R && !R.statistics && (
        <div className="rounded-3xl bg-slate-900/60 backdrop-blur-xl border border-slate-800 p-10 text-center space-y-4">
          <div className="w-16 h-16 rounded-2xl bg-slate-800/80 border border-slate-700/60 flex items-center justify-center mx-auto">
            <AlertCircle className="w-8 h-8 text-slate-500" />
          </div>
          <div>
            <p className="text-slate-300 font-semibold text-sm">Análise concluída sem estatísticas</p>
            <p className="text-slate-500 text-xs mt-1">Nenhuma vaga foi analisada pela IA. Verifique as chaves da JSearch, amplie a janela temporal ou remova filtros e rode a análise de novo.</p>
          </div>
        </div>
      )}

      {/* Empty state */}
      {activeTab === 'results' && !result && (
        <div className="rounded-3xl bg-slate-900/60 backdrop-blur-xl border border-slate-800 p-10 text-center space-y-4">
          <div className="w-16 h-16 rounded-2xl bg-slate-800/80 border border-slate-700/60 flex items-center justify-center mx-auto">
            <BarChart3 className="w-8 h-8 text-slate-500" />
          </div>
          <div>
            <p className="text-slate-300 font-semibold text-sm">Nenhuma análise de mercado gerada ainda</p>
            <p className="text-slate-500 text-xs mt-1">Configure os parâmetros e clique em &ldquo;Analisar Mercado&rdquo;.</p>
          </div>
        </div>
      )}
      {activeTab === 'jobs' && !result && (
        <div className="rounded-3xl bg-slate-900/60 backdrop-blur-xl border border-slate-800 p-10 text-center space-y-4">
          <div className="w-16 h-16 rounded-2xl bg-slate-800/80 border border-slate-700/60 flex items-center justify-center mx-auto">
            <Briefcase className="w-8 h-8 text-slate-500" />
          </div>
          <div>
            <p className="text-slate-300 font-semibold text-sm">Nenhuma análise de mercado gerada ainda</p>
            <p className="text-slate-500 text-xs mt-1">Execute uma análise primeiro para ver as vagas.</p>
          </div>
        </div>
      )}

      {/* Fit do CV × Mercado */}
      {activeTab === 'fit' && (
        <div className="space-y-6">
          <div className="rounded-3xl bg-slate-900/60 backdrop-blur-xl border border-slate-800 p-6 md:p-8 space-y-4">
            <div className="flex items-center gap-3">
              <UserCheck className="w-5 h-5 text-purple-400" />
              <div>
                <h2 className="text-sm font-bold text-white">Fit do seu CV × Vagas do Mercado</h2>
                <p className="text-xs text-slate-500 mt-0.5">
                  Envie seu currículo e compare com os requisitos das vagas — busca nova de até 15 vagas
                  na base de mercado (salva pelas suas análises), independente da sua última análise.
                  Cálculo 100% determinístico — sem IA, instantâneo.
                </p>
              </div>
            </div>

            <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-3">
              <label className="flex-1 flex items-center gap-3 px-4 py-3 rounded-2xl bg-slate-950/60 border border-slate-800 cursor-pointer hover:border-purple-500/40 transition-colors">
                <Upload className="w-4 h-4 text-slate-500 shrink-0" />
                <span className="text-xs text-slate-400 truncate">
                  {fitFile ? fitFile.name : 'Escolher arquivo do CV (.pdf, .docx, .txt)'}
                </span>
                <input
                  type="file"
                  accept=".pdf,.docx,.doc,.txt"
                  className="hidden"
                  onChange={e => setFitFile(e.target.files?.[0] ?? null)}
                />
              </label>
              <CustomButton onClick={runCvFit} loading={fitLoading} disabled={fitLoading || !fitFile}
                className="px-5 py-3 rounded-2xl text-xs font-bold">
                <Zap className="w-4 h-4" />
                {fitLoading ? 'Comparando...' : 'Comparar'}
              </CustomButton>
            </div>

            {fitError && (
              <div className="flex items-center gap-2 px-4 py-3 rounded-2xl bg-rose-500/10 border border-rose-500/20 text-rose-400 text-xs">
                <XCircle className="w-4 h-4 flex-shrink-0" />
                {fitError}
              </div>
            )}
          </div>

          {/* Sem análise nesta sessão: a busca do fit usa a base de vagas
              salva pelas análises — se estiver vazia, o backend devolve
              "Base de mercado vazia. Rode uma análise de mercado primeiro". */}
          {!result && !fitResult && (
            <div className="rounded-3xl bg-slate-900/60 backdrop-blur-xl border border-slate-800 p-8 text-center space-y-3">
              <div className="w-14 h-14 rounded-2xl bg-slate-800/80 border border-slate-700/60 flex items-center justify-center mx-auto">
                <Briefcase className="w-7 h-7 text-slate-500" />
              </div>
              <div>
                <p className="text-slate-300 font-semibold text-sm">Nenhuma análise de mercado gerada ainda</p>
                <p className="text-slate-500 text-xs mt-1">
                  Faça uma análise de mercado primeiro — as vagas encontradas ficam salvas na base
                  e é contra elas que o fit compara o seu currículo.
                </p>
              </div>
            </div>
          )}

          {fitResult && (
            <>
              <div className="rounded-3xl bg-slate-900/60 backdrop-blur-xl border border-slate-800 p-6 md:p-8 space-y-4">
                <p className="text-xs text-slate-400 leading-relaxed">{fitResult.resumo}</p>
                {fitResult.faltantes_topicos.length > 0 && (
                  <div>
                    <p className="text-xs font-bold text-rose-400 uppercase tracking-wider mb-2">
                      Onde você perde pontos mais
                    </p>
                    <div className="flex flex-wrap gap-2">
                      {fitResult.faltantes_topicos.slice(0, 8).map((t, i) => (
                        <span key={i} className="px-2.5 py-1 rounded-full text-xs bg-rose-500/10 text-rose-300 border border-rose-500/20">
                          {t.termo} <span className="text-rose-400/72">({t.em_quantas_vagas})</span>
                        </span>
                      ))}
                    </div>
                    <p className="text-[12px] text-slate-500 mt-1.5">Número entre parênteses: quantas vagas do top exigem esse item.</p>
                  </div>
                )}
              </div>

              <div className="space-y-3">
                {fitResult.vagas.map((job, i) => (
                  <div key={job.id} className="rounded-2xl bg-slate-900/60 backdrop-blur-xl border border-slate-800 p-5 space-y-3">
                    <div className="flex items-start gap-4">
                      <div className="flex flex-col items-center justify-center w-14 h-14 rounded-2xl bg-slate-950/60 border border-slate-800/80 shrink-0">
                        <span className="text-lg font-black" style={{ color: scoreTone(job.score).stroke }}>
                          {Math.round(job.score)}
                        </span>
                        <span className="text-xs text-slate-500 uppercase">fit</span>
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className="text-xs font-bold text-slate-500">#{i + 1}</span>
                          <p className="text-sm font-bold text-white truncate">{job.titulo}</p>
                          {job.url && (
                            <a href={job.url} target="_blank" rel="noopener noreferrer" className="text-slate-500 hover:text-purple-400 transition-colors">
                              <ExternalLink className="w-3.5 h-3.5" />
                            </a>
                          )}
                        </div>
                        <div className="flex items-center gap-3 text-[13px] text-slate-500 mt-1 flex-wrap">
                          {job.empresa && <span className="flex items-center gap-1"><Briefcase className="w-3 h-3" />{job.empresa}</span>}
                          {job.localizacao && <span className="flex items-center gap-1"><MapPinIcon className="w-3 h-3" />{job.localizacao}</span>}
                          {job.modalidade && <span className="flex items-center gap-1"><Clock className="w-3 h-3" />{job.modalidade}</span>}
                        </div>
                      </div>
                    </div>

                    {job.faltantes.length > 0 && (
                      <div>
                        <p className="text-[12px] font-bold text-rose-400 uppercase tracking-wider mb-1.5">Faltando no seu CV</p>
                        <div className="flex flex-wrap gap-1.5">
                          {job.faltantes.slice(0, 10).map((term, ti) => (
                            <span key={ti} className="px-2 py-0.5 rounded-full text-[13px] bg-rose-500/10 text-rose-300 border border-rose-500/20">{term}</span>
                          ))}
                          {job.faltantes.length > 10 && (
                            <span className="px-2 py-0.5 rounded-full text-[13px] text-slate-500 border border-slate-700/60">
                              +{job.faltantes.length - 10}
                            </span>
                          )}
                        </div>
                      </div>
                    )}
                    {(job.desejaveis_faltantes?.length ?? 0) > 0 && (
                      <div>
                        <p className="text-[12px] font-bold text-amber-400 uppercase tracking-wider mb-1.5">Diferenciais que faltam</p>
                        <div className="flex flex-wrap gap-1.5">
                          {job.desejaveis_faltantes!.slice(0, 6).map((term, ti) => (
                            <span key={ti} className="px-2 py-0.5 rounded-full text-[13px] bg-amber-500/10 text-amber-300 border border-amber-500/20">{term}</span>
                          ))}
                        </div>
                      </div>
                    )}
                    {job.cobertos.length > 0 && (
                      <div>
                        <p className="text-[12px] font-bold text-emerald-400 uppercase tracking-wider mb-1.5">Você já tem</p>
                        <div className="flex flex-wrap gap-1.5">
                          {job.cobertos.slice(0, 8).map((term, ti) => (
                            <span key={ti} className="px-2 py-0.5 rounded-full text-[13px] bg-emerald-500/10 text-emerald-300 border border-emerald-500/20">{term}</span>
                          ))}
                          {job.cobertos.length > 8 && (
                            <span className="px-2 py-0.5 rounded-full text-[13px] text-slate-500 border border-slate-700/60">
                              +{job.cobertos.length - 8}
                            </span>
                          )}
                        </div>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      )}
    </motion.div>
  )
}
