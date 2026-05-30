import { computed, ref } from "vue";
import { defineStore } from "pinia";
import {
  deleteProject,
  listProjects,
  uploadProject,
  type ProjectDetail,
  type ProjectSummary,
} from "../api/client";

const POLLABLE_STATUSES = new Set(["pending"]);
const POLL_INTERVAL_MS = 5000;

function toSummary(project: ProjectDetail): ProjectSummary {
  return {
    id: project.id,
    name: project.name,
    status: project.status,
    file_count: project.file_count,
    created_at: project.created_at,
    updated_at: project.updated_at,
  };
}

export const useProjectsStore = defineStore("projects", () => {
  const projects = ref<ProjectSummary[]>([]);
  const selectedFiles = ref<File[]>([]);
  const isLoading = ref(false);
  const isDeleting = ref(false);
  const isUploading = ref(false);
  const errorMessage = ref("");
  const hasSelection = computed(() => selectedFiles.value.length > 0);
  let pollHandle: ReturnType<typeof setTimeout> | null = null;

  function clearPoll() {
    if (pollHandle !== null) {
      clearTimeout(pollHandle);
      pollHandle = null;
    }
  }

  function needsPolling(items: ProjectSummary[]) {
    return items.some((project) => POLLABLE_STATUSES.has(project.status));
  }

  function schedulePoll() {
    clearPoll();
    pollHandle = setTimeout(async () => {
      await fetchProjects();
    }, POLL_INTERVAL_MS);
  }

  async function fetchProjects() {
    isLoading.value = true;
    errorMessage.value = "";

    try {
      const items = await listProjects();
      projects.value = items;
      if (needsPolling(items)) {
        schedulePoll();
      } else {
        clearPoll();
      }
    } catch (error) {
      errorMessage.value =
        error instanceof Error ? error.message : "Failed to load projects.";
      clearPoll();
    } finally {
      isLoading.value = false;
    }
  }

  function setSelectedFiles(files: FileList | File[] | null) {
    selectedFiles.value = files ? Array.from(files) : [];
  }

  async function uploadSelectedFiles() {
    if (!hasSelection.value) {
      return;
    }

    isUploading.value = true;
    errorMessage.value = "";

    try {
      const project = await uploadProject(selectedFiles.value);
      const summary = toSummary(project);
      projects.value = [summary, ...projects.value.filter((item) => item.id !== summary.id)];
      selectedFiles.value = [];
      if (POLLABLE_STATUSES.has(summary.status)) {
        schedulePoll();
      }
      return project;
    } catch (error) {
      errorMessage.value =
        error instanceof Error ? error.message : "Failed to upload files.";
    } finally {
      isUploading.value = false;
    }
  }

  async function deleteProjects(projectIds: number[]) {
    if (projectIds.length === 0 || isDeleting.value) {
      return;
    }

    isDeleting.value = true;
    errorMessage.value = "";

    try {
      for (const projectId of projectIds) {
        await deleteProject(projectId);
      }
      const deletedIds = new Set(projectIds);
      projects.value = projects.value.filter((project) => !deletedIds.has(project.id));
    } catch (error) {
      errorMessage.value =
        error instanceof Error ? error.message : "Failed to delete projects.";
      await fetchProjects();
    } finally {
      isDeleting.value = false;
    }
  }

  return {
    errorMessage,
    hasSelection,
    isLoading,
    isDeleting,
    isUploading,
    projects,
    selectedFiles,
    clearPoll,
    fetchProjects,
    deleteProjects,
    setSelectedFiles,
    uploadSelectedFiles,
  };
});
