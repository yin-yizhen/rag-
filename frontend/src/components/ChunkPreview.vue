<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import {
  getObject,
  listObjects,
  type FileSummary,
  type ListObjectsFilters,
  type ObjectDetail,
  type ObjectSummary,
} from "../api/client";

const props = defineProps<{
  projectId: string;
  files: FileSummary[];
  selectedObjectId?: number | null;
}>();

const isLoading = ref(false);
const isDetailLoading = ref(false);
const errorMessage = ref("");
const detailErrorMessage = ref("");
const objects = ref<ObjectSummary[]>([]);
const selectedObject = ref<ObjectDetail | null>(null);
const activeObjectId = ref<number | null>(null);
let listRequestId = 0;
let detailRequestId = 0;
const filters = ref({
  objectType: "",
  fileId: "",
  page: "",
});

const objectTypes = computed(() => {
  return Array.from(new Set(objects.value.map((item) => item.object_type))).sort();
});

const metadataText = computed(() => {
  return selectedObject.value
    ? JSON.stringify(selectedObject.value.metadata, null, 2)
    : "";
});
const displayTable = computed(() => {
  if (!selectedObject.value) {
    return null;
  }
  return parseMarkdownTable(selectedObject.value.display_text);
});

function clearSelection() {
  detailRequestId += 1;
  activeObjectId.value = null;
  selectedObject.value = null;
  detailErrorMessage.value = "";
  isDetailLoading.value = false;
}

function formatPageRange(pageStart: number | null, pageEnd: number | null) {
  if (pageStart == null && pageEnd == null) {
    return "No page";
  }
  if (pageStart != null && pageEnd != null && pageStart !== pageEnd) {
    return `p. ${pageStart}-${pageEnd}`;
  }
  return `p. ${pageStart ?? pageEnd}`;
}

function headingLabel(headingPath: string[]) {
  return headingPath.length > 0 ? headingPath.join(" / ") : "No heading";
}

function parseMarkdownTable(text: string) {
  const lines = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.startsWith("|") && line.endsWith("|"));
  if (lines.length < 2 || !isSeparatorRow(lines[1])) {
    return null;
  }

  const rows = [lines[0], ...lines.slice(2)]
    .map(splitMarkdownRow)
    .filter((row) => row.length > 0);
  if (rows.length === 0) {
    return null;
  }

  return {
    header: rows[0],
    body: rows.slice(1),
  };
}

function isSeparatorRow(line: string) {
  return splitMarkdownRow(line).every((cell) => /^:?-{3,}:?$/.test(cell.trim()));
}

function splitMarkdownRow(line: string) {
  const content = line.replace(/^\|/, "").replace(/\|$/, "");
  const cells: string[] = [];
  let current = "";
  let escaping = false;
  for (const char of content) {
    if (escaping) {
      current += char;
      escaping = false;
      continue;
    }
    if (char === "\\") {
      escaping = true;
      continue;
    }
    if (char === "|") {
      cells.push(formatMarkdownCell(current));
      current = "";
      continue;
    }
    current += char;
  }
  cells.push(formatMarkdownCell(current));
  return cells;
}

function formatMarkdownCell(cell: string) {
  return cell.trim().replace(/<br\s*\/?>/gi, "\n");
}

function currentFilters(): ListObjectsFilters {
  return {
    object_type: filters.value.objectType || undefined,
    file_id: filters.value.fileId ? Number(filters.value.fileId) : undefined,
    page: filters.value.page ? Number(filters.value.page) : undefined,
  };
}

async function loadObjects() {
  const requestId = ++listRequestId;
  isLoading.value = true;
  errorMessage.value = "";

  try {
    const items = await listObjects(props.projectId, currentFilters());
    if (requestId !== listRequestId) {
      return;
    }

    objects.value = items;

    if (
      activeObjectId.value !== null &&
      !items.some((item) => item.id === activeObjectId.value)
    ) {
      clearSelection();
    }
  } catch (error) {
    if (requestId !== listRequestId) {
      return;
    }

    errorMessage.value =
      error instanceof Error ? error.message : "Failed to load objects.";
  } finally {
    if (requestId === listRequestId) {
      isLoading.value = false;
    }
  }
}

async function selectObject(objectId: number) {
  const requestId = ++detailRequestId;
  activeObjectId.value = objectId;
  selectedObject.value = null;
  detailErrorMessage.value = "";
  isDetailLoading.value = true;

  try {
    const detail = await getObject(objectId);
    if (requestId !== detailRequestId) {
      return;
    }

    selectedObject.value = detail;
  } catch (error) {
    if (requestId !== detailRequestId) {
      return;
    }

    detailErrorMessage.value =
      error instanceof Error ? error.message : "Failed to load object detail.";
  } finally {
    if (requestId === detailRequestId) {
      isDetailLoading.value = false;
    }
  }
}

onMounted(() => {
  void loadObjects();
  if (typeof props.selectedObjectId === "number") {
    void selectObject(props.selectedObjectId);
  }
});

watch(
  () => props.projectId,
  () => {
    clearSelection();
    void loadObjects();
  },
);

watch(
  filters,
  () => {
    void loadObjects();
  },
  { deep: true },
);

watch(
  () => props.selectedObjectId,
  (nextObjectId) => {
    if (typeof nextObjectId !== "number" || nextObjectId === activeObjectId.value) {
      return;
    }
    void selectObject(nextObjectId);
  },
);
</script>

<template>
  <section class="preview-layout">
    <aside class="panel preview-sidebar">
      <div class="panel-heading preview-heading">
        <div>
          <h2>切分预览</h2>
          <p>按对象类型、文件和页码查看切分结果。</p>
        </div>
      </div>

      <div class="preview-filters">
        <label class="field-group">
          <span>对象类型</span>
          <select
            v-model="filters.objectType"
            data-test="object-type-filter"
            class="text-input"
          >
            <option value="">全部对象</option>
            <option v-for="typeName in objectTypes" :key="typeName" :value="typeName">
              {{ typeName }}
            </option>
          </select>
        </label>

        <label class="field-group">
          <span>文件</span>
          <select v-model="filters.fileId" data-test="file-filter" class="text-input">
            <option value="">全部文件</option>
            <option v-for="file in files" :key="file.id" :value="String(file.id)">
              {{ file.filename }}
            </option>
          </select>
        </label>

        <label class="field-group">
          <span>页码</span>
          <input
            v-model="filters.page"
            data-test="page-filter"
            class="text-input"
            inputmode="numeric"
            min="1"
            placeholder="例如 5"
            type="number"
          />
        </label>
      </div>

      <p v-if="errorMessage" class="error-message">{{ errorMessage }}</p>

      <div class="preview-list" aria-live="polite">
        <p v-if="isLoading" class="muted-copy">正在加载对象列表...</p>
        <p v-else-if="objects.length === 0" class="muted-copy">暂无对象。</p>
        <button
          v-for="item in objects"
          :key="item.id"
          :data-test="`object-row-${item.id}`"
          :class="['preview-list-item', { active: item.id === activeObjectId }]"
          type="button"
          @click="selectObject(item.id)"
        >
          <div class="preview-list-topline">
            <strong>#{{ item.id }}</strong>
            <span class="object-type-pill">{{ item.object_type }}</span>
          </div>
          <div class="preview-list-meta">
            <span>{{ formatPageRange(item.page_start, item.page_end) }}</span>
            <span>{{ files.find((file) => file.id === item.file_id)?.filename ?? `file #${item.file_id}` }}</span>
          </div>
          <p class="preview-list-heading">{{ headingLabel(item.heading_path) }}</p>
          <p v-if="item.target_object_id !== null" class="preview-list-link">
            target #{{ item.target_object_id }}
          </p>
        </button>
      </div>
    </aside>

    <section class="panel preview-detail">
      <div class="panel-heading preview-heading">
        <div>
          <h2>对象详情</h2>
          <p>查看展示文本、向量文本和关联对象。</p>
        </div>
      </div>

      <p v-if="detailErrorMessage" class="error-message">{{ detailErrorMessage }}</p>
      <p v-else-if="isDetailLoading" class="muted-copy">正在加载对象详情...</p>
      <p v-else-if="!selectedObject" class="muted-copy">从左侧选择一个对象查看详情。</p>
      <div v-else class="detail-stack">
        <div class="detail-header">
          <div>
            <h3>#{{ selectedObject.id }} {{ selectedObject.object_type }}</h3>
            <p class="muted-copy">
              {{ formatPageRange(selectedObject.page_start, selectedObject.page_end) }}
            </p>
          </div>
          <p class="detail-heading">{{ headingLabel(selectedObject.heading_path) }}</p>
        </div>

        <div class="detail-links">
          <button
            v-if="selectedObject.parent_id !== null"
            data-test="detail-parent-link"
            class="link-button detail-link-button"
            type="button"
            @click="selectObject(selectedObject.parent_id)"
          >
            父对象 #{{ selectedObject.parent_id }}
          </button>
          <button
            v-if="selectedObject.target_object_id !== null"
            data-test="detail-target-link"
            class="link-button detail-link-button"
            type="button"
            @click="selectObject(selectedObject.target_object_id)"
          >
            目标对象 #{{ selectedObject.target_object_id }}
          </button>
        </div>

        <div>
          <label class="detail-label">display_text</label>
          <div
            v-if="displayTable"
            data-test="detail-display-table"
            class="detail-table-wrap"
          >
            <table class="detail-table">
              <thead>
                <tr>
                  <th v-for="(cell, index) in displayTable.header" :key="index">
                    {{ cell }}
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(row, rowIndex) in displayTable.body" :key="rowIndex">
                  <td v-for="(cell, cellIndex) in row" :key="cellIndex">
                    {{ cell }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <pre
            v-else
            data-test="detail-display-text"
            class="code-panel"
          >{{ selectedObject.display_text }}</pre>
        </div>

        <div>
          <label class="detail-label">embedding_text</label>
          <pre
            data-test="detail-embedding-text"
            class="code-panel"
          >{{ selectedObject.embedding_text }}</pre>
        </div>

        <div>
          <label class="detail-label">metadata</label>
          <pre data-test="detail-metadata" class="json-panel">{{ metadataText }}</pre>
        </div>
      </div>
    </section>
  </section>
</template>
