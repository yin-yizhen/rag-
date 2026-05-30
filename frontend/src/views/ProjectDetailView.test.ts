import { beforeEach, describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import ProjectDetailView from "./ProjectDetailView.vue";

vi.mock("../api/client", () => ({
  getProject: vi.fn(),
  sendChatMessage: vi.fn(),
}));

import { getProject, sendChatMessage } from "../api/client";

const apiGetProject = vi.mocked(getProject);
const apiSendChatMessage = vi.mocked(sendChatMessage);

async function flushPromises() {
  await Promise.resolve();
  await Promise.resolve();
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

function buildRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      {
        path: "/projects/:projectId",
        name: "project-detail",
        component: ProjectDetailView,
      },
    ],
  });
}

describe("ProjectDetailView", () => {
  beforeEach(() => {
    apiGetProject.mockReset();
    apiSendChatMessage.mockReset();
  });

  it("ignores stale project responses when navigating to a newer project id", async () => {
    const firstProject = deferred<{
      id: number;
      name: string;
      status: string;
      file_count: number;
      created_at: string;
      updated_at: string;
      files: [];
    }>();
    const secondProject = deferred<{
      id: number;
      name: string;
      status: string;
      file_count: number;
      created_at: string;
      updated_at: string;
      files: [];
    }>();

    apiGetProject.mockImplementation((projectId: string) => {
      if (projectId === "1") {
        return firstProject.promise;
      }
      return secondProject.promise;
    });

    const router = buildRouter();
    await router.push("/projects/1");
    await router.isReady();

    const wrapper = mount(ProjectDetailView, {
      global: {
        plugins: [router],
        stubs: {
          ChunkPreview: { template: "<div>chunk preview</div>" },
          RetrievalDebug: { template: "<div>retrieval debug</div>" },
        },
      },
    });

    await router.push("/projects/2");
    await flushPromises();
    expect(apiGetProject).toHaveBeenLastCalledWith("2");

    secondProject.resolve({
      id: 2,
      name: "Project Two",
      status: "ready",
      file_count: 0,
      created_at: "2026-05-19T10:00:00Z",
      updated_at: "2026-05-19T10:00:00Z",
      files: [],
    });
    await flushPromises();

    expect(wrapper.text()).toContain("Project Two");
    expect(wrapper.text()).not.toContain("Project One");

    firstProject.resolve({
      id: 1,
      name: "Project One",
      status: "ready",
      file_count: 0,
      created_at: "2026-05-19T10:00:00Z",
      updated_at: "2026-05-19T10:00:00Z",
      files: [],
    });
    await flushPromises();

    expect(wrapper.text()).toContain("Project Two");
    expect(wrapper.text()).not.toContain("Project One");
  });

  it("switches to preview and forwards the selected object id when chat opens a source", async () => {
    apiGetProject.mockResolvedValue({
      id: 42,
      name: "Project Forty-Two",
      status: "ready",
      file_count: 1,
      created_at: "2026-05-19T10:00:00Z",
      updated_at: "2026-05-19T10:00:00Z",
      files: [
        {
          id: 10,
          project_id: 42,
          filename: "renewal-plan.pdf",
          file_type: "pdf",
          page_count: 12,
          status: "indexed",
          error_message: null,
          created_at: "2026-05-19T10:00:00Z",
        },
      ],
    });

    const router = buildRouter();
    await router.push("/projects/42?tab=chat");
    await router.isReady();

    const wrapper = mount(ProjectDetailView, {
      global: {
        plugins: [router],
        stubs: {
          ChunkPreview: {
            props: ["selectedObjectId"],
            template: '<div data-test="chunk-preview">preview {{ selectedObjectId }}</div>',
          },
          ChatPanel: {
            template:
              '<button data-test="open-source" @click="$emit(\'open-source\', 88)">open source</button>',
          },
          RetrievalDebug: { template: "<div>retrieval debug</div>" },
        },
      },
    });

    await flushPromises();
    await wrapper.get('[data-test="open-source"]').trigger("click");
    await flushPromises();

    expect(wrapper.get('[data-test="chunk-preview"]').text()).toContain("88");
  });

  it("preserves chat transcript and session id when opening a source and returning to chat", async () => {
    apiGetProject.mockResolvedValue({
      id: 42,
      name: "Project Forty-Two",
      status: "ready",
      file_count: 1,
      created_at: "2026-05-19T10:00:00Z",
      updated_at: "2026-05-19T10:00:00Z",
      files: [
        {
          id: 10,
          project_id: 42,
          filename: "renewal-plan.pdf",
          file_type: "pdf",
          page_count: 12,
          status: "indexed",
          error_message: null,
          created_at: "2026-05-19T10:00:00Z",
        },
      ],
    });
    apiSendChatMessage
      .mockResolvedValueOnce({
        session_id: 321,
        answer: "First grounded answer",
        sources: [
          {
            object_id: 88,
            display_text: "Older communities need phased renewal strategies.",
            file_name: "renewal-plan.pdf",
            page: 6,
            heading_path: ["Chapter 2 Existing conditions"],
            object_type: "paragraph_chunk",
            caption: null,
          },
        ],
        retrieval_trace: null,
      })
      .mockResolvedValueOnce({
        session_id: 321,
        answer: "Follow-up answer",
        sources: [],
        retrieval_trace: null,
      });

    const router = buildRouter();
    await router.push("/projects/42?tab=chat");
    await router.isReady();

    const wrapper = mount(ProjectDetailView, {
      global: {
        plugins: [router],
        stubs: {
          ChunkPreview: {
            props: ["selectedObjectId"],
            template: '<div data-test="chunk-preview">preview {{ selectedObjectId }}</div>',
          },
          RetrievalDebug: { template: "<div>retrieval debug</div>" },
        },
      },
    });

    await flushPromises();

    await wrapper.get("textarea").setValue("What is the main finding?");
    await wrapper.get('[data-test="chat-send"]').trigger("click");
    await flushPromises();

    expect(wrapper.text()).toContain("First grounded answer");
    expect(apiSendChatMessage).toHaveBeenNthCalledWith(
      1,
      "42",
      "What is the main finding?",
      undefined,
    );

    await wrapper.get('[data-test="chat-source-88"]').trigger("click");
    await flushPromises();

    expect(wrapper.get('[data-test="chunk-preview"]').text()).toContain("88");

    await router.push("/projects/42?tab=chat");
    await flushPromises();

    expect(wrapper.text()).toContain("First grounded answer");

    await wrapper.get("textarea").setValue("What should we do next?");
    await wrapper.get('[data-test="chat-send"]').trigger("click");
    await flushPromises();

    expect(apiSendChatMessage).toHaveBeenNthCalledWith(
      2,
      "42",
      "What should we do next?",
      "321",
    );
    expect(wrapper.text()).toContain("Follow-up answer");
  });
});
