<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api, ApiError } from '@/api/client'
import BrandMark from '@/components/BrandMark.vue'
import RichTextView from '@/components/RichTextView.vue'
import { formatDateTime } from '@/format'
import type { RichTextNode } from '@/richText'
import { useSessionStore } from '@/stores/session'

/**
 * Print / save-as-PDF view of one released revision (repo branding standard: the
 * organisation's logo and name appear on printed output). Uses the browser's own print dialog,
 * so "Save as PDF" needs no server-side renderer. Opening this page is logged by the server
 * (`revision_print_opened`); opening the print dialog is logged too (`revision_printed`, advisory).
 */
interface PrintableRevision {
  id: string
  document: { id: string; documentNumber: string; type: string; department: string; owner: string }
  label: string
  title: string
  description: string | null
  changeSummary: string | null
  body: RichTextNode | null
  file: { filename: string } | null
  releasedAt: string
  effectiveFrom: string
  effectiveTo: string | null
  isCurrent: boolean
  manifestHash: string | null
  approval: { by: string; at: string | null } | null
}

const route = useRoute()
const session = useSessionStore()
const revision = ref<PrintableRevision | null>(null)
const error = ref<string | null>(null)
const printedAt = ref(new Date().toISOString())

const revisionId = computed(() => String(route.params.revisionId))
const tz = computed(() => session.effectiveTimezone)
const backTo = computed(() => `/documents/${encodeURIComponent(String(route.params.id))}/revisions/${encodeURIComponent(revisionId.value)}`)

async function load(): Promise<void> {
  error.value = null
  try {
    revision.value = await api<PrintableRevision>(`/api/revisions/${encodeURIComponent(revisionId.value)}?print=view`)
  } catch (e) {
    error.value = e instanceof ApiError && e.status === 404
      ? 'This revision does not exist, was never released, or you do not have access to it.'
      : e instanceof ApiError ? e.message : 'This revision could not be loaded.'
  }
}

// Also covers Ctrl/Cmd+P and the browser menu, not only the button.
function onBeforePrint(): void {
  printedAt.value = new Date().toISOString()
  // keepalive: the request survives the page being blocked by the print dialog or closed.
  void fetch(`/api/revisions/${encodeURIComponent(revisionId.value)}?print=1`, { credentials: 'same-origin', keepalive: true, headers: { Accept: 'application/json' } }).catch(() => undefined)
}

function print(): void {
  window.print()
}

onMounted(() => {
  void load()
  window.addEventListener('beforeprint', onBeforePrint)
})
onBeforeUnmount(() => window.removeEventListener('beforeprint', onBeforePrint))
</script>

<template>
  <main class="pal-print-page">
    <div class="pal-print-toolbar pal-no-print">
      <q-btn
        flat
        no-caps
        icon="arrow_back"
        label="Back"
        :to="backTo"
      />
      <q-btn
        v-if="revision"
        color="primary"
        unelevated
        no-caps
        icon="print"
        label="Print or save as PDF"
        @click="print"
      />
      <p
        v-if="revision"
        class="pal-muted text-body2 q-my-none"
      >
        To keep a PDF, choose "Save as PDF" as the printer.
      </p>
    </div>

    <q-banner
      v-if="error"
      class="bg-negative text-white pal-no-print"
      rounded
      role="alert"
    >
      {{ error }}
    </q-banner>
    <div
      v-else-if="revision === null"
      role="status"
      class="pal-no-print"
    >
      <q-spinner size="24px" /> Preparing the printable version…
    </div>

    <article
      v-else
      class="pal-print-sheet"
      aria-labelledby="print-title"
    >
      <header class="pal-print-header">
        <div class="pal-print-brand">
          <BrandMark />
        </div>
        <div class="pal-print-id">
          <span class="pal-doc-number">{{ revision.document.documentNumber }}</span>
          <span>Revision {{ revision.label }}</span>
        </div>
      </header>

      <p
        v-if="!revision.isCurrent"
        class="pal-print-superseded"
      >
        Superseded: not for use. This version was in force from {{ formatDateTime(revision.effectiveFrom, tz) }} to {{ revision.effectiveTo ? formatDateTime(revision.effectiveTo, tz) : 'its replacement' }}.
      </p>

      <h1 id="print-title">
        {{ revision.title }}
      </h1>

      <dl class="pal-print-meta">
        <div>
          <dt>Type</dt><dd>{{ revision.document.type }}</dd>
        </div>
        <div>
          <dt>Department</dt><dd>{{ revision.document.department }}</dd>
        </div>
        <div>
          <dt>Owner</dt><dd>{{ revision.document.owner }}</dd>
        </div>
        <div v-if="revision.approval">
          <dt>Approved</dt><dd>{{ revision.approval.by }}<span v-if="revision.approval.at">, {{ formatDateTime(revision.approval.at, tz) }}</span></dd>
        </div>
        <div>
          <dt>In force</dt><dd>From {{ formatDateTime(revision.effectiveFrom, tz) }}<span v-if="revision.effectiveTo"> to {{ formatDateTime(revision.effectiveTo, tz) }}</span><span v-else-if="revision.isCurrent"> (current version)</span></dd>
        </div>
        <div v-if="revision.manifestHash">
          <dt>Fingerprint</dt><dd class="pal-print-hash">
            {{ revision.manifestHash }}
          </dd>
        </div>
      </dl>

      <p v-if="revision.description">
        {{ revision.description }}
      </p>
      <p
        v-if="revision.changeSummary"
        class="pal-muted"
      >
        What changed: {{ revision.changeSummary }}
      </p>

      <RichTextView
        v-if="revision.body"
        :doc="revision.body"
        :image-context="{ revision: revision.id }"
        :label="`Content of ${revision.document.documentNumber} revision ${revision.label}`"
        :level-offset="1"
        eager
      />
      <p
        v-else-if="revision.file"
        class="pal-print-note"
      >
        The content of this revision is the attached file <strong>{{ revision.file.filename }}</strong>. Print that file separately.
      </p>

      <footer class="pal-print-footer">
        Uncontrolled when printed: check PAL for the current version. Printed {{ formatDateTime(printedAt, tz) }} by {{ session.displayName }}.
      </footer>
    </article>
  </main>
</template>
