<script setup lang="ts">
import AssistantWorkspace from '../components/AssistantWorkspace.vue'
</script>

<template>
  <AssistantWorkspace mode="page" @close="$router.push('/')" />
</template>
