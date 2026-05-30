<script setup lang="ts">
import { ref, watch } from "vue";
import {
  sendChatMessage,
  type ChatResponse,
  type SourceReference,
} from "../api/client";

interface ChatMessage {
  id: number;
  role: "user" | "assistant";
  text: string;
  sources: SourceReference[];
}

interface ParsedMarkdownTable {
  header: string[];
  body: string[][];
}

type AnswerSegment =
  | { type: "text"; key: string; text: string }
  | {
      type: "citation";
      key: string;
      label: string;
      source: SourceReference | null;
      title: string;
    };

const props = defineProps<{
  projectId: string;
}>();

const emit = defineEmits<{
  (event: "open-source", objectId: number): void;
}>();

const messages = ref<ChatMessage[]>([]);
const draft = ref("");
const errorMessage = ref("");
const isSending = ref(false);
const sessionId = ref<string>();
const expandedSources = ref<Set<string>>(new Set());
let nextMessageId = 1;

function resetChatState() {
  messages.value = [];
  draft.value = "";
  errorMessage.value = "";
  isSending.value = false;
  sessionId.value = undefined;
  expandedSources.value = new Set();
  nextMessageId = 1;
}

function buildSourceMeta(source: SourceReference) {
  const parts: string[] = [];

  if (source.file_name) {
    parts.push(source.file_name);
  }
  if (source.heading_path.length > 0) {
    parts.push(source.heading_path.join(" / "));
  }
  if (source.page !== null) {
    parts.push(`p. ${source.page}`);
  }
  if (source.object_type) {
    parts.push(source.object_type);
  }

  return parts;
}

function appendAssistantMessage(response: ChatResponse) {
  messages.value.push({
    id: nextMessageId++,
    role: "assistant",
    text: response.answer,
    sources: response.sources,
  });
  sessionId.value = String(response.session_id);
}

async function handleSend() {
  const message = draft.value.trim();
  if (!message || isSending.value) {
    return;
  }

  errorMessage.value = "";
  messages.value.push({
    id: nextMessageId++,
    role: "user",
    text: message,
    sources: [],
  });
  draft.value = "";
  isSending.value = true;

  try {
    const response = await sendChatMessage(props.projectId, message, sessionId.value);
    appendAssistantMessage(response);
  } catch (error) {
    errorMessage.value =
      error instanceof Error ? error.message : "Failed to send message.";
  } finally {
    isSending.value = false;
  }
}

function handleKeydown(event: KeyboardEvent) {
  if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
    event.preventDefault();
    void handleSend();
  }
}

function openSource(objectId: number | null) {
  if (objectId === null) {
    return;
  }
  emit("open-source", objectId);
}

function answerSegments(message: ChatMessage): AnswerSegment[] {
  const segments: AnswerSegment[] = [];
  const citationPattern = /\[(\d+)\]/g;
  let lastIndex = 0;
  let segmentIndex = 0;

  for (const match of message.text.matchAll(citationPattern)) {
    const matchIndex = match.index ?? 0;
    if (matchIndex > lastIndex) {
      segments.push({
        type: "text",
        key: `${message.id}-text-${segmentIndex++}`,
        text: message.text.slice(lastIndex, matchIndex),
      });
    }

    const sourceIndex = Number(match[1]) - 1;
    const source = message.sources[sourceIndex] ?? null;
    segments.push({
      type: "citation",
      key: `${message.id}-citation-${segmentIndex++}`,
      label: match[1],
      source,
      title: source ? buildCitationTitle(source) : `来源 ${match[1]}`,
    });
    lastIndex = matchIndex + match[0].length;
  }

  if (lastIndex < message.text.length) {
    segments.push({
      type: "text",
      key: `${message.id}-text-${segmentIndex++}`,
      text: message.text.slice(lastIndex),
    });
  }

  return segments.length > 0
    ? segments
    : [{ type: "text", key: `${message.id}-text-empty`, text: message.text }];
}

function buildCitationTitle(source: SourceReference) {
  return buildSourceMeta(source).join(" / ");
}

function sourceKey(message: ChatMessage, source: SourceReference, index: number) {
  return `${message.id}-${source.object_id ?? source.display_text}-${index}`;
}

function isSourceExpanded(key: string) {
  return expandedSources.value.has(key);
}

function toggleSource(key: string) {
  const next = new Set(expandedSources.value);
  if (next.has(key)) {
    next.delete(key);
  } else {
    next.add(key);
  }
  expandedSources.value = next;
}

function parseMarkdownTable(text: string): ParsedMarkdownTable | null {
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

watch(
  () => props.projectId,
  () => {
    resetChatState();
  },
);
</script>

<template>
  <section class="panel chat-panel">
    <div class="panel-heading">
      <div>
        <h2>聊天问答</h2>
        <p>基于当前项目的已索引内容发起问答。</p>
      </div>
    </div>

    <div class="chat-thread" aria-live="polite">
      <p v-if="messages.length === 0" class="muted-copy">
        发送问题后，回答和引用来源会显示在这里。
      </p>

      <article
        v-for="message in messages"
        :key="message.id"
        :class="['chat-message', `chat-message-${message.role}`]"
      >
        <div class="chat-message-label">
          {{ message.role === "user" ? "You" : "Assistant" }}
        </div>
        <p v-if="message.role === 'user'" class="chat-message-text">{{ message.text }}</p>
        <p v-else class="chat-message-text">
          <template v-for="segment in answerSegments(message)" :key="segment.key">
            <button
              v-if="segment.type === 'citation'"
              class="chat-citation"
              type="button"
              :title="segment.title"
              :aria-label="`打开来源 ${segment.label}`"
              :disabled="segment.source === null"
              :data-test="`chat-citation-${segment.label}`"
              @click="openSource(segment.source?.object_id ?? null)"
            >
              {{ segment.label }}
            </button>
            <span v-else>{{ segment.text }}</span>
          </template>
        </p>

        <div v-if="message.role === 'assistant' && message.sources.length > 0" class="chat-sources">
          <article
            v-for="(source, sourceIndex) in message.sources"
            :key="sourceKey(message, source, sourceIndex)"
            class="chat-source-card"
          >
            <div class="chat-source-header">
              <button
                :data-test="`chat-source-${source.object_id}`"
                class="chat-source-open"
                type="button"
                @click="openSource(source.object_id)"
              >
                <span class="chat-source-meta">
                  <span
                    v-for="part in buildSourceMeta(source)"
                    :key="part"
                    class="chat-source-chip"
                  >
                    {{ part }}
                  </span>
                </span>
              </button>
              <button
                class="chat-source-toggle"
                type="button"
                :aria-expanded="isSourceExpanded(sourceKey(message, source, sourceIndex))"
                :data-test="`chat-source-toggle-${source.object_id}`"
                @click="toggleSource(sourceKey(message, source, sourceIndex))"
              >
                {{ isSourceExpanded(sourceKey(message, source, sourceIndex)) ? "▾ 收起" : "▸ 展开" }}
              </button>
            </div>
            <p
              v-if="!isSourceExpanded(sourceKey(message, source, sourceIndex))"
              class="chat-source-collapsed"
            >
              引用内容已折叠
            </p>
            <div v-else class="chat-source-body">
              <div
                v-if="parseMarkdownTable(source.display_text)"
                data-test="chat-source-table"
                class="detail-table-wrap chat-source-table-wrap"
              >
                <table class="detail-table">
                  <thead>
                    <tr>
                      <th
                        v-for="(cell, index) in parseMarkdownTable(source.display_text)?.header ?? []"
                        :key="index"
                      >
                        {{ cell }}
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr
                      v-for="(row, rowIndex) in parseMarkdownTable(source.display_text)?.body ?? []"
                      :key="rowIndex"
                    >
                      <td v-for="(cell, cellIndex) in row" :key="cellIndex">
                        {{ cell }}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p v-else class="chat-source-text">{{ source.display_text }}</p>
              <p v-if="source.caption" class="chat-source-caption">{{ source.caption }}</p>
            </div>
          </article>
        </div>
      </article>

      <p v-if="isSending" class="muted-copy">正在生成回答...</p>
      <p v-if="errorMessage" class="error-message">{{ errorMessage }}</p>
    </div>

    <div class="chat-composer">
      <label class="sr-only" for="chat-input">Ask a question</label>
      <textarea
        id="chat-input"
        v-model="draft"
        class="text-input chat-input"
        placeholder="Ask about this project's content"
        rows="4"
        @keydown="handleKeydown"
      />
      <div class="chat-composer-actions">
        <p class="muted-copy">Ctrl/Cmd + Enter to send</p>
        <button
          data-test="chat-send"
          class="primary-button"
          :disabled="isSending || draft.trim().length === 0"
          type="button"
          @click="handleSend"
        >
          {{ isSending ? "Sending..." : "Send" }}
        </button>
      </div>
    </div>
  </section>
</template>
