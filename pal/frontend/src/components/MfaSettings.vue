<script setup lang="ts">
import { nextTick, onMounted, ref } from 'vue'
import { api, ApiError } from '@/api/client'
import RecoveryCodes from '@/components/RecoveryCodes.vue'
import { formatDateTime } from '@/format'
import { useSessionStore } from '@/stores/session'

/** Preferences › Sign-in security, for local accounts (decision #33). */
interface MfaStatus { enrolled: boolean; confirmedAt: string | null; recoveryCodesLeft: number }

const session = useSessionStore()
const status = ref<MfaStatus | null>(null)
const loadError = ref<string | null>(null)
const action = ref<'codes' | 'replace' | null>(null)
const code = ref('')
const fieldError = ref<string | null>(null)
const busy = ref(false)
const newCodes = ref<string[] | null>(null)
const dialogError = ref<string | null>(null)
const dialogHeading = ref<HTMLElement | null>(null)

async function load(): Promise<void> {
  loadError.value = null
  try {
    status.value = await api<MfaStatus>('/api/me/mfa')
  } catch (e) {
    loadError.value = e instanceof ApiError ? e.message : 'Sign-in security could not be loaded.'
  }
}

function open(kind: 'codes' | 'replace'): void {
  action.value = kind
  code.value = ''
  fieldError.value = null
  dialogError.value = null
  newCodes.value = null
}

function close(): void {
  action.value = null
  newCodes.value = null
  void load()
}

async function submit(): Promise<void> {
  if (busy.value || action.value === null) return
  fieldError.value = null
  dialogError.value = null
  if (code.value.trim() === '') {
    fieldError.value = 'Enter a code from your authenticator app, or a recovery code.'
    return
  }
  busy.value = true
  try {
    if (action.value === 'codes') {
      newCodes.value = (await api<{ recoveryCodes: string[] }>('/api/me/mfa/recovery-codes', { method: 'POST', body: { code: code.value } })).recoveryCodes
      // The form (and its focused button) is replaced by the codes: move focus to the heading.
      await nextTick()
      dialogHeading.value?.focus()
    } else {
      await api('/api/me/mfa', { method: 'DELETE', body: { code: code.value } })
      // This session may now only set up the new app; other sessions have ended.
      window.location.assign('/set-up-mfa?returnTo=%2Fpreferences')
    }
  } catch (e) {
    if (e instanceof ApiError && e.fields.code !== undefined) fieldError.value = e.fields.code
    else dialogError.value = e instanceof ApiError ? e.message : 'That could not be done. Try again.'
    code.value = ''
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<template>
  <section
    class="pal-card pal-form-narrow q-mt-lg"
    aria-labelledby="mfa-settings-heading"
  >
    <h2
      id="mfa-settings-heading"
      class="text-subtitle1 text-weight-medium q-mt-none"
    >
      Sign-in security
    </h2>
    <q-banner
      v-if="loadError"
      class="bg-negative text-white"
      rounded
      role="alert"
    >
      {{ loadError }}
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
    <div
      v-else-if="status === null"
      role="status"
    >
      <q-spinner size="20px" /> Loading…
    </div>
    <template v-else>
      <p>
        <q-icon
          name="verified_user"
          size="20px"
          class="pal-text-primary"
          aria-hidden="true"
        />
        Two-step sign-in with an authenticator app is <strong>on</strong><span v-if="status.confirmedAt">, since {{ formatDateTime(status.confirmedAt, session.effectiveTimezone) }}</span>. It is required for PAL accounts.
      </p>
      <p :class="status.recoveryCodesLeft <= 2 ? 'pal-text-danger' : 'pal-muted'">
        {{ status.recoveryCodesLeft === 1 ? '1 recovery code left.' : `${status.recoveryCodesLeft} recovery codes left.` }}
        <span v-if="status.recoveryCodesLeft <= 2">Get new ones so you are not locked out if you lose your phone.</span>
      </p>
      <div class="row q-gutter-sm">
        <q-btn
          outline
          no-caps
          icon="key"
          label="Get new recovery codes"
          @click="open('codes')"
        />
        <q-btn
          outline
          no-caps
          icon="phonelink_setup"
          label="Replace authenticator app"
          @click="open('replace')"
        />
      </div>
    </template>

    <q-dialog
      :model-value="action !== null"
      :persistent="newCodes !== null || busy"
      aria-labelledby="mfa-action-heading"
      @update:model-value="close"
    >
      <q-card class="pal-dialog-card">
        <q-card-section>
          <h2
            id="mfa-action-heading"
            ref="dialogHeading"
            class="text-h6 q-my-none"
            tabindex="-1"
          >
            {{ action === 'codes' ? (newCodes ? 'Your new recovery codes' : 'Get new recovery codes') : 'Replace authenticator app' }}
          </h2>
        </q-card-section>
        <q-card-section v-if="newCodes">
          <p class="pal-muted">
            Your previous recovery codes no longer work.
          </p>
          <RecoveryCodes
            :codes="newCodes"
            :account="session.me?.user.username ?? ''"
            @done="close"
          />
        </q-card-section>
        <form
          v-else
          novalidate
          @submit.prevent="submit"
        >
          <q-card-section class="q-pt-none">
            <q-banner
              v-if="dialogError"
              class="bg-negative text-white q-mb-md"
              rounded
              role="alert"
            >
              {{ dialogError }}
            </q-banner>
            <p>
              {{ action === 'codes'
                ? 'Your current recovery codes will stop working. Confirm with a code from your authenticator app, or one of your recovery codes.'
                : 'Your current app stops working and you set up a new one next. You will be signed out on your other devices. Confirm with a code from your current app, or a recovery code if you no longer have it.' }}
            </p>
            <q-input
              v-model="code"
              outlined
              autofocus
              label="6-digit code from your app, or a recovery code"
              autocomplete="one-time-code"
              autocapitalize="none"
              spellcheck="false"
              maxlength="20"
              :error="fieldError !== null"
              :error-message="fieldError ?? undefined"
            />
          </q-card-section>
          <q-card-actions align="right">
            <q-btn
              flat
              no-caps
              label="Cancel"
              @click="close"
            />
            <q-btn
              type="submit"
              color="primary"
              unelevated
              no-caps
              :label="action === 'codes' ? 'Get new codes' : 'Continue'"
              :loading="busy"
            />
          </q-card-actions>
        </form>
      </q-card>
    </q-dialog>
  </section>
</template>
