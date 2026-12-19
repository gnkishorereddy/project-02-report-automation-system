import { expect, it } from "vitest";
import type { Run } from "../types";
import { freshest } from "./stream";

it("preserves the latest snapshot through duplicate and out-of-order stream delivery", () => {
  const first = { id: "session", updated_at: "2026-12-10T10:00:00Z", status: "running" } as Run;
  const next = { ...first, updated_at: "2026-12-10T10:01:00Z", status: "completed" } as Run;
  expect(freshest(first, next)).toBe(next);
  expect(freshest(next, first)).toBe(next);
  expect(freshest(next, { ...next })).toBe(next);
});
