<script setup lang="ts">
// The row under a pane's input box that holds its ComposerChip labels and
// small actions. Left-aligned: the stage's grid-size picker floats over a
// pane's bottom-right corner. Empty, it takes no room.
</script>

<template>
  <div class="composer-meta"><slot /></div>
</template>

<style scoped>
.composer-meta {
  flex: none;
  box-sizing: border-box;
  width: 100%;
  display: flex;
  align-items: center;
  gap: 6px;
  max-width: 880px;
  margin: 0 auto;
  padding: 0 16px 6px;
  min-width: 0;
}
.composer-meta:empty { display: none; }
</style>
