<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, ApiError } from '@/api/client'
import { formatBytes } from '@/api/documents'
import RichTextView from '@/components/RichTextView.vue'
import { formatDateTime } from '@/format'
import type { RichTextNode } from '@/richText'
import { useSessionStore } from '@/stores/session'

/**
 * One released revision, read-only: what the document said while it was in force. Reached
 * from the revision history and from the library's "In force on" view. Superseded revisions
 * are visible only to people with work-in-progress access (the server decides).
 */
interface RevisionDetail {
  id: string
  document: { id: string; documentNumber: string; retired: { at: string | null; reason: string | null } | null }
  label: string
  title: string
  description: string | null
  keywords: string[]
  changeSummary: string | null
  body: RichTextNode | null
  file: { filename: string; sizeBytes: number; available: boolean } | null
  releasedAt: string
  effectiveFrom: string
  effectiveTo: string | null
  isCurrent: boolean
  endedBy: 'superseded' | 'retired' | null
  manifestHash: string | null
}

const route = useRoute()
const session = useSessionStore()
const revision = ref<RevisionDetail | null>(null)
const notFound = ref(false)
const error = ref<string | null>(null)

async function load(): Promise<void> {
  revision.value = null
  notFound.value = false
  error.value = null
  try {
    revision.value = await api<RevisionDetail>(`/api/revisions/${encodeURIComponent(String(route.params.revisionId))}`)
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) notFound.value = true
    else error.value = e instanceof ApiError ? e.message : 'This revision could not be loaded.'
  }
}

watch(() => route.params.revisionId, () => void load(), { immediate: true })
</script>

<template>
  <div class="pal-page">
    <template v-if="notFound">
      <header class="pal-page-header">
        <h1>Revision not found</h1>
        <p>It does not exist, was never released, or you do not have access to earlier versions of this document.</p>
      </header>
      <div class="row q-gutter-sm">
        <q-btn
          outline
          no-caps
          icon="description"
          label="Open the document"
          :to="`/documents/${encodeURIComponent(String(route.params.id))}`"
        />
        <q-btn
          outline
          no-caps
          icon="arrow_back"
          label="Back to the library"
          to="/library"
        />
      </div>
    </template>
    <template v-else-if="error">
      <header class="pal-page-header">
        <h1>Revision</h1>
      </header>
      <q-banner
        class="bg-negative text-white"
        rounded
        role="alert"
      >
        {{ error }}
        <template #action>
          <q-btn
            flat
            no-caps
            color="white"
            label="Try again"
            @click="load"
          />
        </template>
      </q-banner>
    </template>
    <div
      v-else-if="revision === null"
      class="row justify-center q-pa-lg"
      role="status"
    >
      <q-spinner size="32px" /><span class="pal-visually-hidden">Loading revision…</span>
    </div>
    <template v-else>
      <header class="pal-page-header">
        <p class="pal-doc-number q-mb-xs">
          <router-link :to="`/documents/${revision.document.id}`">
            {{ revision.document.documentNumber }}
          </router-link> · Revision {{ revision.label }}
        </p>
        <h1>{{ revision.title }}</h1>
        <div>
          <q-chip
            dense
            :icon="revision.isCurrent ? 'check_circle' : revision.endedBy === 'retired' ? 'block' : 'history'"
          >
            {{ revision.isCurrent ? 'Current version' : revision.endedBy === 'retired' ? 'Retired' : 'Superseded' }}
          </q-chip>
          In force from {{ formatDateTime(revision.effectiveFrom, session.effectiveTimezone) }}
          {{ revision.effectiveTo ? `to ${formatDateTime(revision.effectiveTo, session.effectiveTimezone)}` : 'until now' }}.
        </div>
      </header>

      <q-banner
        v-if="!revision.isCurrent"
        class="pal-editing-banner q-mb-md"
        rounded
      >
        <template v-if="revision.document.retired">
          This document was retired{{ revision.document.retired.at ? ` on ${formatDateTime(revision.document.retired.at, session.effectiveTimezone)}` : '' }} and is no longer in force. This version is kept for the record.
          <span v-if="revision.document.retired.reason">Reason: {{ revision.document.retired.reason }}</span>
        </template>
        <template v-else>
          This is an earlier version kept for the record. It is not in force now.
        </template>
        <template #action>
          <q-btn
            flat
            no-caps
            :label="revision.document.retired ? 'Open the document record' : 'Open the current document'"
            :to="`/documents/${revision.document.id}`"
          />
        </template>
      </q-banner>

      <section
        class="pal-section pal-card"
        aria-labelledby="revision-details-heading"
      >
        <h2
          id="revision-details-heading"
          class="text-h6 q-mt-none"
        >
          About this revision
        </h2>
        <p v-if="revision.description">
          {{ revision.description }}
        </p>
        <p
          v-if="revision.changeSummary"
          class="pal-muted"
        >
          What changed: {{ revision.changeSummary }}
        </p>
        <p class="pal-muted q-mb-sm">
          Released {{ formatDateTime(revision.releasedAt, session.effectiveTimezone) }}<span v-if="revision.manifestHash"> · Content fingerprint <span class="pal-doc-number">{{ revision.manifestHash.slice(0, 16) }}…</span></span>
        </p>
        <div
          v-if="revision.keywords.length > 0"
          class="q-mb-sm"
        >
          <q-chip
            v-for="k in revision.keywords"
            :key="k"
            dense
          >
            {{ k }}
          </q-chip>
        </div>
        <p
          v-if="revision.file && !revision.file.available"
          class="pal-text-danger q-mb-none"
        >
          {{ revision.file.filename }} is no longer in storage.
        </p>
        <q-btn
          v-else-if="revision.file"
          color="primary"
          unelevated
          no-caps
          icon="download"
          :href="`/api/revisions/${revision.id}/file`"
          :label="`Download ${revision.file.filename} (${formatBytes(revision.file.sizeBytes)})`"
        />
        <div class="q-mt-sm">
          <q-btn
            flat
            no-caps
            icon="print"
            label="Print or save as PDF"
            :to="`/documents/${revision.document.id}/revisions/${revision.id}/print`"
          />
        </div>
      </section>

      <section
        v-if="revision.body"
        class="pal-section pal-card"
        aria-labelledby="revision-content-heading"
      >
        <h2
          id="revision-content-heading"
          class="text-h6 q-mt-none"
        >
          Content
        </h2>
        <RichTextView
          :doc="revision.body"
          :image-context="{ revision: revision.id }"
          :label="`Content of revision ${revision.label}`"
        />
      </section>
    </template>
  </div>
</template>
