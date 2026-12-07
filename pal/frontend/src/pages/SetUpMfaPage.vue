<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, ApiError } from '@/api/client'
import BrandMark from '@/components/BrandMark.vue'
import QrCode from '@/components/QrCode.vue'
import RecoveryCodes from '@/components/RecoveryCodes.vue'
import { safeReturnTo } from '@/returnTo'
import { useSessionStore } from '@/stores/session'

/**
 * Setting up an authenticator app (decision #33). Every local account must do this before it
 * can use PAL; the server refuses everything else until it is done.
 */
const session = useSessionStore()
const route = useRoute()
const step = ref<'intro' | 'scan' | 'codes'>('intro')
const enrolment = ref<{ secret: string; uri: string } | null>(null)
const code = ref('')
const recoveryCodes = ref<string[]>([])
const error = ref<string | null>(null)
const fieldError = ref<string | null>(null)
const busy = ref(false)
const showKey = ref(false)
const stepHeading = ref<HTMLElement | null>(null)
const codeInput = ref<{ focus: () => void } | null>(null)
const keyStatus = ref('')

const returnTo = computed(() => safeReturnTo(route.query.returnTo))
const groupedKey = computed(() => (enrolment.value?.secret ?? '').replace(/(.{4})/g, '$1 ').trim())
const account = computed(() => session.me?.user.username ?? '')
// Only ever bind an otpauth: link (never another scheme such as javascript:).
const appLink = computed(() => (enrolment.value?.uri.startsWith('otpauth://totp/') === true ? enrolment.value.uri : undefined))
const qrLabel = computed(() => (account.value === '' ? 'QR code to add your PAL account to an authenticator app' : `QR code to add ${account.value} to an authenticator app`))

/** Same-phone set-up: the key can be copied into the app instead of typed. */
async function copyKey(): Promise<void> {
  keyStatus.value = ''
  await nextTick()
  try {
    await navigator.clipboard.writeText(enrolment.value?.secret ?? '')
    keyStatus.value = 'Setup key copied. Paste it into your authenticator app.'
  } catch {
    keyStatus.value = 'Copying is not available in this browser. Type the key instead.'
  }
}

// Recovery codes are shown only once: warn before leaving the page until they are confirmed.
function warnBeforeLeaving(event: BeforeUnloadEvent): void {
  event.preventDefault()
}
watch(() => step.value === 'codes', (showingCodes) => {
  if (showingCodes) window.addEventListener('beforeunload', warnBeforeLeaving)
  else window.removeEventListener('beforeunload', warnBeforeLeaving)
})
onBeforeUnmount(() => window.removeEventListener('beforeunload', warnBeforeLeaving))
async function focusHeading(): Promise<void> {
  await nextTick()
  stepHeading.value?.focus()
}

async function start(): Promise<void> {
  if (busy.value) return
  busy.value = true
  error.value = null
  try {
    enrolment.value = await api<{ secret: string; uri: string }>('/api/me/mfa/enrolment', { method: 'POST' })
    step.value = 'scan'
    await focusHeading()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Setting up could not start. Try again.'
  } finally {
    busy.value = false
  }
}

async function confirm(): Promise<void> {
  if (busy.value) return
  fieldError.value = null
  error.value = null
  if (!/^\d{6}$/.test(code.value.replace(/\s+/g, ''))) {
    fieldError.value = 'Enter the 6-digit code your app shows.'
    return
  }
  busy.value = true
  try {
    const result = await api<{ recoveryCodes: string[] }>('/api/me/mfa/enrolment/confirm', { method: 'POST', body: { code: code.value } })
    recoveryCodes.value = result.recoveryCodes
    enrolment.value = null
    step.value = 'codes'
    await focusHeading()
  } catch (e) {
    if (e instanceof ApiError && e.fields.code !== undefined) fieldError.value = e.fields.code
    else error.value = e instanceof ApiError ? e.message : 'The code could not be checked. Try again.'
    code.value = ''
    codeInput.value?.focus()
  } finally {
    busy.value = false
  }
}

function finish(): void {
  window.removeEventListener('beforeunload', warnBeforeLeaving)
  // Full navigation so the session (now unrestricted) is reloaded.
  window.location.assign(returnTo.value)
}

async function signOut(): Promise<void> {
  try {
    await session.signOut()
  } catch {
    error.value = 'Sign-out could not be confirmed. Close the browser to end your session.'
  }
}
</script>

<template>
  <q-layout view="hHh lpR fFf">
    <q-page-container>
      <q-page class="flex flex-center q-pa-md">
        <section
          class="pal-card pal-signin-card"
          aria-labelledby="mfa-heading"
        >
          <div class="text-h6 q-mb-md">
            <BrandMark />
          </div>
          <h1
            id="mfa-heading"
            class="text-h5 q-mt-none q-mb-sm"
          >
            Set up two-step sign-in
          </h1>
          <q-banner
            v-if="error"
            class="bg-negative text-white q-mb-md"
            rounded
            role="alert"
          >
            {{ error }}
          </q-banner>

          <template v-if="step === 'intro'">
            <p>
              PAL accounts sign in with a password <strong>and</strong> a code from an authenticator app on your phone, such as Microsoft Authenticator, Google Authenticator or 1Password. Someone who learns your password still cannot sign in.
            </p>
            <p class="pal-muted">
              Have your phone ready. This takes about a minute.
            </p>
            <div class="row justify-between items-center q-mt-md">
              <q-btn
                flat
                no-caps
                label="Sign out"
                @click="signOut"
              />
              <q-btn
                color="primary"
                unelevated
                no-caps
                label="Set up now"
                :loading="busy"
                @click="start"
              />
            </div>
          </template>

          <template v-else-if="step === 'scan' && enrolment">
            <h2
              ref="stepHeading"
              class="text-subtitle1 text-weight-medium q-mt-none"
              tabindex="-1"
            >
              1. Add PAL to your app
            </h2>
            <p>In your authenticator app, add an account and scan this code.</p>
            <div class="row justify-center q-mb-sm">
              <QrCode
                :value="enrolment.uri"
                :label="qrLabel"
              />
            </div>
            <q-btn
              flat
              dense
              no-caps
              :icon="showKey ? 'expand_less' : 'expand_more'"
              :label="showKey ? 'Hide the setup key' : 'Can\'t scan, or setting up on this phone? Use a setup key'"
              :aria-expanded="showKey ? 'true' : 'false'"
              aria-controls="mfa-setup-key"
              @click="showKey = !showKey"
            />
            <div
              v-show="showKey"
              id="mfa-setup-key"
              class="q-mt-sm"
            >
              <p class="q-mb-xs">
                In your app, choose the option to enter a key or code manually (time-based), then type or paste:
              </p>
              <p class="pal-secret-key text-body1">
                {{ groupedKey }}
              </p>
              <div class="row q-gutter-sm q-mb-sm">
                <q-btn
                  outline
                  dense
                  no-caps
                  icon="content_copy"
                  label="Copy setup key"
                  @click="copyKey"
                />
                <q-btn
                  v-if="appLink"
                  outline
                  dense
                  no-caps
                  icon="open_in_new"
                  label="Open in authenticator app on this device"
                  :href="appLink"
                />
              </div>
              <p
                class="pal-muted text-body2"
                role="status"
              >
                {{ keyStatus }}
              </p>
              <p class="pal-muted text-body2">
                Account: {{ account }}
              </p>
            </div>
            <h2 class="text-subtitle1 text-weight-medium">
              2. Enter the code it shows
            </h2>
            <form
              novalidate
              class="q-gutter-y-md"
              @submit.prevent="confirm"
            >
              <q-input
                ref="codeInput"
                v-model="code"
                outlined
                label="6-digit code from your app"
                inputmode="numeric"
                autocomplete="one-time-code"
                maxlength="7"
                :error="fieldError !== null"
                :error-message="fieldError ?? undefined"
              />
              <div class="row justify-between items-center">
                <q-btn
                  flat
                  no-caps
                  label="Sign out"
                  @click="signOut"
                />
                <q-btn
                  type="submit"
                  color="primary"
                  unelevated
                  no-caps
                  label="Turn on"
                  :loading="busy"
                />
              </div>
            </form>
          </template>

          <template v-else-if="step === 'codes'">
            <h2
              ref="stepHeading"
              class="text-subtitle1 text-weight-medium q-mt-none"
              tabindex="-1"
            >
              Two-step sign-in is on. Save your recovery codes
            </h2>
            <RecoveryCodes
              :codes="recoveryCodes"
              :account="account"
              @done="finish"
            />
          </template>
        </section>
      </q-page>
    </q-page-container>
  </q-layout>
</template>
