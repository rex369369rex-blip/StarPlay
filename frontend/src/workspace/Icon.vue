<script setup>
defineProps({ name: { type: String, required: true } })
const paths = {
  home: 'M3 10 12 3l9 7v9a2 2 0 0 1-2 2h-4v-6a3 3 0 0 0-6 0v6H5a2 2 0 0 1-2-2z',
  search: 'M21 21l-5-5m2-5a7 7 0 1 1-14 0 7 7 0 0 1 14 0Z',
  create: 'M6 3h12a3 3 0 0 1 3 3v12a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3V6a3 3 0 0 1 3-3Zm6 5v8m-4-4h8',
  user: 'M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM5 21a7 7 0 0 1 14 0',
  login: 'M11 4H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h6m-2-8h12m-8-4-4 4 4 4',
  download: 'M7 2h10a3 3 0 0 1 3 3v14a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3V5a3 3 0 0 1 3-3Zm5 5v9m-4-4 4 4 4-4',
  more: 'M5 5h.01M12 5h.01M19 5h.01M5 12h.01M12 12h.01M19 12h.01M5 19h.01M12 19h.01M19 19h.01',
  back: 'm14 5-7 7 7 7',
  up: 'm4 15 8-8 8 8',
  down: 'm4 9 8 8 8-8',
  send: 'M12 20V4m-6 6 6-6 6 6',
  close: 'm6 6 12 12M18 6 6 18',
  heart: 'M20.5 5.5a5 5 0 0 0-8.5 1 5 5 0 0 0-8.5-1c-4 4 0 10 8.5 15 8.5-5 12.5-11 8.5-15Z',
  share: 'M22 2 2 10l8 4 4 8L22 2ZM10 14l7-7',
  comment: 'M21 11a9 9 0 0 1-9 9 10 10 0 0 1-4-.9L3 21l1.8-5A9 9 0 1 1 21 11Z',
  trophy: 'M7 3h10v7a5 5 0 0 1-10 0V3Zm0 2H3v2a4 4 0 0 0 4 4m10-6h4v2a4 4 0 0 1-4 4m-5 4v6m-4 0h8',
  bookmark: 'M6 21V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16l-6-4z',
  plug: 'M8 3v5m8-5v5M6 8h12v3a6 6 0 0 1-12 0Zm6 9v4',
  earn: 'M17 6c-6-5-13 3-5 6s1 11-5 6m5-16v20',
  book: 'M12 5c-3-3-7-3-10-2v16c4-1 7 0 10 2 3-2 6-3 10-2V3c-3-1-7-1-10 2Zm0 0v16',
}
</script>

<template>
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"
    stroke-linejoin="round" class="ui-icon" aria-hidden="true">
    <path v-if="name === 'play'" d="M6 3a1 1 0 0 1 1.5-.9l14 9a1 1 0 0 1 0 1.8l-14 9A1 1 0 0 1 6 21Z" fill="currentColor" stroke="none" />
    <template v-else-if="name === 'star'">
      <path d="M10.4 2.7a1.8 1.8 0 0 1 3.2 0l2.6 4.8 5.4 1a1.8 1.8 0 0 1 1 3l-3.8 4 .7 5.4a1.8 1.8 0 0 1-2.6 1.8l-4.9-2.3-4.9 2.3a1.8 1.8 0 0 1-2.6-1.8l.7-5.4-3.8-4a1.8 1.8 0 0 1 1-3l5.4-1Z" />
      <circle cx="7.2" cy="11.6" r="1.15" fill="currentColor" stroke="none" />
      <path d="M10.8 12c.2 1.7 2.7 1.7 2.9 0m2.1-.2q.6-.9 1.7-.3" stroke-width=".6" />
    </template>
    <path v-else :d="paths[name]" :stroke-width="name === 'more' ? 3.5 : undefined" />
  </svg>
</template>
