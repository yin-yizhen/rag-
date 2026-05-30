// @vitest-environment node
import { describe, expect, it } from "vitest";
import config from "../vite.config";

describe("vite dev server config", () => {
  it("proxies /api requests to the backend during local development", () => {
    expect(config.server?.proxy).toBeDefined();
    expect(config.server?.proxy?.["/api"]).toMatchObject({
      target: "http://127.0.0.1:8000",
      changeOrigin: true,
    });
  });
});
