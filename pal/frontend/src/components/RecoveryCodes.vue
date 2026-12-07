<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref } from 'vue'

/**
 * Shows new recovery codes once, with copy and download, and asks the user to confirm they
 * saved them before continuing. The codes exist only in memory here; PAL keeps only hashes.
 */
const props = defineProps<{ codes: string[]; account: string }>()
const emit = defineEmits<{ done: [] }>()

const saved = ref(false)
const copied = ref<string | null>(null)
const notSaved = ref(false)
const savedBox = ref<{ $el?: HTMLElement } | null>(null)
let downloadUrl: string | null = null

function text(): string {
  return `PAL recovery codes for ${props.account}\nEach code works once. Keep them somewhere safe, away from your phone.\n\n${props.codes.join('\n')}\n`
}

/** Clears the status first, so a repeated message is announced again. */
async function say(message: string): Promise<void> {
  copied.value = null
  await nextTick()
  copied.value = message
}

async function copy(): Promise<void> {
  try {
    await navigator.clipboard.writeText(text())
    await say('Codes copied to the clipboard.')
  } catch {
    await say('Copying is not available in this browser. Download the codes or write them down.')
  }
}

function download(): void {
  if (downloadUrl !== null) URL.revokeObjectURL(downloadUrl)
  downloadUrl = URL.createObjectURL(new Blob([text()], { type: 'text/plain' }))
  const link = document.createElement('a')
  link.href = downloadUrl
  link.download = 'pal-recovery-codes.txt'
  link.click()
  void say('Downloaded pal-recovery-codes.txt. Check your Downloads folder.')
}

async function proceed(): Promise<void> {
  if (!saved.value) {
    notSaved.value = true
    await nextTick()
    savedBox.value?.$el?.focus()
    return
  }
  emit('done')
}

onBeforeUnmount(() => {
  if (downloadUrl !== null) URL.revokeObjectURL(downloadUrl)
})
</script>

<template>
  <div>
    <p>
      If you lose your phone, sign in with one of these codes instead of an authenticator code. <strong>Each works once, and they are shown only now.</strong>
    </p>
    <ol
      class="pal-recovery-codes"
      aria-label="Recovery codes"
    >
      <li
        v-for="c in codes"
        :key="c"
      >
        <code>{{ c }}</code>
      </li>
    </ol>
    <div class="row q-gutter-sm q-mb-sm">
      <q-btn
        outline
        no-caps
        icon="content_copy"
        label="Copy codes"
        @click="copy"
      />
      <q-btn
        outline
        no-caps
        icon="download"
        label="Download as text"
        @click="download"
      />
    </div>
    <p
      class="pal-muted text-body2"
      role="status"
    >
      {{ copied ?? '' }}
    </p>
    <q-checkbox
      ref="savedBox"
      v-model="saved"
      label="I have saved these codes somewhere safe"
      @update:model-value="notSaved = false"
    />
    <p
      v-if="notSaved"
      class="pal-text-danger q-mt-sm q-mb-none"
      role="alert"
    >
      Save the codes, then tick the box to confirm. They are not shown again.
    </p>
    <div class="row justify-end q-mt-md">
      <q-btn
        color="primary"
        unelevated
        no-caps
        label="Continue"
        @click="proceed"
      />
    </div>
  </div>
</template>
