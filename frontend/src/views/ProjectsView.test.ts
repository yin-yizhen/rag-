import { beforeEach, describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createRouter, createMemoryHistory } from "vue-router";
import { defineComponent } from "vue";
import ProjectsView from "./ProjectsView.vue";

vi.mock("../api/client", () => ({
  deleteProject: vi.fn(),
  listProjects: vi.fn(),
  uploadProject: vi.fn(),
}));

import { deleteProject, listProjects, uploadProject } from "../api/client";

const apiListProjects = vi.mocked(listProjects);
const apiUploadProject = vi.mocked(uploadProject);
const apiDeleteProject = vi.mocked(deleteProject);

async function flushPromises() {
  await Promise.resolve();
  await Promise.resolve();
}

function setInputFiles(input: HTMLInputElement, files: File[]) {
  Object.defineProperty(input, "files", {
    configurable: true,
    value: files,
  });
}

function buildRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", name: "projects", component: ProjectsView },
      {
        path: "/projects/:projectId",
        name: "project-detail",
        component: defineComponent({ template: "<div>detail</div>" }),
      },
    ],
  });
}

describe("ProjectsView", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    apiListProjects.mockReset();
    apiUploadProject.mockReset();
    apiDeleteProject.mockReset();
    apiDeleteProject.mockResolvedValue(undefined);
    vi.unstubAllGlobals();
  });

  it("enables upload after selecting files", async () => {
    apiListProjects.mockResolvedValue([]);
    const router = buildRouter();
    await router.push("/");
    await router.isReady();

    const wrapper = mount(ProjectsView, {
      global: {
        plugins: [createPinia(), router],
      },
    });

    await flushPromises();

    const uploadButton = wrapper.get('[data-test="upload-button"]');
    expect((uploadButton.element as HTMLButtonElement).disabled).toBe(true);

    const fileInput = wrapper.get('[data-test="file-input"]');
    const file = new File(["alpha"], "alpha.pdf", { type: "application/pdf" });
    setInputFiles(fileInput.element as HTMLInputElement, [file]);
    await fileInput.trigger("change");

    expect((uploadButton.element as HTMLButtonElement).disabled).toBe(false);
  });

  it("calls POST upload and renders returned projects", async () => {
    apiListProjects.mockResolvedValue([]);
    apiUploadProject.mockResolvedValue({
      id: 11,
      name: "Alpha",
      status: "pending",
      file_count: 2,
      created_at: "2026-05-19T10:00:00Z",
      updated_at: "2026-05-19T10:00:00Z",
      files: [
        {
          id: 1,
          project_id: 11,
          filename: "alpha.pdf",
          file_type: "pdf",
          page_count: 4,
          status: "pending",
          error_message: null,
          created_at: "2026-05-19T10:00:00Z",
        },
        {
          id: 2,
          project_id: 11,
          filename: "beta.pdf",
          file_type: "pdf",
          page_count: 8,
          status: "pending",
          error_message: null,
          created_at: "2026-05-19T10:00:00Z",
        },
      ],
    });

    const router = buildRouter();
    await router.push("/");
    await router.isReady();

    const wrapper = mount(ProjectsView, {
      global: {
        plugins: [createPinia(), router],
      },
    });

    await flushPromises();

    const fileInput = wrapper.get('[data-test="file-input"]');
    const files = [
      new File(["alpha"], "alpha.pdf", { type: "application/pdf" }),
      new File(["beta"], "beta.pdf", { type: "application/pdf" }),
    ];
    setInputFiles(fileInput.element as HTMLInputElement, files);
    await fileInput.trigger("change");

    await wrapper.get('[data-test="upload-button"]').trigger("click");
    await flushPromises();

    expect(apiUploadProject).toHaveBeenCalledTimes(1);
    expect(apiUploadProject).toHaveBeenCalledWith(files);

    const rows = wrapper.findAll('[data-test="project-row"]');
    expect(rows).toHaveLength(1);
    expect(wrapper.text()).toContain("Alpha");
    expect(wrapper.text()).toContain("2");
    expect(wrapper.text()).toContain("pending");
  });

  it("clears the native file input after selection so the same file can be chosen again", async () => {
    apiListProjects.mockResolvedValue([]);
    const router = buildRouter();
    await router.push("/");
    await router.isReady();

    const wrapper = mount(ProjectsView, {
      global: {
        plugins: [createPinia(), router],
      },
    });

    await flushPromises();

    const fileInput = wrapper.get('[data-test="file-input"]');
    const inputElement = fileInput.element as HTMLInputElement;
    const file = new File(["alpha"], "alpha.pdf", { type: "application/pdf" });

    Object.defineProperty(inputElement, "value", {
      configurable: true,
      writable: true,
      value: "C:\\fakepath\\alpha.pdf",
    });
    setInputFiles(inputElement, [file]);

    await fileInput.trigger("change");

    expect(inputElement.value).toBe("");
    expect(wrapper.text()).toContain("1 file(s) selected");
  });

  it("navigates to the detail route when clicking a project", async () => {
    apiListProjects.mockResolvedValue([
      {
        id: 7,
        name: "Bravo",
        status: "ready",
        file_count: 1,
        created_at: "2026-05-18T09:30:00Z",
        updated_at: "2026-05-18T09:30:00Z",
      },
    ]);

    const router = buildRouter();
    const pushSpy = vi.spyOn(router, "push");
    await router.push("/");
    await router.isReady();

    const wrapper = mount(ProjectsView, {
      global: {
        plugins: [createPinia(), router],
      },
    });

    await flushPromises();

    await wrapper.get('[data-test="project-link-7"]').trigger("click");
    await flushPromises();

    expect(pushSpy).toHaveBeenLastCalledWith({
      name: "project-detail",
      params: { projectId: "7" },
    });
  });

  it("formats project creation time in Beijing time", async () => {
    apiListProjects.mockResolvedValue([
      {
        id: 8,
        name: "Time project",
        status: "indexed",
        file_count: 1,
        created_at: "2026-05-20T06:27:00+08:00",
        updated_at: "2026-05-20T06:27:00+08:00",
      },
    ]);

    const router = buildRouter();
    await router.push("/");
    await router.isReady();

    const wrapper = mount(ProjectsView, {
      global: {
        plugins: [createPinia(), router],
      },
    });

    await flushPromises();

    expect(wrapper.text()).toContain("2026/05/20 06:27");
  });

  it("deletes only selected projects after confirmation", async () => {
    apiListProjects.mockResolvedValue([
      {
        id: 7,
        name: "Bravo",
        status: "indexed",
        file_count: 1,
        created_at: "2026-05-18T09:30:00+08:00",
        updated_at: "2026-05-18T09:30:00+08:00",
      },
      {
        id: 8,
        name: "Charlie",
        status: "failed",
        file_count: 1,
        created_at: "2026-05-18T10:30:00+08:00",
        updated_at: "2026-05-18T10:30:00+08:00",
      },
    ]);
    vi.stubGlobal("confirm", vi.fn(() => true));

    const router = buildRouter();
    await router.push("/");
    await router.isReady();

    const wrapper = mount(ProjectsView, {
      global: {
        plugins: [createPinia(), router],
      },
    });

    await flushPromises();
    await wrapper.get('[data-test="project-select-8"]').setValue(true);
    await wrapper.get('[data-test="delete-selected"]').trigger("click");
    await flushPromises();

    expect(apiDeleteProject).toHaveBeenCalledWith(8);
    expect(wrapper.text()).toContain("Bravo");
    expect(wrapper.text()).not.toContain("Charlie");
  });

  it("selects all projects before deleting", async () => {
    apiListProjects.mockResolvedValue([
      {
        id: 7,
        name: "Bravo",
        status: "indexed",
        file_count: 1,
        created_at: "2026-05-18T09:30:00+08:00",
        updated_at: "2026-05-18T09:30:00+08:00",
      },
      {
        id: 8,
        name: "Charlie",
        status: "failed",
        file_count: 1,
        created_at: "2026-05-18T10:30:00+08:00",
        updated_at: "2026-05-18T10:30:00+08:00",
      },
    ]);
    vi.stubGlobal("confirm", vi.fn(() => true));

    const router = buildRouter();
    await router.push("/");
    await router.isReady();

    const wrapper = mount(ProjectsView, {
      global: {
        plugins: [createPinia(), router],
      },
    });

    await flushPromises();
    await wrapper.get('[data-test="select-all-projects"]').setValue(true);
    await wrapper.get('[data-test="delete-selected"]').trigger("click");
    await flushPromises();

    expect(apiDeleteProject).toHaveBeenCalledWith(7);
    expect(apiDeleteProject).toHaveBeenCalledWith(8);
    expect(wrapper.findAll('[data-test="project-row"]')).toHaveLength(0);
  });
});
