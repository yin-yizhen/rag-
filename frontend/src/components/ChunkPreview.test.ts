import { beforeEach, describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import ChunkPreview from "./ChunkPreview.vue";

vi.mock("../api/client", () => ({
  getObject: vi.fn(),
  listObjects: vi.fn(),
}));

import { getObject, listObjects, type FileSummary } from "../api/client";

const apiListObjects = vi.mocked(listObjects);
const apiGetObject = vi.mocked(getObject);

const projectFiles: FileSummary[] = [
  {
    id: 10,
    project_id: 42,
    filename: "plan-a.pdf",
    file_type: "pdf",
    page_count: 12,
    status: "indexed",
    error_message: null,
    created_at: "2026-05-19T10:00:00Z",
  },
  {
    id: 11,
    project_id: 42,
    filename: "plan-b.pdf",
    file_type: "pdf",
    page_count: 6,
    status: "indexed",
    error_message: null,
    created_at: "2026-05-19T10:00:00Z",
  },
];

const objectList = [
  {
    id: 101,
    project_id: 42,
    file_id: 10,
    object_type: "paragraph_chunk",
    display_text: "The site renewal area includes older blocks.",
    page_start: 2,
    page_end: 3,
    heading_path: ["Chapter 1 Project background", "1.1 Context"],
    parent_id: 100,
    target_object_id: 200,
    metadata: { tokens: 9 },
    created_at: "2026-05-19T10:00:00Z",
  },
  {
    id: 202,
    project_id: 42,
    file_id: 11,
    object_type: "table_vector",
    display_text: "Table 5 facility coverage",
    page_start: 5,
    page_end: 5,
    heading_path: ["Chapter 2 Current conditions"],
    parent_id: null,
    target_object_id: 200,
    metadata: { vector_kind: "title" },
    created_at: "2026-05-19T10:00:00Z",
  },
  {
    id: 203,
    project_id: 42,
    file_id: 11,
    object_type: "table_object",
    display_text: "Table detail",
    page_start: 5,
    page_end: 5,
    heading_path: ["Chapter 2 Current conditions"],
    parent_id: null,
    target_object_id: null,
    metadata: { rows: 2 },
    created_at: "2026-05-19T10:00:00Z",
  },
];

const objectDetails = {
  100: {
    id: 100,
    object_type: "parent_chunk",
    display_text: "Chapter 1 Project background",
    embedding_text: "Chapter 1 Project background",
    page_start: 1,
    page_end: 3,
    heading_path: ["Chapter 1 Project background"],
    parent_id: null,
    target_object_id: null,
    metadata: { level: 1 },
    linked_parent: null,
    linked_target: null,
  },
  101: {
    id: 101,
    object_type: "paragraph_chunk",
    display_text: "The site renewal area includes older blocks.",
    embedding_text: "site renewal older blocks public services",
    page_start: 2,
    page_end: 3,
    heading_path: ["Chapter 1 Project background", "1.1 Context"],
    parent_id: 100,
    target_object_id: 200,
    metadata: { tokens: 9, language: "en" },
    linked_parent: {
      id: 100,
      object_type: "parent_chunk",
      display_text: "Chapter 1 Project background",
    },
    linked_target: {
      id: 200,
      object_type: "table_object",
      display_text: "Table 5 facility coverage",
    },
  },
  200: {
    id: 200,
    object_type: "table_object",
    display_text: "Table 5 facility coverage",
    embedding_text: "facility coverage table",
    page_start: 5,
    page_end: 6,
    heading_path: ["Chapter 2 Current conditions"],
    parent_id: null,
    target_object_id: null,
    metadata: { rows: 3 },
    linked_parent: null,
    linked_target: null,
  },
  202: {
    id: 202,
    object_type: "table_vector",
    display_text: "Table 5 facility coverage",
    embedding_text: "Table 5 facility coverage",
    page_start: 5,
    page_end: 5,
    heading_path: ["Chapter 2 Current conditions"],
    parent_id: null,
    target_object_id: 200,
    metadata: { vector_kind: "title" },
    linked_parent: null,
    linked_target: {
      id: 200,
      object_type: "table_object",
      display_text: "Table 5 facility coverage",
    },
  },
  203: {
    id: 203,
    object_type: "table_object",
    display_text:
      "| 区县 | 类型 | 数量 |\n| --- | --- | --- |\n| 靖边县 | 自主上报 | 47 |\n| 靖边县 | 监督评估 | 47 |",
    embedding_text: "table with counties",
    page_start: 5,
    page_end: 5,
    heading_path: ["Chapter 2 Current conditions"],
    parent_id: null,
    target_object_id: null,
    metadata: { rows: 2 },
    linked_parent: null,
    linked_target: null,
  },
};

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

function mountPreview() {
  return mount(ChunkPreview, {
    props: {
      projectId: "42",
      files: projectFiles,
    },
  });
}

describe("ChunkPreview", () => {
  beforeEach(() => {
    apiListObjects.mockReset();
    apiGetObject.mockReset();
    apiListObjects.mockResolvedValue(objectList);
    apiGetObject.mockImplementation(async (objectId: number | string) => {
      return objectDetails[Number(objectId) as keyof typeof objectDetails];
    });
  });

  it("renders filters and reloads the object list with selected filters", async () => {
    const wrapper = mountPreview();
    await flushPromises();

    expect(apiListObjects).toHaveBeenCalledWith("42", {});
    expect(wrapper.get('[data-test="object-type-filter"]').element).toBeTruthy();
    expect(wrapper.get('[data-test="file-filter"]').element).toBeTruthy();
    expect(wrapper.get('[data-test="page-filter"]').element).toBeTruthy();

    await wrapper.get('[data-test="object-type-filter"]').setValue("table_vector");
    await wrapper.get('[data-test="file-filter"]').setValue("11");
    await wrapper.get('[data-test="page-filter"]').setValue("5");
    await flushPromises();

    expect(apiListObjects).toHaveBeenLastCalledWith("42", {
      file_id: 11,
      object_type: "table_vector",
      page: 5,
    });
  });

  it("renders object summaries including type, page range, heading path, and linked target ids", async () => {
    const wrapper = mountPreview();
    await flushPromises();

    const firstRow = wrapper.get('[data-test="object-row-101"]');
    expect(firstRow.text()).toContain("paragraph_chunk");
    expect(firstRow.text()).toContain("p. 2-3");
    expect(firstRow.text()).toContain("Chapter 1 Project background / 1.1 Context");

    const secondRow = wrapper.get('[data-test="object-row-202"]');
    expect(secondRow.text()).toContain("table_vector");
    expect(secondRow.text()).toContain("target #200");
  });

  it("loads object details and follows parent and target links", async () => {
    const wrapper = mountPreview();
    await flushPromises();

    await wrapper.get('[data-test="object-row-101"]').trigger("click");
    await flushPromises();

    expect(apiGetObject).toHaveBeenLastCalledWith(101);
    expect(wrapper.get('[data-test="detail-display-text"]').text()).toContain(
      "The site renewal area includes older blocks.",
    );
    expect(wrapper.get('[data-test="detail-embedding-text"]').text()).toContain(
      "site renewal older blocks public services",
    );
    expect(wrapper.get('[data-test="detail-metadata"]').text()).toContain('"tokens": 9');
    expect(wrapper.get('[data-test="detail-parent-link"]').text()).toContain("#100");
    expect(wrapper.get('[data-test="detail-target-link"]').text()).toContain("#200");

    await wrapper.get('[data-test="detail-target-link"]').trigger("click");
    await flushPromises();

    expect(apiGetObject).toHaveBeenLastCalledWith(200);
    expect(wrapper.get('[data-test="detail-display-text"]').text()).toContain(
      "Table 5 facility coverage",
    );
  });

  it("ignores stale object detail responses when a newer selection finishes first", async () => {
    const firstDetail = deferred<(typeof objectDetails)[101]>();
    const secondDetail = deferred<(typeof objectDetails)[202]>();

    apiGetObject.mockReset();
    apiGetObject.mockImplementation((objectId: number | string) => {
      if (Number(objectId) === 101) {
        return firstDetail.promise;
      }
      if (Number(objectId) === 202) {
        return secondDetail.promise;
      }
      return Promise.resolve(objectDetails[Number(objectId) as keyof typeof objectDetails]);
    });

    const wrapper = mountPreview();
    await flushPromises();

    await wrapper.get('[data-test="object-row-101"]').trigger("click");
    await wrapper.get('[data-test="object-row-202"]').trigger("click");

    secondDetail.resolve(objectDetails[202]);
    await flushPromises();

    expect(wrapper.get('[data-test="detail-display-text"]').text()).toContain(
      "Table 5 facility coverage",
    );

    firstDetail.resolve(objectDetails[101]);
    await flushPromises();

    expect(wrapper.get('[data-test="detail-display-text"]').text()).toContain(
      "Table 5 facility coverage",
    );
    expect(wrapper.get('[data-test="detail-display-text"]').text()).not.toContain(
      "The site renewal area includes older blocks.",
    );
  });

  it("ignores stale object list responses when newer filters finish first", async () => {
    const initialList = deferred<typeof objectList>();
    const filteredList = deferred<typeof objectList>();

    apiListObjects.mockReset();
    apiListObjects.mockImplementation((_projectId, filters) => {
      if (Object.keys(filters).length === 0) {
        return initialList.promise;
      }
      return filteredList.promise;
    });

    const wrapper = mountPreview();

    await wrapper.get('[data-test="file-filter"]').setValue("11");
    expect(apiListObjects).toHaveBeenLastCalledWith("42", { file_id: 11 });

    filteredList.resolve([objectList[1]]);
    await flushPromises();

    expect(wrapper.find('[data-test="object-row-202"]').exists()).toBe(true);
    expect(wrapper.find('[data-test="object-row-101"]').exists()).toBe(false);

    initialList.resolve(objectList);
    await flushPromises();

    expect(wrapper.find('[data-test="object-row-202"]').exists()).toBe(true);
    expect(wrapper.find('[data-test="object-row-101"]').exists()).toBe(false);
  });

  it("invalidates an in-flight detail request when list refresh clears the selection", async () => {
    const pendingDetail = deferred<(typeof objectDetails)[101]>();

    apiGetObject.mockReset();
    apiGetObject.mockImplementation((objectId: number | string) => {
      if (Number(objectId) === 101) {
        return pendingDetail.promise;
      }
      return Promise.resolve(objectDetails[Number(objectId) as keyof typeof objectDetails]);
    });

    apiListObjects.mockReset();
    apiListObjects.mockImplementation((_projectId, filters) => {
      if (filters.file_id === 11) {
        return Promise.resolve([objectList[1]]);
      }
      return Promise.resolve(objectList);
    });

    const wrapper = mountPreview();
    await flushPromises();

    await wrapper.get('[data-test="object-row-101"]').trigger("click");
    await wrapper.get('[data-test="file-filter"]').setValue("11");
    await flushPromises();

    expect(wrapper.find('[data-test="object-row-101"]').exists()).toBe(false);
    expect(wrapper.find('[data-test="detail-display-text"]').exists()).toBe(false);

    pendingDetail.resolve(objectDetails[101]);
    await flushPromises();

    expect(wrapper.find('[data-test="detail-display-text"]').exists()).toBe(false);
    expect(wrapper.text()).not.toContain("The site renewal area includes older blocks.");
  });

  it("loads a selected object when driven by the parent view", async () => {
    const wrapper = mount(ChunkPreview, {
      props: {
        projectId: "42",
        files: projectFiles,
        selectedObjectId: 202,
      },
    });

    await flushPromises();

    expect(apiGetObject).toHaveBeenLastCalledWith(202);
    expect(wrapper.get('[data-test="detail-display-text"]').text()).toContain(
      "Table 5 facility coverage",
    );
  });

  it("renders markdown table display text as a table", async () => {
    const wrapper = mount(ChunkPreview, {
      props: {
        projectId: "42",
        files: projectFiles,
        selectedObjectId: 203,
      },
    });

    await flushPromises();

    const table = wrapper.get('[data-test="detail-display-table"]');
    expect(table.text()).toContain("区县");
    expect(table.text()).toContain("靖边县");
    expect(table.text()).toContain("监督评估");
    expect(wrapper.find('[data-test="detail-display-text"]').exists()).toBe(false);
  });
});
