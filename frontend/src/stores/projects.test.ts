import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";

vi.mock("../api/client", () => ({
  deleteProject: vi.fn(),
  listProjects: vi.fn(),
  uploadProject: vi.fn(),
}));

import { deleteProject, listProjects, uploadProject } from "../api/client";
import { useProjectsStore } from "./projects";

const apiListProjects = vi.mocked(listProjects);
const apiUploadProject = vi.mocked(uploadProject);
const apiDeleteProject = vi.mocked(deleteProject);

async function flushPromises() {
  await Promise.resolve();
  await Promise.resolve();
}

describe("projects store", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    setActivePinia(createPinia());
    apiListProjects.mockReset();
    apiUploadProject.mockReset();
    apiDeleteProject.mockReset();
    apiDeleteProject.mockResolvedValue(undefined);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("polls again when a project remains pending and stops once ready", async () => {
    apiListProjects
      .mockResolvedValueOnce([
        {
          id: 3,
          name: "Gamma",
          status: "pending",
          file_count: 1,
          created_at: "2026-05-19T10:00:00Z",
          updated_at: "2026-05-19T10:00:00Z",
        },
      ])
      .mockResolvedValueOnce([
        {
          id: 3,
          name: "Gamma",
          status: "ready",
          file_count: 1,
          created_at: "2026-05-19T10:00:00Z",
          updated_at: "2026-05-19T10:05:00Z",
        },
      ]);

    const store = useProjectsStore();

    await store.fetchProjects();
    expect(apiListProjects).toHaveBeenCalledTimes(1);
    expect(store.projects[0]?.status).toBe("pending");

    await vi.advanceTimersByTimeAsync(5000);
    await flushPromises();

    expect(apiListProjects).toHaveBeenCalledTimes(2);
    expect(store.projects[0]?.status).toBe("ready");

    await vi.advanceTimersByTimeAsync(5000);
    await flushPromises();

    expect(apiListProjects).toHaveBeenCalledTimes(2);
  });

  it("captures list errors without rejecting callers", async () => {
    apiListProjects.mockRejectedValue(new Error("Load failed"));

    const store = useProjectsStore();

    await expect(store.fetchProjects()).resolves.toBeUndefined();
    expect(store.errorMessage).toBe("Load failed");
    expect(store.isLoading).toBe(false);
  });

  it("captures upload errors without rejecting callers", async () => {
    apiUploadProject.mockRejectedValue(new Error("Upload failed"));

    const store = useProjectsStore();
    store.setSelectedFiles([
      new File(["alpha"], "alpha.pdf", { type: "application/pdf" }),
    ]);

    await expect(store.uploadSelectedFiles()).resolves.toBeUndefined();
    expect(store.errorMessage).toBe("Upload failed");
    expect(store.isUploading).toBe(false);
    expect(store.selectedFiles).toHaveLength(1);
  });

  it("captures polling errors and stops rescheduling", async () => {
    apiListProjects
      .mockResolvedValueOnce([
        {
          id: 4,
          name: "Delta",
          status: "pending",
          file_count: 1,
          created_at: "2026-05-19T10:00:00Z",
          updated_at: "2026-05-19T10:00:00Z",
        },
      ])
      .mockRejectedValueOnce(new Error("Polling failed"));

    const store = useProjectsStore();

    await expect(store.fetchProjects()).resolves.toBeUndefined();
    await vi.advanceTimersByTimeAsync(5000);
    await flushPromises();

    expect(store.errorMessage).toBe("Polling failed");
    expect(apiListProjects).toHaveBeenCalledTimes(2);

    await vi.advanceTimersByTimeAsync(5000);
    await flushPromises();

    expect(apiListProjects).toHaveBeenCalledTimes(2);
  });

  it("deletes projects and removes them from state", async () => {
    const store = useProjectsStore();
    store.projects = [
      {
        id: 4,
        name: "Delta",
        status: "indexed",
        file_count: 1,
        created_at: "2026-05-19T10:00:00+08:00",
        updated_at: "2026-05-19T10:00:00+08:00",
      },
      {
        id: 5,
        name: "Echo",
        status: "failed",
        file_count: 1,
        created_at: "2026-05-19T11:00:00+08:00",
        updated_at: "2026-05-19T11:00:00+08:00",
      },
    ];

    await store.deleteProjects([5]);

    expect(apiDeleteProject).toHaveBeenCalledWith(5);
    expect(store.projects.map((project) => project.id)).toEqual([4]);
    expect(store.isDeleting).toBe(false);
  });
});
