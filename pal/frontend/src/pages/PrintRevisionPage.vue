<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, ApiError } from '@/api/client'
import BrandMark from '@/components/BrandMark.vue'
import RichTextView from '@/components/RichTextView.vue'
import { formatDateTime } from '@/format'
import { useBrandingStore } from '@/stores/branding'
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
  document: { id: string; documentNumber: string; type: string; department: string; owner: string; retired: { at: string | null; reason: string | null } | null }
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
  endedBy: 'superseded' | 'retired' | null
  manifestHash: string | null
  approval: { by: string; at: string | null } | null
}

const route = useRoute()
const session = useSessionStore()
const branding = useBrandingStore()
const sheet = ref<HTMLElement | null>(null)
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

/**
 * The button path: stamp the time and let Vue write it before the (blocking) print dialog
 * opens, and wait for content images so none prints blank.
 */
async function print(): Promise<void> {
  printedAt.value = new Date().toISOString()
  await nextTick()
  const images = [...(sheet.value?.querySelectorAll('img') ?? [])]
  await Promise.all(images.map((img) => img.decode().catch(() => undefined)))
  window.print()
}

// Tab title, which browsers also use as the default "Save as PDF" file name. Runs after
// App.vue's generic title (flush: 'post'), including when branding loads later.
watch(
  () => [revision.value, branding.branding.displayName] as const,
  ([r, org]) => {
    if (r !== null) document.title = `${r.document.documentNumber} rev ${r.label} – ${r.title} · ${org}`
  },
  { flush: 'post' },
)

// Document number and revision on every printed page (top-right page-margin box, where the
// browser supports it). A constructed stylesheet is CSSOM, not inline style, so the strict
// CSP (style-src 'self') allows it.
let running: CSSStyleSheet | null = null
watch(revision, (r) => {
  if (r === null || typeof CSSStyleSheet === 'undefined' || !('adoptedStyleSheets' in document)) return
  const text = `${r.document.documentNumber} · Revision ${r.label}`.replace(/[\\"]/g, '\\$&').replace(/[\r\n]/g, ' ')
  try {
    running ??= new CSSStyleSheet()
    running.replaceSync(`@page pal-sheet { @top-right { content: "${text}"; } }`)
    if (!document.adoptedStyleSheets.includes(running)) document.adoptedStyleSheets = [...document.adoptedStyleSheets, running]
  } catch {
    // Older browsers: the header on page 1 still identifies the document.
  }
})

onMounted(() => {
  void load()
  window.addEventListener('beforeprint', onBeforePrint)
})
onBeforeUnmount(() => {
  window.removeEventListener('beforeprint', onBeforePrint)
  if (running !== null) document.adoptedStyleSheets = document.adoptedStyleSheets.filter((s) => s !== running)
})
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
      role="status"
      class="pal-no-print"
    >
      <template v-if="!error && revision === null">
        <q-spinner
          size="24px"
          aria-hidden="true"
        /> Preparing the printable version…
      </template>
    </div>

    <article
      v-if="!error && revision !== null"
      ref="sheet"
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

      <h1 id="print-title">
        <span class="pal-visually-hidden">{{ revision.document.documentNumber }}, revision {{ revision.label }}: </span>{{ revision.title }}
      </h1>

      <!-- Right after the title: a screen reader starts at the h1 and must hear this first. -->
      <p
        v-if="!revision.isCurrent"
        class="pal-print-superseded"
      >
        {{ revision.endedBy === 'retired' ? 'Retired' : 'Superseded' }}: not for use. This version was in force from {{ formatDateTime(revision.effectiveFrom, tz) }} to {{ revision.effectiveTo ? formatDateTime(revision.effectiveTo, tz) : 'its replacement' }}<span v-if="revision.document.retired">; the document has been retired<span v-if="revision.document.retired.reason"> ({{ revision.document.retired.reason }})</span></span>.
      </p>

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
        <div>
          <dt>Approved</dt><dd>
            <template v-if="revision.approval">
              {{ revision.approval.by }}<span v-if="revision.approval.at">, {{ formatDateTime(revision.approval.at, tz) }}</span>
            </template>
            <template v-else>
              Not recorded
            </template>
          </dd>
        </div>
        <div>
          <dt>Released</dt><dd>{{ formatDateTime(revision.releasedAt, tz) }}</dd>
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
        v-if="revision.file"
        class="pal-print-note"
      >
        {{ revision.body ? 'This revision also has an attached file:' : 'The content of this revision is the attached file' }} <strong>{{ revision.file.filename }}</strong>. Print that file separately.
      </p>

      <footer class="pal-print-footer">
        Uncontrolled when printed: check PAL for the current version. Printed {{ formatDateTime(printedAt, tz) }} by {{ session.displayName }}.
      </footer>
    </article>
  </main>
</template>
