import { afterEach, describe, expect, it, vi } from "vitest";
import {
  deleteProject,
  listProjects,
  sendChatMessage,
  uploadProject,
} from "./client";

const fetchMock = vi.fn<typeof fetch>();

describe("api client", () => {
  afterEach(() => {
    fetchMock.mockReset();
    vi.unstubAllGlobals();
  });

  it("posts uploads to /api/projects/upload with FormData", async () => {
    fetchMock.mockResolvedValue(
      new Response(
        JSON.stringify({
          id: 12,
          name: "Alpha",
          status: "pending",
          file_count: 1,
          created_at: "2026-05-19T10:00:00Z",
          updated_at: "2026-05-19T10:00:00Z",
          files: [],
        }),
        {
          status: 201,
          headers: { "Content-Type": "application/json" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const file = new File(["alpha"], "alpha.pdf", { type: "application/pdf" });
    await uploadProject([file]);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/projects/upload");
    expect(init?.method).toBe("POST");
    expect(init?.body).toBeInstanceOf(FormData);
    const files = (init?.body as FormData).getAll("files");
    expect(files).toHaveLength(1);
    expect(files[0]).toBe(file);
  });

  it("throws FastAPI detail messages for JSON errors", async () => {
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify({ detail: "Project not found" }), {
        status: 404,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(listProjects()).rejects.toThrow(/^Project not found$/);
  });

  it("formats structured FastAPI detail payloads into a readable message", async () => {
    fetchMock.mockResolvedValue(
      new Response(
        JSON.stringify({
          detail: [
            {
              loc: ["body", "files", 0],
              msg: "Field required",
              type: "missing",
            },
            {
              loc: ["body", "name"],
              msg: "Too short",
              type: "value_error",
            },
          ],
        }),
        {
          status: 422,
          headers: { "Content-Type": "application/json" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(listProjects()).rejects.toThrow(
      "body.files.0: Field required; body.name: Too short",
    );
  });

  it("posts chat messages to the project chat endpoint with the session id", async () => {
    fetchMock.mockResolvedValue(
      new Response(
        JSON.stringify({
          session_id: 321,
          answer: "Grounded answer",
          sources: [],
          retrieval_trace: null,
        }),
        {
          status: 200,
          headers: { "Content-Type": "application/json" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    await sendChatMessage("42", "What changed?", "321");

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/projects/42/chat");
    expect(init?.method).toBe("POST");
    expect(init?.headers).toEqual({ "Content-Type": "application/json" });
    expect(init?.body).toBe(
      JSON.stringify({
        question: "What changed?",
        session_id: 321,
      }),
    );
  });

  it("deletes projects through the project endpoint", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);

    await deleteProject(42);

    expect(fetchMock).toHaveBeenCalledWith("/api/projects/42", {
      method: "DELETE",
    });
  });
});
