<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import ChatPanel from "../components/ChatPanel.vue";
import ChunkPreview from "../components/ChunkPreview.vue";
import RetrievalDebug from "../components/RetrievalDebug.vue";
import { getProject, type ProjectDetail } from "../api/client";

const route = useRoute();
const router = useRouter();

const TABS = [
  { key: "files", label: "文件状态" },
  { key: "preview", label: "切分预览" },
  { key: "chat", label: "聊天问答" },
  { key: "debug", label: "检索调试" },
] as const;

type TabKey = (typeof TABS)[number]["key"];

const project = ref<ProjectDetail | null>(null);
const isLoading = ref(false);
const errorMessage = ref("");
const activeTab = ref<TabKey>("preview");
const selectedPreviewObjectId = ref<number | null>(null);
let projectRequestId = 0;

const projectId = computed(() => String(route.params.projectId ?? ""));

function formatDate(value: string) {
  return new Date(value).toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function isTabKey(value: unknown): value is TabKey {
  return typeof value === "string" && TABS.some((tab) => tab.key === value);
}

function syncTabFromQuery() {
  activeTab.value = isTabKey(route.query.tab) ? route.query.tab : "preview";
}

async function loadProject() {
  if (!projectId.value) {
    return;
  }

  const requestId = ++projectRequestId;
  isLoading.value = true;
  errorMessage.value = "";

  try {
    const response = await getProject(projectId.value);
    if (requestId !== projectRequestId) {
      return;
    }

    project.value = response;
  } catch (error) {
    if (requestId !== projectRequestId) {
      return;
    }

    errorMessage.value =
      error instanceof Error ? error.message : "Failed to load project.";
  } finally {
    if (requestId === projectRequestId) {
      isLoading.value = false;
    }
  }
}

function setTab(tab: TabKey) {
  activeTab.value = tab;
  const nextQuery = { ...route.query };
  if (tab === "preview") {
    delete nextQuery.tab;
  } else {
    nextQuery.tab = tab;
  }
  void router.replace({ query: nextQuery });
}

function openPreviewObject(objectId: number) {
  selectedPreviewObjectId.value = objectId;
  setTab("preview");
}

onMounted(() => {
  syncTabFromQuery();
  void loadProject();
});

watch(
  () => route.query.tab,
  () => {
    syncTabFromQuery();
  },
);

watch(
  () => projectId.value,
  () => {
    selectedPreviewObjectId.value = null;
    void loadProject();
  },
);
</script>

<template>
  <main class="project-detail-page">
    <header class="page-header project-header">
      <div>
        <p class="eyebrow">Planning RAG</p>
        <h1>{{ project?.name ?? "Project detail" }}</h1>
      </div>
      <dl v-if="project" class="project-summary-grid">
        <div>
          <dt>状态</dt>
          <dd>{{ project.status }}</dd>
        </div>
        <div>
          <dt>文件数</dt>
          <dd>{{ project.file_count }}</dd>
        </div>
        <div>
          <dt>更新时间</dt>
          <dd>{{ formatDate(project.updated_at) }}</dd>
        </div>
      </dl>
    </header>

    <section class="tab-strip" aria-label="Project detail tabs">
      <button
        v-for="tab in TABS"
        :key="tab.key"
        :class="['tab-button', { active: activeTab === tab.key }]"
        type="button"
        @click="setTab(tab.key)"
      >
        {{ tab.label }}
      </button>
    </section>

    <section v-if="isLoading" class="panel">
      <p class="muted-copy">正在加载项目...</p>
    </section>
    <section v-else-if="errorMessage" class="panel">
      <p class="error-message">{{ errorMessage }}</p>
    </section>
    <template v-else-if="project">
      <section v-show="activeTab === 'files'" class="panel">
        <div class="panel-heading">
          <div>
            <h2>文件状态</h2>
            <p>查看项目内文件的处理进度和页数。</p>
          </div>
        </div>

        <div class="table-wrap">
          <table class="projects-table">
            <thead>
              <tr>
                <th>文件名</th>
                <th>类型</th>
                <th>页数</th>
                <th>状态</th>
                <th>创建时间</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="file in project.files" :key="file.id">
                <td>{{ file.filename }}</td>
                <td>{{ file.file_type }}</td>
                <td>{{ file.page_count ?? "-" }}</td>
                <td>{{ file.status }}</td>
                <td>{{ formatDate(file.created_at) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <ChunkPreview
        v-if="activeTab === 'preview'"
        :files="project.files"
        :project-id="projectId"
        :selected-object-id="selectedPreviewObjectId"
      />

      <ChatPanel
        v-show="activeTab === 'chat'"
        :project-id="projectId"
        @open-source="openPreviewObject"
      />

      <RetrievalDebug v-if="activeTab === 'debug'" :project-id="projectId" />
    </template>
  </main>
</template>
