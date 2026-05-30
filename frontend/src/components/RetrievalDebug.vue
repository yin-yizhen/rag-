<script setup lang="ts">
import { computed, ref } from "vue";
import { debugRetrieve, type DebugRetrieveResponse } from "../api/client";

const props = defineProps<{
  projectId: string;
}>();

const question = ref("");
const isLoading = ref(false);
const errorMessage = ref("");
const result = ref<DebugRetrieveResponse | null>(null);
let debugRequestId = 0;

const rawHits = computed(() => {
  const hits = result.value?.retrieval_trace?.raw_hits;
  return Array.isArray(hits) ? hits : [];
});

const groupedResults = computed(() => {
  const groups = result.value?.retrieval_trace?.grouped_results;
  return Array.isArray(groups) ? groups : [];
});

function asJson(value: unknown) {
  return JSON.stringify(value, null, 2);
}

async function runDebug() {
  if (!question.value.trim()) {
    return;
  }

  const requestId = ++debugRequestId;
  isLoading.value = true;
  errorMessage.value = "";
  result.value = null;

  try {
    const response = await debugRetrieve(props.projectId, question.value.trim());
    if (requestId !== debugRequestId) {
      return;
    }

    result.value = response;
  } catch (error) {
    if (requestId !== debugRequestId) {
      return;
    }

    result.value = null;
    errorMessage.value =
      error instanceof Error ? error.message : "Failed to run retrieval debug.";
  } finally {
    if (requestId === debugRequestId) {
      isLoading.value = false;
    }
  }
}
</script>

<template>
  <section class="retrieval-debug">
    <div class="panel">
      <div class="panel-heading">
        <div>
          <h2>检索调试</h2>
          <p>查看原始命中、分组结果和最终上下文。</p>
        </div>
      </div>

      <div class="debug-form">
        <label class="field-group field-grow">
          <span>问题</span>
          <textarea
            v-model="question"
            class="text-input text-area"
            placeholder="输入一个问题以查看检索过程"
            rows="3"
          />
        </label>
        <button
          class="primary-button"
          :disabled="isLoading || !question.trim()"
          type="button"
          @click="runDebug"
        >
          {{ isLoading ? "调试中..." : "开始调试" }}
        </button>
      </div>

      <p v-if="errorMessage" class="error-message">{{ errorMessage }}</p>
      <p v-else-if="!result" class="muted-copy">提交问题后在这里显示检索过程。</p>
    </div>

    <div v-if="result" class="debug-sections">
      <section class="panel debug-card">
        <div class="panel-heading">
          <div>
            <h3>Raw top-k hits</h3>
            <p>{{ rawHits.length }} items</p>
          </div>
        </div>
        <pre class="json-panel">{{ asJson(rawHits) }}</pre>
      </section>

      <section class="panel debug-card">
        <div class="panel-heading">
          <div>
            <h3>Grouped results</h3>
            <p>{{ groupedResults.length }} groups</p>
          </div>
        </div>
        <pre class="json-panel">{{ asJson(groupedResults) }}</pre>
      </section>

      <section class="panel debug-card">
        <div class="panel-heading">
          <div>
            <h3>Final contexts</h3>
            <p>{{ result.contexts.length }} items</p>
          </div>
        </div>
        <pre class="json-panel">{{ asJson(result.contexts) }}</pre>
      </section>

      <section class="panel debug-card">
        <div class="panel-heading">
          <div>
            <h3>Sources</h3>
            <p>{{ result.sources.length }} items</p>
          </div>
        </div>
        <pre class="json-panel">{{ asJson(result.sources) }}</pre>
      </section>
    </div>
  </section>
</template>
