import type { DialogChainObject, QVueGlobals } from 'quasar'
import PalDialog from '@/components/PalDialog.vue'

/** Same option shape the pages used with `$q.dialog` (extra button props are ignored). */
export interface PalDialogOptions {
  title: string
  message?: string
  prompt?: {
    model: string
    type?: 'text' | 'textarea'
    label: string
    isValid?: (value: string) => boolean
    /** Shown under the field when OK is pressed with an invalid value. */
    invalidMessage?: string
    counter?: boolean
    maxlength?: number
  }
  cancel?: { label?: string } & Record<string, unknown>
  ok?: { label?: string; color?: string } & Record<string, unknown>
  focus?: 'ok' | 'cancel'
  persistent?: boolean
}

/**
 * An accessible confirmation or prompt (decision: replaces Quasar's plugin dialog, which has no
 * accessible name). Chain `.onOk()` / `.onCancel()` exactly as with `$q.dialog`; a prompt's
 * value is passed to `onOk`.
 */
export function palDialog(q: QVueGlobals, options: PalDialogOptions): DialogChainObject {
  return q.dialog({ component: PalDialog, componentProps: options })
}
