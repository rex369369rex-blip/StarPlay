<script setup>
import Icon from './Icon.vue'
defineProps({ game: { type: Object, required: true }, byline: Boolean, count: Boolean, eager: Boolean, heat: Boolean })
</script>

<template>
  <article class="game-tile">
    <a class="game-tile-cover" :href="'/feed?game=' + encodeURIComponent(game.slug)" :aria-label="game.title">
      <img :src="game.cover_url" alt="" :loading="eager ? 'eager' : 'lazy'" />
      <span v-if="heat" class="tile-count" :aria-label="'热度 ' + game.heat_score">
        <Icon name="trophy" />{{ game.heat_score }}
      </span>
      <span v-else-if="count" class="tile-count" :aria-label="game.play_count + ' 次游玩'">
        <Icon name="play" />{{ game.play_count }}
      </span>
      <span class="tile-title">{{ game.title }}</span>
    </a>
    <a v-if="byline" class="tile-author" :href="'/profile?author=' + encodeURIComponent(game.author)">
      <span class="tile-avatar" aria-hidden="true">{{ game.author?.slice(0, 1) }}</span>{{ game.author }}
    </a>
  </article>
</template>
