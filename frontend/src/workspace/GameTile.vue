<script setup>
import Icon from './Icon.vue'
defineProps({ game: { type: Object, required: true }, byline: Boolean, count: Boolean, eager: Boolean })
</script>

<template>
  <article class="game-tile">
    <a class="game-tile-cover" :href="'/feed?game=' + encodeURIComponent(game.slug)" :aria-label="game.title">
      <img :src="game.cover_url" alt="" :loading="eager ? 'eager' : 'lazy'" />
      <span v-if="count" class="tile-count" :aria-label="game.like_count + ' 次点赞'">
        <Icon name="heart" />{{ game.like_count }}
      </span>
      <span class="tile-title">{{ game.title }}</span>
    </a>
    <a v-if="byline" class="tile-author" :href="'/profile?author=' + encodeURIComponent(game.author)">
      <span class="tile-avatar" aria-hidden="true">{{ game.author?.slice(0, 1) }}</span>{{ game.author }}
    </a>
  </article>
</template>
