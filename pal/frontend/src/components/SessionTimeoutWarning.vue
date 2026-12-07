<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api, ApiError, setActivityHandler } from '@/api/client'
import { formatDateTime } from '@/format'
import { useSessionStore } from '@/stores/session'

/**
 * Warns before the session ends (WCAG 2.2.1 Timing Adjustable). The server ends a session
 * after PAL_SESSION_IDLE_SECONDS without requests, and at an absolute limit after sign-in.
 * Two minutes before either, this dialog appears. An idle timeout can be extended with one
 * request ("Stay signed in"); the absolute limit is a security control that cannot be
 * extended (SECURITY §3.1), so the dialog asks the user to save. Any successful API call
 * (autosave included, in any tab) counts as activity, so people who are working are never
 * interrupted.
 *
 * When the countdown runs out the client ends the session itself (logout, then sign-in) and
 * never "checks" with a request: a check could land a fraction of a second before the
 * server's own expiry and silently renew a session nobody is using.
 */
const WARN_SECONDS = 120
// Past the limit, wait this long so the server has certainly expired the session first
// (its expiry is stored in whole seconds), then end it explicitly.
const GRACE_SECONDS = 5
const session = useSessionStore()
const lastActivity = ref(Date.now())
const now = ref(Date.now())
const dismissedAbsolute = ref(false)
const extending = ref(false)
const extendError = ref<string | null>(null)
const signingOut = ref(false)
const ended = ref(false)
let timer: ReturnType<typeof setInterval> | null = null

// floor/ceil keep the client's deadline at or after the server's, never before it.
const idleLeft = computed(() => {
  const idle = session.me?.session.idleTimeoutSeconds ?? 0
  return idle > 0 ? Math.ceil(idle - (now.value - lastActivity.value) / 1000) : Infinity
})
const absoluteLeft = computed(() => {
  const at = session.me?.session.absoluteExpiresAt
  return at ? Math.ceil((new Date(at).getTime() - now.value) / 1000) : Infinity
})
const secondsLeft = computed(() => Math.min(idleLeft.value, absoluteLeft.value))
const reason = computed<'idle' | 'absolute' | 'ended' | null>(() => {
  if (ended.value) return 'ended'
  if (session.status !== 'authenticated') return null
  if (secondsLeft.value <= 0) return 'ended'
  if (absoluteLeft.value <= WARN_SECONDS && absoluteLeft.value <= idleLeft.value) return dismissedAbsolute.value ? null : 'absolute'
  if (idleLeft.value <= WARN_SECONDS) return 'idle'
  return null
})
const countdown = computed(() => {
  const s = Math.max(0, secondsLeft.value)
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
})
const heading = computed(() => (reason.value === 'idle' ? 'Are you still there?'
  : reason.value === 'absolute' ? 'Your session is about to end' : 'Your session has ended'))

// Activity in another tab of PAL also resets the server's idle timer; share it so this tab
// does not warn while the user works elsewhere. Storage can be unavailable (private mode).
const STORAGE_KEY = 'pal.lastActivity'
function recordActivity(): void {
  if (ended.value) return
  lastActivity.value = Date.now()
  extendError.value = null
  try { localStorage.setItem(STORAGE_KEY, String(lastActivity.value)) } catch { /* per-tab only */ }
}
function onStorage(event: StorageEvent): void {
  if (event.key !== STORAGE_KEY || event.newValue === null || ended.value) return
  const at = Number(event.newValue)
  if (Number.isFinite(at) && at > lastActivity.value && at <= Date.now() + 5000) lastActivity.value = at
}

async function staySignedIn(): Promise<void> {
  if (extending.value) return
  extending.value = true
  extendError.value = null
  try {
    await api('/api/me')
  } catch (e) {
    // A 401 is handled globally (sign-in page). Anything else: say so; the countdown continues.
    if (!(e instanceof ApiError && e.status === 401)) extendError.value = 'PAL could not be reached, so your session was not extended. Try again.'
  } finally {
    extending.value = false
  }
}

async function signOutNow(): Promise<void> {
  if (signingOut.value) return
  signingOut.value = true
  await session.signOut()
}

async function endSession(): Promise<void> {
  ended.value = true
  if (timer !== null) clearInterval(timer)
  // Destroy the server session even if a clock difference means it has not expired yet.
  await api('/api/session/logout', { method: 'POST' }).catch(() => undefined)
  session.handleSessionEnded()
}

function tick(): void {
  now.value = Date.now()
  if (!ended.value && session.status === 'authenticated' && secondsLeft.value <= -GRACE_SECONDS) void endSession()
}

onMounted(() => {
  setActivityHandler(recordActivity)
  window.addEventListener('storage', onStorage)
  timer = setInterval(tick, 1000)
})
onBeforeUnmount(() => {
  setActivityHandler(null)
  window.removeEventListener('storage', onStorage)
  if (timer !== null) clearInterval(timer)
})
</script>

<template>
  <q-dialog
    :model-value="reason !== null"
    persistent
    aria-labelledby="session-timeout-heading"
    aria-describedby="session-timeout-desc"
  >
    <q-card class="pal-dialog-card">
      <q-card-section>
        <h2
          id="session-timeout-heading"
          class="text-h6 q-my-none"
        >
          {{ heading }}
        </h2>
        <p
          v-if="reason === 'idle'"
          id="session-timeout-desc"
          class="q-mt-sm q-mb-none"
        >
          For security, PAL signs you out after a period without activity. You will be signed out in <strong>{{ countdown }}</strong>. Unsaved changes would be lost.
        </p>
        <p
          v-else-if="reason === 'absolute'"
          id="session-timeout-desc"
          class="q-mt-sm q-mb-none"
        >
          Sessions last at most until {{ formatDateTime(session.me?.session.absoluteExpiresAt, session.effectiveTimezone) }} (in <strong>{{ countdown }}</strong>). This limit cannot be extended. Save your work now; you will need to sign in again.
        </p>
        <p
          v-else
          id="session-timeout-desc"
          class="q-mt-sm q-mb-none"
        >
          Taking you to the sign-in page…
        </p>
        <p
          v-if="extendError"
          class="q-mt-sm q-mb-none pal-text-danger"
          role="alert"
        >
          {{ extendError }}
        </p>
      </q-card-section>
      <q-card-actions
        v-if="reason !== 'ended'"
        align="right"
      >
        <template v-if="reason === 'idle'">
          <q-btn
            flat
            no-caps
            label="Sign out now"
            :loading="signingOut"
            @click="signOutNow"
          />
          <q-btn
            color="primary"
            unelevated
            no-caps
            label="Stay signed in"
            :loading="extending"
            autofocus
            @click="staySignedIn"
          />
        </template>
        <q-btn
          v-else
          color="primary"
          unelevated
          no-caps
          label="OK, I will save now"
          autofocus
          @click="dismissedAbsolute = true"
        />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>
