<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useSessionStore } from '@/stores/session'
import { formatDateTime, plural, roleLabel } from '@/format'
import { api, ApiError } from '@/api/client'
import type { ReviewDue } from '@/api/documents'

const session = useSessionStore()
const health = ref<'checking' | 'ready' | 'degraded'>('checking')
// Periodic review (decision #32): my documents (or all, with document.read_all) due soon or overdue.
const reviews = ref<ReviewDue[] | null>(null)
const reviewsError = ref<string | null>(null)
const soonDays = ref(30)
const overdueCount = computed(() => (reviews.value ?? []).filter((r) => r.overdue).length)

async function loadReviews(): Promise<void> {
  reviewsError.value = null
  try {
    const data = await api<{ documents: ReviewDue[]; soonDays: number }>('/api/reviews/due')
    reviews.value = data.documents
    soonDays.value = data.soonDays
  } catch (e) {
    reviewsError.value = e instanceof ApiError ? e.message : 'Reviews due could not be loaded.'
  }
}

const roles = computed(() => (session.me?.roles ?? []).map(roleLabel))

const sessionEnds = computed(() => {
  const at = session.me?.session.absoluteExpiresAt
  if (at === undefined || at === null) return null
  return formatDateTime(at, session.effectiveTimezone)
})

onMounted(async () => {
  void loadReviews()
  try {
    const response = await fetch('/health/ready', { headers: { Accept: 'application/json' } })
    health.value = response.ok ? 'ready' : 'degraded'
  } catch {
    health.value = 'degraded'
  }
})
</script>

<template>
  <div class="pal-page">
    <header class="pal-page-header">
      <h1>Welcome, {{ session.displayName }}</h1>
      <p>Your account and the state of this PAL installation.</p>
    </header>

    <div class="row q-col-gutter-lg">
      <section
        class="col-12 col-md-6"
        aria-labelledby="account-heading"
      >
        <div class="pal-card">
          <h2
            id="account-heading"
            class="text-subtitle1 text-weight-medium q-mt-none"
          >
            Your access
          </h2>
          <div class="q-gutter-sm q-mb-md">
            <q-chip
              v-for="role in roles"
              :key="role"
              outline
              class="pal-role-chip"
            >
              {{ role }}
            </q-chip>
          </div>
          <dl class="q-ma-none">
            <dt class="text-weight-medium">
              Timezone
            </dt>
            <dd class="q-ml-none q-mb-sm pal-muted">
              {{ session.effectiveTimezone }}
              <span v-if="session.me?.user.timezone === null">(organisation default)</span>
            </dd>
            <dt class="text-weight-medium">
              Session ends
            </dt>
            <dd class="q-ml-none pal-muted">
              {{ sessionEnds ?? 'Unknown' }}
            </dd>
          </dl>
        </div>
      </section>

      <section
        class="col-12 col-md-6"
        aria-labelledby="system-heading"
      >
        <div class="pal-card">
          <h2
            id="system-heading"
            class="text-subtitle1 text-weight-medium q-mt-none"
          >
            System status
          </h2>
          <p
            class="q-mb-none"
            role="status"
          >
            <q-icon
              :name="health === 'ready' ? 'check_circle' : health === 'checking' ? 'hourglass_empty' : 'error'"
              :color="health === 'ready' ? 'positive' : health === 'checking' ? 'grey' : 'negative'"
              size="20px"
              aria-hidden="true"
            />
            {{ health === 'ready' ? 'All services are ready.' : health === 'checking' ? 'Checking…' : 'Some services are not ready. Contact your administrator.' }}
          </p>
          <div class="row q-gutter-sm q-mt-md">
            <q-btn
              outline
              no-caps
              icon="local_library"
              label="Open the library"
              to="/library"
            />
            <q-btn
              outline
              no-caps
              icon="work_outline"
              label="My workspace"
              to="/workspace"
            />
          </div>
        </div>
      </section>

      <section
        class="col-12"
        aria-labelledby="reviews-heading"
      >
        <div class="pal-card">
          <div class="row items-center q-gutter-sm">
            <h2
              id="reviews-heading"
              class="text-subtitle1 text-weight-medium q-my-none"
            >
              Reviews due
            </h2>
            <q-chip
              v-if="overdueCount > 0"
              dense
              icon="warning"
              class="pal-text-danger"
            >
              {{ overdueCount }} overdue
            </q-chip>
          </div>
          <p class="pal-muted">
            Published documents due for their periodic review in the next {{ plural(soonDays, 'day') }}, or already overdue{{ session.can('document.read_all') ? '' : ', among the documents you own or author' }}.
          </p>
          <q-banner
            v-if="reviewsError"
            class="bg-negative text-white"
            rounded
            role="alert"
          >
            {{ reviewsError }}
            <template #action>
              <q-btn
                flat
                no-caps
                color="white"
                label="Try again"
                @click="loadReviews"
              />
            </template>
          </q-banner>
          <div
            v-else-if="reviews === null"
            role="status"
          >
            <q-spinner size="20px" /> Loading…
          </div>
          <p
            v-else-if="reviews.length === 0"
            class="empty-state-sm"
          >
            Nothing is due for review.
          </p>
          <ul
            v-else
            class="pal-plain-list"
          >
            <li
              v-for="r in reviews"
              :key="r.id"
            >
              <router-link
                :to="`/documents/${r.id}`"
                class="pal-list-item"
              >
                <span class="pal-doc-number">{{ r.documentNumber }}</span>
                <span class="text-weight-medium"> {{ r.title }}</span>
                <span
                  class="block text-body2"
                  :class="r.overdue ? 'pal-text-danger' : 'pal-muted'"
                >
                  {{ r.overdue ? 'Overdue since' : 'Due' }} {{ formatDateTime(r.dueAt, session.effectiveTimezone) }} · {{ r.type }} · Revision {{ r.revision }} · Owner {{ r.owner }}
                </span>
              </router-link>
            </li>
          </ul>
        </div>
      </section>
    </div>
  </div>
</template>
