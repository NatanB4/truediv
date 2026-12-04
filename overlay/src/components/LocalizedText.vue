<script setup>
defineProps({ message: { type: String, required: true } });
</script>

<template>
  <template v-for="(part, index) in message.split(/(\{\w+\})/g)" :key="index">
    <slot v-if="index % 2 && $slots[part.slice(1, -1)]" :name="part.slice(1, -1)" />
    <template v-else>{{ part }}</template>
  </template>
</template>
