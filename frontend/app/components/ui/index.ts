/**
 * Kit de UI único do Trivor (F3 do roadmap de refatoração).
 *
 * Este barrel é a fonte canônica de import das primitivas de UI. Ele NÃO
 * re-implementa nada — apenas reexporta os componentes existentes, para que
 * qualquer tela faça `import { Card, Kbd, CustomButton } from '../components/ui'`
 * em vez de espalhar 10 caminhos diferentes.
 *
 * O QUE É ÚNICO (importa daqui):
 *   - `curriculo/ui.tsx`: Card, SectionHead, Input, PrimaryBtn, GhostBtn,
 *     ScoreBadge, StatusPill, Kbd, TONE, EASE, labels e helpers
 *   - `Custom*`: CustomButton, CustomCheckbox, CustomInput, CustomSelect
 *   - `Dropzone`, `TagInput`, `ConfirmDialog`
 *   - `lib/score`: scoreTone
 *
 * O QUE NÃO É ÚNICO (de propósito — variantes **estruturais**, não cor):
 * A cor (accent + TONE) é UNA em todo o app — accent **indigo** e `TONE`
 * importado daqui. O que varia de tela em tela é FORMA (altura, densidade,
 * variantes funcionais de componente), não cor:
 *   - `analise-linkedin/linkedin.tsx`: Card/SectionHead/ScoreBadge/
 *     StatusPill/MiniStat/DiagnosticCard/TokenCard próprios (ex.: Card com
 *     overflow-hidden; Kbd é idêntico ao do kit e já vem daqui).
 *     `TONE` e `PrimaryBtn` são importados daqui (unificação de cores).
 *   - `config-ias/api-settings.tsx`: Input/Select/StatusPill/QuotaRing/
 *     StatCard/Kbd próprios (ex.: Kbd maior min-w-26/h-6; StatusPill de
 *     estado de conexão connected/slow/error, variante funcional).
 * Cores de **marca** (OpenAI=emerald/Anthropic=orange/custom=purple) e de
 * **status** (emerald=ok, amber=atenção, rose=erro) são semânticas e ficam;
 * só o accent divergente (azul) foi unificado em indigo.
 */

// Primitivas do kit do currículo (fonte principal)
export {
  EASE,
  TONE,
  type Tone,
  Card,
  SectionHead,
  Input,
  PrimaryBtn,
  GhostBtn,
  ScoreBadge,
  StatusPill,
  Kbd,
  addLlmProvider,
  SECTION_LABELS,
  ERROR_TYPE_LABELS,
  formatTokens,
} from '../curriculo/ui'

// Primitivas "Custom*" (usadas por dashboard/logs/mercado/candidaturas)
export { CustomButton } from '../CustomButton'
export { CustomCheckbox } from '../CustomCheckbox'
export { CustomInput } from '../CustomInput'
export { CustomSelect } from '../CustomSelect'

// Formulário / upload / diálogo
export { Dropzone } from '../Dropzone'
export { TagInput } from '../TagInput'
export { ConfirmDialog } from '../ConfirmDialog'

// Tons de score (limiar 80/60)
export { scoreTone } from '../../lib/score'
