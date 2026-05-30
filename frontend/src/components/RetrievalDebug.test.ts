import { beforeEach, describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import RetrievalDebug from "./RetrievalDebug.vue";

vi.mock("../api/client", () => ({
  debugRetrieve: vi.fn(),
}));

import { debugRetrieve } from "../api/client";

const apiDebugRetrieve = vi.mocked(debugRetrieve);

async function flushPromises() {
  await Promise.resolve();
  await Promise.resolve();
}

describe("RetrievalDebug", () => {
  beforeEach(() => {
    apiDebugRetrieve.mockReset();
  });

  it("clears prior results when a later debug request fails", async () => {
    apiDebugRetrieve
      .mockResolvedValueOnce({
        sources: [{ object_id: 1, display_text: "alpha", file_name: null, page: null, heading_path: [], object_type: null, caption: null }],
        contexts: [{ object_id: 1, object_type: "paragraph_chunk", display_text: "alpha", page_start: 1, page_end: 1, heading_path: [], file_name: null, caption: null, score: 0.8 }],
        retrieval_trace: { raw_hits: [{ object_id: 1 }], grouped_results: [{ group_key: "parent:1" }] },
      })
      .mockRejectedValueOnce(new Error("Debug failed"));

    const wrapper = mount(RetrievalDebug, {
      props: {
        projectId: "42",
      },
    });

    await wrapper.get("textarea").setValue("first question");
    await wrapper.get("button").trigger("click");
    await flushPromises();

    expect(wrapper.text()).toContain("Raw top-k hits");
    expect(wrapper.text()).toContain("alpha");

    await wrapper.get("textarea").setValue("second question");
    await wrapper.get("button").trigger("click");
    await flushPromises();

    expect(wrapper.text()).toContain("Debug failed");
    expect(wrapper.text()).not.toContain("Raw top-k hits");
    expect(wrapper.text()).not.toContain("alpha");
  });
});
