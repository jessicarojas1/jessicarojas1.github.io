<script setup lang="ts">
import { computed } from 'vue'
import qrcode from 'qrcode-generator'

/**
 * A QR code drawn as one SVG path (no HTML injection, no canvas): dark modules on a light
 * background in both themes, because scanners need that contrast. A 4-module quiet zone
 * surrounds it, as the QR standard requires.
 */
const props = withDefaults(defineProps<{ value: string; label: string; size?: number }>(), { size: 200 })

const QUIET = 4
const code = computed(() => {
  const qr = qrcode(0, 'M')
  qr.addData(props.value)
  qr.make()
  const count = qr.getModuleCount()
  let d = ''
  for (let row = 0; row < count; row++) {
    for (let col = 0; col < count; col++) {
      if (qr.isDark(row, col)) d += `M${col + QUIET} ${row + QUIET}h1v1h-1z`
    }
  }
  return { d, extent: count + QUIET * 2 }
})
</script>

<template>
  <svg
    class="pal-qr"
    :width="size"
    :height="size"
    :viewBox="`0 0 ${code.extent} ${code.extent}`"
    role="img"
    :aria-label="label"
    shape-rendering="crispEdges"
  >
    <rect
      class="pal-qr-bg"
      :width="code.extent"
      :height="code.extent"
    />
    <path
      class="pal-qr-fg"
      :d="code.d"
    />
  </svg>
</template>
