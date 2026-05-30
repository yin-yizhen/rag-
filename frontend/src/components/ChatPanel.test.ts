import { beforeEach, describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import ChatPanel from "./ChatPanel.vue";

vi.mock("../api/client", () => ({
  sendChatMessage: vi.fn(),
}));

import { sendChatMessage } from "../api/client";

const apiSendChatMessage = vi.mocked(sendChatMessage);

async function flushPromises() {
  await Promise.resolve();
  await Promise.resolve();
}

function mountPanel() {
  return mount(ChatPanel, {
    props: {
      projectId: "42",
    },
  });
}

describe("ChatPanel", () => {
  beforeEach(() => {
    apiSendChatMessage.mockReset();
  });

  it("sends a message to the current project chat endpoint and displays the answer", async () => {
    apiSendChatMessage.mockResolvedValue({
      session_id: 321,
      answer: "The project focuses on old community renewal and walkability.",
      sources: [],
      retrieval_trace: null,
    });

    const wrapper = mountPanel();

    await wrapper.get("textarea").setValue("What is this project about?");
    await wrapper.get('[data-test="chat-send"]').trigger("click");
    await flushPromises();

    expect(apiSendChatMessage).toHaveBeenCalledWith(
      "42",
      "What is this project about?",
      undefined,
    );
    expect(wrapper.text()).toContain("What is this project about?");
    expect(wrapper.text()).toContain(
      "The project focuses on old community renewal and walkability.",
    );
  });

  it("renders assistant answer citations as source markers", async () => {
    apiSendChatMessage.mockResolvedValue({
      session_id: 321,
      answer: "基础调研需要覆盖街道和数据核验。[1]\n公众参与问题需要单独说明。[2]",
      sources: [
        {
          object_id: 88,
          display_text: "Street survey and POI validation records.",
          file_name: "planning-report.pdf",
          page: 12,
          heading_path: ["一、基础调研"],
          object_type: "parent_chunk",
          caption: null,
        },
        {
          object_id: 89,
          display_text: "Public participation issues and evidence review.",
          file_name: "planning-report.pdf",
          page: 53,
          heading_path: ["六、存在问题及建议"],
          object_type: "parent_chunk",
          caption: null,
        },
      ],
      retrieval_trace: null,
    });

    const wrapper = mountPanel();

    await wrapper.get("textarea").setValue("总结主要问题");
    await wrapper.get('[data-test="chat-send"]').trigger("click");
    await flushPromises();

    expect(wrapper.text()).toContain("基础调研需要覆盖街道和数据核验。");
    expect(wrapper.text()).toContain("公众参与问题需要单独说明。");
    expect(wrapper.get('[data-test="chat-citation-1"]').text()).toBe("1");
    expect(wrapper.get('[data-test="chat-citation-2"]').text()).toBe("2");
    expect(wrapper.text()).toContain("引用内容已折叠");

    await wrapper.get('[data-test="chat-citation-2"]').trigger("click");

    expect(wrapper.emitted("open-source")).toEqual([[89]]);
  });

  it("renders collapsed source cards and expands full source text on demand", async () => {
    apiSendChatMessage.mockResolvedValue({
      session_id: 321,
      answer: "The answer is grounded in a paragraph chunk.",
      sources: [
        {
          object_id: 88,
          display_text: "Older communities need phased renewal strategies.",
          file_name: "renewal-plan.pdf",
          page: 6,
          heading_path: ["Chapter 2 Existing conditions", "2.3 Renewal needs"],
          object_type: "paragraph_chunk",
          caption: null,
        },
      ],
      retrieval_trace: null,
    });

    const wrapper = mountPanel();

    await wrapper.get("textarea").setValue("Summarize the renewal needs");
    await wrapper.get('[data-test="chat-send"]').trigger("click");
    await flushPromises();

    const sourceCard = wrapper.get(".chat-source-card");
    expect(sourceCard.text()).toContain("renewal-plan.pdf");
    expect(sourceCard.text()).toContain(
      "Chapter 2 Existing conditions / 2.3 Renewal needs",
    );
    expect(sourceCard.text()).toContain("p. 6");
    expect(sourceCard.text()).toContain("paragraph_chunk");
    expect(sourceCard.text()).toContain("引用内容已折叠");
    expect(sourceCard.text()).not.toContain(
      "Older communities need phased renewal strategies.",
    );

    await wrapper.get('[data-test="chat-source-toggle-88"]').trigger("click");

    expect(sourceCard.text()).toContain(
      "Older communities need phased renewal strategies.",
    );
    expect(sourceCard.text()).not.toContain("引用内容已折叠");
  });

  it("renders expanded table source text as a table", async () => {
    apiSendChatMessage.mockResolvedValue({
      session_id: 321,
      answer: "The answer uses a table source.",
      sources: [
        {
          object_id: 90,
          display_text:
            "| 区县 | 类型 | 数量 |\n| --- | --- | --- |\n| 靖边县 | 自主上报 | 47 |\n| 靖边县 | 监督评估 | 47 |",
          file_name: "table-source.pdf",
          page: 9,
          heading_path: ["一、总体概况"],
          object_type: "table_object",
          caption: "表1 村庄规划编制进度",
        },
      ],
      retrieval_trace: null,
    });

    const wrapper = mountPanel();

    await wrapper.get("textarea").setValue("Show table source");
    await wrapper.get('[data-test="chat-send"]').trigger("click");
    await flushPromises();

    expect(wrapper.find('[data-test="chat-source-table"]').exists()).toBe(false);

    await wrapper.get('[data-test="chat-source-toggle-90"]').trigger("click");

    const table = wrapper.get('[data-test="chat-source-table"]');
    expect(table.text()).toContain("区县");
    expect(table.text()).toContain("靖边县");
    expect(table.text()).toContain("监督评估");
    expect(wrapper.text()).toContain("表1 村庄规划编制进度");
    expect(wrapper.find(".chat-source-text").exists()).toBe(false);
  });

  it("emits the clicked source object id", async () => {
    apiSendChatMessage.mockResolvedValue({
      session_id: 321,
      answer: "See the table source.",
      sources: [
        {
          object_id: 109,
          display_text: "Table 4 Service coverage",
          file_name: "appendix.pdf",
          page: 12,
          heading_path: ["Appendix A"],
          object_type: "table_object",
          caption: "Service coverage by district",
        },
      ],
      retrieval_trace: null,
    });

    const wrapper = mountPanel();

    await wrapper.get("textarea").setValue("Show the service coverage source");
    await wrapper.get('[data-test="chat-send"]').trigger("click");
    await flushPromises();

    await wrapper.get('[data-test="chat-source-109"]').trigger("click");

    expect(wrapper.emitted("open-source")).toEqual([[109]]);
  });
});
