<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { useProjectsStore } from "../stores/projects";

const router = useRouter();
const projectsStore = useProjectsStore();
const fileInput = ref<HTMLInputElement | null>(null);
const selectedProjectIds = ref<number[]>([]);
const allProjectsSelected = computed(() => {
  return (
    projectsStore.projects.length > 0 &&
    projectsStore.projects.every((project) =>
      selectedProjectIds.value.includes(project.id),
    )
  );
});

function formatDate(value: string) {
  return new Date(value).toLocaleString("zh-CN", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function onFileChange(event: Event) {
  const target = event.target as HTMLInputElement;
  projectsStore.setSelectedFiles(target.files);
  target.value = "";
}

async function onUpload() {
  await projectsStore.uploadSelectedFiles();
  if (fileInput.value) {
    fileInput.value.value = "";
  }
}

async function openProject(projectId: number) {
  await router.push({
    name: "project-detail",
    params: { projectId: String(projectId) },
  });
}

function isProjectSelected(projectId: number) {
  return selectedProjectIds.value.includes(projectId);
}

function toggleProjectSelection(projectId: number, checked: boolean) {
  if (checked) {
    selectedProjectIds.value = Array.from(
      new Set([...selectedProjectIds.value, projectId]),
    );
    return;
  }
  selectedProjectIds.value = selectedProjectIds.value.filter((id) => id !== projectId);
}

function toggleAllProjects(checked: boolean) {
  selectedProjectIds.value = checked
    ? projectsStore.projects.map((project) => project.id)
    : [];
}

async function deleteSelectedProjects() {
  if (selectedProjectIds.value.length === 0) {
    return;
  }
  const count = selectedProjectIds.value.length;
  const confirmed = window.confirm(
    `Delete ${count} selected project(s)? This also removes local files and vectors.`,
  );
  if (!confirmed) {
    return;
  }
  const ids = [...selectedProjectIds.value];
  await projectsStore.deleteProjects(ids);
  selectedProjectIds.value = selectedProjectIds.value.filter((id) =>
    projectsStore.projects.some((project) => project.id === id),
  );
}

onMounted(() => {
  void projectsStore.fetchProjects();
});

onBeforeUnmount(() => {
  projectsStore.clearPoll();
});
</script>

<template>
  <main class="projects-page">
    <header class="page-header">
      <div>
        <p class="eyebrow">Planning RAG</p>
        <h1>Projects</h1>
      </div>
    </header>

    <section class="panel upload-panel">
      <div class="panel-heading">
        <h2>Upload project files</h2>
        <p>Add one project package to start parsing and indexing.</p>
      </div>
      <div class="upload-controls">
        <label class="file-picker" for="project-files">
          <span>Select files</span>
          <input
            id="project-files"
            ref="fileInput"
            data-test="file-input"
            multiple
            type="file"
            @change="onFileChange"
          />
        </label>
        <button
          data-test="upload-button"
          class="primary-button"
          :disabled="!projectsStore.hasSelection || projectsStore.isUploading"
          type="button"
          @click="onUpload"
        >
          {{ projectsStore.isUploading ? "Uploading..." : "Upload" }}
        </button>
      </div>
      <p v-if="projectsStore.selectedFiles.length" class="selection-summary">
        {{ projectsStore.selectedFiles.length }} file(s) selected
      </p>
      <p v-if="projectsStore.errorMessage" class="error-message">
        {{ projectsStore.errorMessage }}
      </p>
    </section>

    <section class="panel">
      <div class="panel-heading">
        <h2>Project queue</h2>
        <div class="project-queue-actions">
          <p>Track upload intake and processing state.</p>
          <button
            data-test="delete-selected"
            class="danger-button"
            :disabled="selectedProjectIds.length === 0 || projectsStore.isDeleting"
            type="button"
            @click="deleteSelectedProjects"
          >
            {{ projectsStore.isDeleting ? "Deleting..." : "Delete selected" }}
          </button>
        </div>
      </div>
      <div class="table-wrap">
        <table class="projects-table">
          <thead>
            <tr>
              <th>
                <input
                  data-test="select-all-projects"
                  type="checkbox"
                  :checked="allProjectsSelected"
                  :disabled="projectsStore.projects.length === 0"
                  aria-label="Select all projects"
                  @change="toggleAllProjects(($event.target as HTMLInputElement).checked)"
                />
              </th>
              <th>Name</th>
              <th>Files</th>
              <th>Status</th>
              <th>Created</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="projectsStore.isLoading && projectsStore.projects.length === 0">
              <td colspan="5">Loading projects...</td>
            </tr>
            <tr v-else-if="projectsStore.projects.length === 0">
              <td colspan="5">No projects yet.</td>
            </tr>
            <tr
              v-for="project in projectsStore.projects"
              :key="project.id"
              data-test="project-row"
            >
              <td>
                <input
                  :data-test="`project-select-${project.id}`"
                  type="checkbox"
                  :checked="isProjectSelected(project.id)"
                  @change="toggleProjectSelection(project.id, ($event.target as HTMLInputElement).checked)"
                />
              </td>
              <td>
                <button
                  :data-test="`project-link-${project.id}`"
                  class="link-button"
                  type="button"
                  @click="openProject(project.id)"
                >
                  {{ project.name }}
                </button>
              </td>
              <td>{{ project.file_count }}</td>
              <td>{{ project.status }}</td>
              <td>{{ formatDate(project.created_at) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </main>
</template>
