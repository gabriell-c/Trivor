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
 * O QUE NÃO É ÚNICO (de propósito — variantes visuais documentadas):
 * Cada ferramenta tem um "dialeto" visual próprio que difere em pixels do
 * kit do currículo (cores, alturas, opacidades). Forçar um único kit
 * mudaria as telas, então as cópias locais permanecem:
 *   - `analise-linkedin/linkedin.tsx`: TONE/PrimaryBtn/Card/SectionHead/
 *     ScoreBadge/StatusPill/MiniStat/DiagnosticCard/TokenCard próprios
 *     (ex.: PrimaryBtn azul-600 vs indigo-600 do kit; Card com
 *     overflow-hidden). Só `Kbd` é idêntico ao do kit e deve vir daqui.
 *   - `config-ias/api-settings.tsx`: Input/Select/StatusPill/QuotaRing/
 *     StatCard/Kbd próprios (ex.: Kbd maior min-w-26/h-6; StatusPill de
 *     estado de conexão connected/slow/error, diferente do ok/atencao/critico).
 *
 * Se um dia decidirmos UNIFICAR os dialetos, o caminho é: alinhar as
 * variantes locais ao kit (com diff visual + test_accessibility), e NÃO o
 * contrário. Este arquivo existe para que a unificação seja um passo
 * consciente, não uma merge acidental.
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
