<script setup lang="ts">
import { useLeaveGuard } from '@/composables/useLeaveGuard'
import { computed, onMounted, ref, watch } from 'vue'
import RoleRequestsPanel from '@/components/RoleRequestsPanel.vue'
import { useQuasar } from 'quasar'
import { api, ApiError } from '@/api/client'
import { formatDateTime, roleLabel } from '@/format'
import { useSessionStore } from '@/stores/session'
import { palDialog } from '@/dialogs'

interface AdminUser {
  id: string
  displayName: string
  email: string | null
  username: string | null
  signInMethod: 'password' | 'entra'
  isActive: boolean
  lastSignInAt: string | null
  lockedUntil: string | null
  mustChangePassword: boolean
  /** Local accounts: authenticator app set up; null for single sign-on. */
  mfaEnrolled: boolean | null
  explicitRoles: string[]
  groupRoles: string[]
}
interface RoleInfo { value: string; permissions: string[] }

const MODULES: Record<string, string> = {
  library: 'Library',
  document: 'Documents',
  workflow: 'Approvals',
  publication: 'Publication',
  admin: 'Administration',
  audit: 'Audit',
  report: 'Reports',
  system: 'System',
}

const $q = useQuasar()
const session = useSessionStore()
const users = ref<AdminUser[]>([])
const roles = ref<RoleInfo[]>([])
const search = ref('')
const selectedId = ref<string | null>(null)
const draftRoles = ref<string[]>([])
const saving = ref(false)
const loadError = ref<string | null>(null)
const loading = ref(true)
const activating = ref(false)
const actionError = ref<string | null>(null)
const openModules = ref<string[]>([])
const creating = ref(false)
const newUser = ref({ username: '', displayName: '', email: '', roles: [] as string[] })
const createErrors = ref<Record<string, string>>({})
// Username is auto-suggested from the full name until the administrator edits it themselves.
const usernameEdited = ref(false)
// One-time temporary-password reveal (shown after create or reset), with a copy affordance.
const tempPassword = ref<string | null>(null)
const tempPasswordName = ref('')

const filtered = computed(() => {
  const needle = search.value.trim().toLowerCase()
  return needle === '' ? users.value : users.value.filter((u) => [u.displayName, u.email ?? '', u.username ?? ''].some((v) => v.toLowerCase().includes(needle)))
})
const selected = computed(() => users.value.find((u) => u.id === selectedId.value) ?? null)
const dirty = computed(() => selected.value !== null && [...draftRoles.value].sort().join() !== [...selected.value.explicitRoles].sort().join())
const allPermissions = computed(() => [...new Set(roles.value.flatMap((r) => r.permissions))].sort())
const effective = computed(() => {
  if (selected.value === null) return new Set<string>()
  const held = new Set([...draftRoles.value, ...selected.value.groupRoles])
  return new Set(roles.value.filter((r) => held.has(r.value)).flatMap((r) => r.permissions).concat('library.read'))
})
const modules = computed(() => {
  const groups: Record<string, string[]> = {}
  for (const p of [...allPermissions.value, 'library.read']) {
    const key = p.split('.')[0] ?? p
    const list = (groups[key] ??= [])
    if (!list.includes(p)) list.push(p)
  }
  return Object.entries(groups).map(([key, perms]) => ({ key, label: MODULES[key] ?? key, perms, granted: perms.filter((p) => effective.value.has(p)).length }))
})
const totalGranted = computed(() => effective.value.size)
// Only an Owner may confer the Owner role, so a non-Owner never sees it as a create option.
// The server enforces this regardless (owner_grant_forbidden).
const createRoles = computed(() => roles.value.filter((r) => r.value !== 'OWNER' || session.canGrantOwner))

function initials(name: string): string {
  return name.split(/\s+/).map((p) => p[0] ?? '').join('').slice(0, 2).toUpperCase()
}

/** Derives a valid username candidate from a person's name (e.g. "Jane Doe" → "jane.doe"). */
function slugifyUsername(name: string): string {
  return name
    .toLowerCase()
    .normalize('NFKD')
    .replace(/[^a-z0-9]+/g, '.')
    .replace(/^[._-]+|[._-]+$/g, '')
    .slice(0, 64)
}

function canToggleRole(role: string): boolean {
  return role !== 'OWNER' || session.canGrantOwner
}

function roleState(role: string): 'group' | 'explicit' | 'none' {
  if (selected.value?.groupRoles.includes(role) === true) return 'group'
  return draftRoles.value.includes(role) ? 'explicit' : 'none'
}

async function load(): Promise<void> {
  loadError.value = null
  try {
    const data = await api<{ users: AdminUser[]; roles: RoleInfo[] }>('/api/admin/users')
    users.value = data.users
    roles.value = data.roles
    if (selectedId.value === null && data.users[0] !== undefined) selectedId.value = data.users[0].id
  } catch (e) {
    loadError.value = e instanceof ApiError ? e.message : 'Users could not be loaded.'
  } finally {
    loading.value = false
  }
}

watch(selected, (user, previous) => {
  const sameUser = user !== null && user.id === previous?.id
  // A refresh of the same user (after a reset, say) must not discard unsaved role edits.
  if (sameUser && [...draftRoles.value].sort().join() !== [...previous.explicitRoles].sort().join()) return
  draftRoles.value = user === null ? [] : [...user.explicitRoles]
  if (sameUser) return
  actionError.value = null
  openModules.value = modules.value.slice(0, 3).map((m) => m.key)
})

useLeaveGuard(dirty)

function selectUser(id: string): void {
  if (dirty.value) {
    palDialog($q, { title: 'Discard unsaved changes?', message: 'The role changes for this user have not been saved.', cancel: { flat: true, noCaps: true, label: 'Keep editing' }, ok: { color: 'negative', unelevated: true, noCaps: true, label: 'Discard' }, focus: 'cancel' })
      .onOk(() => { selectedId.value = id })
    return
  }
  selectedId.value = id
}

function toggleRole(role: string): void {
  draftRoles.value = draftRoles.value.includes(role) ? draftRoles.value.filter((r) => r !== role) : [...draftRoles.value, role]
}

async function saveRoles(): Promise<void> {
  if (selected.value === null || saving.value) return
  saving.value = true
  actionError.value = null
  try {
    const result = await api<{ pending?: boolean; soleAdministrator?: boolean }>(`/api/admin/users/${selected.value.id}/roles`, { method: 'PUT', body: { roles: draftRoles.value } })
    if (result.pending === true) {
      $q.notify({ type: 'info', message: 'Sent for approval: another Owner or System Administrator must confirm this change. Nothing has changed yet.', timeout: 0, actions: [{ label: 'Dismiss', color: 'white' }] })
    } else if (result.soleAdministrator === true) {
      $q.notify({ type: 'warning', message: 'Roles saved without a second approver, because you are the only administrator. The change is flagged for review.', timeout: 0, actions: [{ label: 'Dismiss' }] })
    } else {
      $q.notify({ type: 'positive', message: 'Roles saved.' })
    }
    await load()
    // A held change has not happened: show the person's real roles, not the request.
    if (result.pending === true && selected.value !== null) draftRoles.value = [...selected.value.explicitRoles]
    void requestsPanel.value?.load()
  } catch (e) {
    actionError.value = e instanceof ApiError ? e.message : 'Roles could not be saved.'
  } finally {
    saving.value = false
  }
}

const requestsPanel = ref<InstanceType<typeof RoleRequestsPanel> | null>(null)
// Pending two-person-rule requests by target user id, for the editor and the user list.
const pendingByUser = ref<Record<string, { from: string[]; to: string[]; requestedBy: string }>>({})
// Extra explanation shown in the temporary-password dialog after creating an account.
const tempNote = ref<string | null>(null)

function onRequestsLoaded(requests: { target: { id: string }; from: string[]; to: string[]; requestedBy: { displayName: string } }[]): void {
  pendingByUser.value = Object.fromEntries(requests.map((r) => [r.target.id, { from: r.from, to: r.to, requestedBy: r.requestedBy.displayName }]))
}

function showTemporary(name: string, password: string): void {
  tempNote.value = null
  tempPasswordName.value = name
  tempPassword.value = password
}

async function copyTempPassword(): Promise<void> {
  if (tempPassword.value === null) return
  try {
    await navigator.clipboard.writeText(tempPassword.value)
    $q.notify({ type: 'positive', message: 'Password copied to the clipboard.' })
  } catch {
    // Clipboard access can be blocked (insecure context or denied permission); the password
    // stays on screen to copy by hand.
    $q.notify({ type: 'warning', message: 'Copy is unavailable here — select the password to copy it.' })
  }
}

function openCreate(): void {
  newUser.value = { username: '', displayName: '', email: '', roles: [] }
  createErrors.value = {}
  usernameEdited.value = false
  creating.value = true
}

// Keep the username in step with the name until the administrator takes over the field.
watch(() => newUser.value.displayName, (name) => {
  if (!usernameEdited.value) newUser.value.username = slugifyUsername(name)
})

function resetPassword(user: AdminUser): void {
  palDialog($q, { title: `Reset ${user.displayName}'s password?`, message: 'Their current password stops working immediately. You will see a temporary password once.', cancel: { flat: true, noCaps: true, label: 'Cancel' }, ok: { color: 'negative', unelevated: true, noCaps: true, label: 'Reset password' }, focus: 'cancel', persistent: true })
    .onOk(() => {
      void (async () => {
        try {
          const result = await api<{ temporaryPassword: string }>(`/api/admin/users/${user.id}/reset-password`, { method: 'POST' })
          showTemporary(user.displayName, result.temporaryPassword)
          await load()
        } catch (e) {
          actionError.value = e instanceof ApiError ? e.message : 'The password could not be reset.'
        }
      })()
    })
}

function resetMfa(user: AdminUser): void {
  palDialog($q, { title: `Reset ${user.displayName}'s two-step sign-in?`, message: 'Use this when they have lost their phone and their recovery codes. Their authenticator app and recovery codes stop working, they are signed out everywhere, and they must set up a new app at their next sign-in. Confirm who is asking before you do this.', cancel: { flat: true, noCaps: true, label: 'Cancel' }, ok: { color: 'negative', unelevated: true, noCaps: true, label: 'Reset two-step sign-in' }, focus: 'cancel', persistent: true })
    .onOk(() => {
      void (async () => {
        actionError.value = null
        try {
          await api(`/api/admin/users/${user.id}/reset-mfa`, { method: 'POST' })
          $q.notify({ type: 'positive', message: `${user.displayName} must set up a new authenticator app at their next sign-in.` })
          await load()
        } catch (e) {
          actionError.value = e instanceof ApiError ? e.message : 'Two-step sign-in could not be reset.'
        }
      })()
    })
}

function confirmSetActive(user: AdminUser, active: boolean): void {
  if (active) {
    void setActive(user, true)
    return
  }
  palDialog($q, { title: `Deactivate ${user.displayName}?`, message: 'They are signed out and cannot sign in until the account is reactivated. Their history is kept.', cancel: { flat: true, noCaps: true, label: 'Cancel' }, ok: { color: 'negative', unelevated: true, noCaps: true, label: 'Deactivate' }, focus: 'cancel', persistent: true })
    .onOk(() => { void setActive(user, false) })
}

async function setActive(user: AdminUser, active: boolean): Promise<void> {
  if (activating.value) return
  activating.value = true
  actionError.value = null
  try {
    await api(`/api/admin/users/${user.id}/active`, { method: 'PUT', body: { isActive: active } })
    $q.notify({ type: 'positive', message: active ? 'Account reactivated.' : 'Account deactivated.' })
    await load()
  } catch (e) {
    actionError.value = e instanceof ApiError ? e.message : 'The account could not be updated.'
  } finally {
    activating.value = false
  }
}

async function createUser(): Promise<void> {
  if (saving.value) return
  saving.value = true
  createErrors.value = {}
  try {
    const result = await api<{ id: string; temporaryPassword: string; pendingRoleRequest?: string; soleAdministrator?: boolean }>('/api/admin/users', { method: 'POST', body: newUser.value })
    creating.value = false
    showTemporary(newUser.value.displayName, result.temporaryPassword)
    if (result.pendingRoleRequest !== undefined) {
      tempNote.value = 'The Owner role is waiting for a second Owner or System Administrator, who can approve it only after this person has signed in and chosen their own password.'
      void requestsPanel.value?.load()
    } else if (result.soleAdministrator === true) {
      tempNote.value = 'Owner was granted without a second approver because you are the only administrator. The change is flagged for review on this page.'
      void requestsPanel.value?.load()
    }
    newUser.value = { username: '', displayName: '', email: '', roles: [] }
    usernameEdited.value = false
    await load()
    selectedId.value = result.id
  } catch (e) {
    createErrors.value = e instanceof ApiError ? { ...e.fields, ...(Object.keys(e.fields).length === 0 ? { form: e.message } : {}) } : { form: 'The account could not be created.' }
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="pal-page pal-page-wide">
    <header class="pal-page-header row items-start justify-between q-gutter-sm">
      <div>
        <h1>Users</h1>
        <p>Local accounts and single sign-on users, and the organisation-wide roles they hold. Document-level access is managed on each document.</p>
      </div>
      <q-btn
        color="primary"
        unelevated
        no-caps
        icon="person_add"
        label="New local user"
        @click="openCreate"
      />
    </header>
    <q-banner
      v-if="loadError"
      class="bg-negative text-white q-mb-md"
      rounded
      role="alert"
    >
      {{ loadError }}
    </q-banner>

    <RoleRequestsPanel
      ref="requestsPanel"
      @changed="load"
      @loaded="onRequestsLoaded"
    />

    <div class="pal-iam">
      <!-- User list -->
      <section
        class="pal-iam-list pal-card q-pa-none"
        aria-labelledby="user-list-heading"
      >
        <h2
          id="user-list-heading"
          class="pal-visually-hidden"
        >
          User list
        </h2>
        <div class="q-pa-md">
          <q-input
            v-model="search"
            outlined
            dense
            clearable
            label="Search users"
          >
            <template #prepend>
              <q-icon
                name="search"
                aria-hidden="true"
              />
            </template>
          </q-input>
        </div>
        <div
          v-if="loading"
          class="q-pa-md"
          role="status"
        >
          <q-spinner size="24px" /> Loading users…
        </div>
        <p
          v-else-if="filtered.length === 0 && !loadError"
          class="empty-state-sm q-pa-md"
        >
          No users match.
        </p>
        <ul
          v-else-if="filtered.length > 0"
          class="pal-plain-list"
        >
          <li
            v-for="user in filtered"
            :key="user.id"
          >
            <button
              type="button"
              class="pal-iam-user"
              :class="{ 'pal-iam-user--active': user.id === selectedId }"
              :aria-current="user.id === selectedId ? 'true' : undefined"
              @click="selectUser(user.id)"
            >
              <span
                class="pal-avatar"
                aria-hidden="true"
              >{{ initials(user.displayName) }}</span>
              <span class="pal-iam-user-text">
                <span class="text-weight-medium">{{ user.displayName }}<span
                  v-if="!user.isActive"
                  class="pal-muted"
                > (inactive)</span></span>
                <span class="pal-muted text-caption">{{ user.signInMethod === 'password' ? `Password · ${user.username}` : `Entra · ${user.email ?? ''}` }}</span>
                <span class="text-caption">{{ [...new Set([...user.explicitRoles, ...user.groupRoles])].map(roleLabel).join(', ') || 'Reader' }}<span
                  v-if="pendingByUser[user.id]"
                  class="pal-muted"
                > · change pending</span></span>
              </span>
            </button>
          </li>
        </ul>
      </section>

      <!-- Editor -->
      <section
        v-if="selected"
        class="pal-iam-editor"
        aria-labelledby="editor-heading"
      >
        <div class="pal-card">
          <h2
            id="editor-heading"
            class="text-h6 q-mt-none q-mb-xs"
          >
            {{ selected.displayName }}
          </h2>
          <p class="pal-muted q-mb-sm">
            {{ selected.signInMethod === 'password' ? `Local account · username ${selected.username}` : `Microsoft Entra ID · ${selected.email ?? ''}` }}
            · Last sign-in: {{ selected.lastSignInAt ? formatDateTime(selected.lastSignInAt, session.effectiveTimezone) : 'never' }}
            <span v-if="selected.lockedUntil && new Date(selected.lockedUntil) > new Date()"> · Locked until {{ formatDateTime(selected.lockedUntil, session.effectiveTimezone) }}</span>
            <span v-if="selected.mustChangePassword"> · Must change password</span>
            <span v-if="selected.mfaEnrolled === true"> · Two-step sign-in on</span>
            <span v-else-if="selected.mfaEnrolled === false"> · Two-step sign-in not set up yet</span>
          </p>
          <q-banner
            v-if="pendingByUser[selected.id]"
            class="pal-editing-banner q-mb-md"
            rounded
          >
            A change is waiting for a second approver: {{ (pendingByUser[selected.id]?.from ?? []).map(roleLabel).join(', ') || 'Reader only' }} → <strong>{{ (pendingByUser[selected.id]?.to ?? []).map(roleLabel).join(', ') || 'Reader only' }}</strong>, requested by {{ pendingByUser[selected.id]?.requestedBy }}. The roles below are the current ones.
          </q-banner>
          <q-banner
            v-if="actionError"
            class="bg-negative text-white q-mb-md"
            rounded
            role="alert"
          >
            {{ actionError }}
          </q-banner>
          <div class="row q-gutter-sm">
            <q-btn
              v-if="selected.signInMethod === 'password'"
              outline
              no-caps
              icon="lock_reset"
              label="Reset password"
              @click="resetPassword(selected)"
            />
            <q-btn
              v-if="selected.signInMethod === 'password' && selected.mfaEnrolled === true && selected.id !== session.me?.user.id"
              outline
              no-caps
              icon="phonelink_erase"
              label="Reset two-step sign-in"
              @click="resetMfa(selected)"
            />
            <q-btn
              v-if="selected.id !== session.me?.user.id"
              flat
              no-caps
              :class="selected.isActive ? 'pal-text-danger' : ''"
              :label="selected.isActive ? 'Deactivate account' : 'Reactivate account'"
              :loading="activating"
              @click="confirmSetActive(selected, !selected.isActive)"
            />
          </div>
        </div>

        <div class="pal-card q-mt-md">
          <div class="row items-center justify-between q-gutter-sm">
            <h3 class="text-subtitle1 text-weight-medium q-my-none">
              Roles
            </h3>
            <q-btn
              color="primary"
              unelevated
              no-caps
              :label="dirty ? 'Save changes' : 'Saved'"
              :loading="saving"
              :disable="!dirty || saving"
              @click="saveRoles"
            />
          </div>
          <p
            v-if="dirty"
            class="pal-text-primary q-mb-none q-mt-xs"
            role="status"
          >
            Unsaved changes
          </p>
          <ul
            class="pal-legend pal-plain-list q-my-sm"
            aria-label="Legend"
          >
            <li><span class="pal-dot pal-dot--group" /> From a directory group (change the group mapping or membership)</li>
            <li><span class="pal-dot pal-dot--explicit" /> Granted directly here</li>
            <li><span class="pal-dot pal-dot--none" /> Not held</li>
          </ul>
          <ul class="pal-plain-list">
            <li
              v-for="role in roles"
              :key="role.value"
              class="row items-center q-py-xs"
            >
              <span
                class="pal-dot q-mr-sm"
                :class="`pal-dot--${roleState(role.value)}`"
                aria-hidden="true"
              />
              <q-checkbox
                :model-value="draftRoles.includes(role.value) || selected.groupRoles.includes(role.value)"
                :disable="selected.groupRoles.includes(role.value) || !canToggleRole(role.value)"
                :label="`${roleLabel(role.value)}${selected.groupRoles.includes(role.value) ? ' (from group)' : role.value === 'OWNER' ? ' (superuser)' : ''}`"
                @update:model-value="toggleRole(role.value)"
              />
            </li>
          </ul>
        </div>

        <div class="pal-card q-mt-md">
          <div class="row items-center justify-between q-gutter-sm">
            <h3 class="text-subtitle1 text-weight-medium q-my-none">
              Effective permissions <span class="pal-muted">({{ totalGranted }}/{{ allPermissions.length + (allPermissions.includes('library.read') ? 0 : 1) }})</span>
            </h3>
            <div class="row q-gutter-xs">
              <q-btn
                flat
                dense
                no-caps
                label="Expand all"
                @click="openModules = modules.map((m) => m.key)"
              />
              <q-btn
                flat
                dense
                no-caps
                label="Collapse all"
                @click="openModules = []"
              />
            </div>
          </div>
          <div class="q-mt-sm">
            <details
              v-for="mod in modules"
              :key="mod.key"
              class="pal-accordion"
              :open="openModules.includes(mod.key)"
              @toggle="(e: Event) => { const open = (e.target as HTMLDetailsElement).open; openModules = open ? [...new Set([...openModules, mod.key])] : openModules.filter((k) => k !== mod.key) }"
            >
              <summary>
                <span class="text-weight-medium">{{ mod.label }}</span>
                <span class="pal-muted">{{ mod.granted }}/{{ mod.perms.length }} granted</span>
              </summary>
              <ul class="pal-plain-list q-px-md q-pb-sm">
                <li
                  v-for="p in mod.perms"
                  :key="p"
                  class="row items-center q-gutter-sm"
                >
                  <q-icon
                    :name="effective.has(p) ? 'check' : 'close'"
                    size="16px"
                    aria-hidden="true"
                  />
                  <span :class="effective.has(p) ? '' : 'pal-muted'">{{ p }} <span class="pal-visually-hidden">{{ effective.has(p) ? 'granted' : 'not granted' }}</span></span>
                </li>
              </ul>
            </details>
          </div>
        </div>
      </section>
    </div>

    <q-dialog
      v-model="creating"
      aria-labelledby="create-heading"
    >
      <q-card class="pal-dialog-card">
        <form
          novalidate
          @submit.prevent="createUser"
        >
          <q-card-section>
            <h2
              id="create-heading"
              class="text-h6 q-my-none"
            >
              New local user
            </h2>
            <p class="pal-muted q-mb-none">
              They sign in with a username and a temporary password you give them, then choose their own.
            </p>
          </q-card-section>
          <q-card-section class="q-gutter-y-md">
            <q-banner
              v-if="createErrors.form"
              class="bg-negative text-white"
              rounded
              role="alert"
            >
              {{ createErrors.form }}
            </q-banner>
            <q-input
              v-model="newUser.displayName"
              autofocus
              outlined
              label="Full name"
              :error="createErrors.displayName !== undefined"
              :error-message="createErrors.displayName"
            />
            <q-input
              v-model="newUser.username"
              outlined
              label="Username"
              autocapitalize="none"
              hint="Suggested from the name — lowercase letters, digits, dots, hyphens or underscores."
              :error="createErrors.username !== undefined"
              :error-message="createErrors.username"
              @update:model-value="usernameEdited = true"
            />
            <q-input
              v-model="newUser.email"
              outlined
              type="email"
              label="Email (optional)"
              :error="createErrors.email !== undefined"
              :error-message="createErrors.email"
            />
            <fieldset class="pal-plain-fieldset q-pa-none q-ma-none">
              <legend class="text-weight-medium">
                Roles (everyone is a Reader)
              </legend>
              <q-checkbox
                v-for="role in createRoles"
                :key="role.value"
                v-model="newUser.roles"
                :val="role.value"
                :label="role.value === 'OWNER' ? `${roleLabel(role.value)} (superuser — full access)` : roleLabel(role.value)"
              />
            </fieldset>
          </q-card-section>
          <q-card-actions align="right">
            <q-btn
              v-close-popup
              flat
              no-caps
              label="Cancel"
            />
            <q-btn
              type="submit"
              color="primary"
              unelevated
              no-caps
              label="Create user"
              :loading="saving"
            />
          </q-card-actions>
        </form>
      </q-card>
    </q-dialog>

    <q-dialog
      :model-value="tempPassword !== null"
      persistent
      aria-labelledby="temp-password-heading"
      @update:model-value="(open: boolean) => { if (!open) tempPassword = null }"
    >
      <q-card class="pal-dialog-card">
        <q-card-section>
          <h2
            id="temp-password-heading"
            class="text-h6 q-my-none"
          >
            Temporary password
          </h2>
          <p class="pal-muted q-mb-none">
            Give this to {{ tempPasswordName }} through a secure channel. It is shown only once, and they must change it when they sign in.
          </p>
          <p
            v-if="tempNote"
            class="q-mt-sm q-mb-none"
            role="status"
          >
            {{ tempNote }}
          </p>
        </q-card-section>
        <q-card-section>
          <div class="pal-temp-password row items-center justify-between q-gutter-sm">
            <code class="pal-temp-password-value">{{ tempPassword }}</code>
            <q-btn
              outline
              no-caps
              icon="content_copy"
              label="Copy"
              @click="copyTempPassword"
            />
          </div>
        </q-card-section>
        <q-card-actions align="right">
          <q-btn
            flat
            no-caps
            label="Done"
            @click="tempPassword = null"
          />
        </q-card-actions>
      </q-card>
    </q-dialog>
  </div>
</template>

<style scoped>
.pal-temp-password {
  padding: var(--pal-space-3);
  background: var(--pal-surface-sunken);
  border: 1px solid var(--pal-border);
  border-radius: var(--pal-radius-sm);
}
.pal-temp-password-value {
  font-size: 1.1rem;
  letter-spacing: 0.04em;
  word-break: break-all;
  color: var(--pal-text);
}
</style>
