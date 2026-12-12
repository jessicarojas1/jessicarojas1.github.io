<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import { useDialogPluginComponent } from 'quasar'
import type { PalDialogOptions } from '@/dialogs'

/**
 * Confirmation / prompt dialog opened through Quasar's dialog plugin (`palDialog`). Unlike the
 * plugin's built-in dialog it has an accessible name and description (aria-labelledby /
 * aria-describedby on role="dialog"), a real heading, and explains why OK is unavailable.
 * `persistent` keeps a stray click outside from dismissing it; Escape still cancels (Cancel is
 * always the safe choice). A field is validated when the user submits, not on leaving it.
 */
const props = defineProps<PalDialogOptions>()
defineEmits([...useDialogPluginComponent.emits])
const { dialogRef, onDialogHide, onDialogOK, onDialogCancel } = useDialogPluginComponent()

const titleId = `pal-dialog-title-${useId()}`
const messageId = `pal-dialog-message-${useId()}`
const value = ref(props.prompt?.model ?? '')
const touched = ref(false)
const valid = computed(() => props.prompt?.isValid === undefined || props.prompt.isValid(value.value))
const okColor = computed(() => props.ok?.color ?? 'primary')
// One answer per dialog: a held Enter key (auto-repeat) or a double click must not confirm twice.
let answered = false

function submit(): void {
  if (answered) return
  if (props.prompt !== undefined) {
    touched.value = true
    if (!valid.value) return
    answered = true
    onDialogOK(value.value)
    return
  }
  answered = true
  onDialogOK()
}
</script>

<template>
  <q-dialog
    ref="dialogRef"
    :no-backdrop-dismiss="persistent === true"
    :aria-labelledby="titleId"
    :aria-describedby="message ? messageId : undefined"
    @hide="onDialogHide"
  >
    <q-card class="pal-dialog-card">
      <form
        novalidate
        @submit.prevent="submit"
      >
        <q-card-section>
          <h2
            :id="titleId"
            class="text-h6 q-my-none"
          >
            {{ title }}
          </h2>
          <p
            v-if="message"
            :id="messageId"
            class="q-mt-sm q-mb-none"
          >
            {{ message }}
          </p>
        </q-card-section>
        <q-card-section
          v-if="prompt"
          class="q-pt-none"
        >
          <q-input
            v-model="value"
            outlined
            autofocus
            :type="prompt.type ?? 'text'"
            :label="prompt.label"
            :counter="prompt.counter === true"
            :maxlength="prompt.maxlength"
            :autogrow="prompt.type === 'textarea'"
            :error="touched && !valid"
            :error-message="prompt.invalidMessage ?? 'Check this field.'"
          />
        </q-card-section>
        <q-card-actions align="right">
          <q-btn
            flat
            no-caps
            :label="cancel?.label ?? 'Cancel'"
            :autofocus="!prompt && focus === 'cancel'"
            @click="onDialogCancel"
          />
          <q-btn
            type="submit"
            unelevated
            no-caps
            :color="okColor"
            :label="ok?.label ?? 'OK'"
            :autofocus="!prompt && focus !== 'cancel'"
          />
        </q-card-actions>
      </form>
    </q-card>
  </q-dialog>
</template>
