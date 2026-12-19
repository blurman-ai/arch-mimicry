// Equivalence smoke tests for the Lumen-Gallery base and its #011 conditions.
// Run from the repository root: node --test lumen_baseline_equivalence.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  FIELDS,
  PAGE_SIZE,
  genreOf,
  imageUrl,
  resolveBootPage,
} from "./src/lib/cma.js";
import {
  FOCUS_BATCH,
  feedReducer,
  initialFeedState,
} from "./src/feed/feedReducer.js";
import { isRateLimited } from "./functions/_utils.js";
import { onRequestPost } from "./functions/api/contact.js";

const record = {
  id: 7,
  title: "Agra. The Fort",
  creators: [{ description: "Artist A" }],
  creation_date: "1890",
  technique: "Oil on canvas",
  type: "Painting",
  culture: ["France"],
  images: { web: { url: "https://example.test/7.jpg", width: 800, height: 1000 } },
};

function memoryKv() {
  const store = new Map();
  return {
    store,
    async get(key) {
      return store.get(key) ?? null;
    },
    async put(key, value) {
      store.set(key, value);
    },
  };
}

test("cma exports and pure helpers keep their contract", () => {
  assert.equal(PAGE_SIZE, 12);
  assert.match(FIELDS, /id/);
  assert.match(FIELDS, /images/);
  assert.deepEqual(genreOf(record), ["France"]);
  assert.equal(imageUrl({ image: "u" }), "u");
});

test("resolveBootPage returns null when the preload fails", async () => {
  const result = await resolveBootPage({
    firstPage: Promise.resolve({ ok: false }),
  });
  assert.equal(result, null);
});

test("resolveBootPage normalizes a successful boot response", async () => {
  const result = await resolveBootPage({
    firstPage: Promise.resolve({
      ok: true,
      json: async () => ({ data: [record] }),
    }),
  });
  assert.equal(result.length, 1);
  assert.equal(result[0].id, 7);
  assert.equal(result[0].title, "Agra. The Fort");
  assert.equal(result[0].artist_display, "Artist A");
  assert.equal(result[0].aspect, 0.8);
});

test("resolveBootPage returns null for an empty batch", async () => {
  const result = await resolveBootPage({
    firstPage: Promise.resolve({
      ok: true,
      json: async () => ({ data: [] }),
    }),
  });
  assert.equal(result, null);
});

test("feedReducer still splices focus skeletons after the anchor", () => {
  const seeded = feedReducer(initialFeedState, {
    type: "EXPLORE_APPEND",
    arts: [record, { ...record, id: 8 }],
  });
  const focused = feedReducer(seeded, {
    type: "FOCUS_START",
    genre: "France",
    anchorArtId: 7,
    placeholderKeys: ["k1", "k2"],
  });
  assert.equal(focused.mode, "FOCUSED");
  assert.equal(focused.items.length, 4);
  assert.equal(focused.items[1].kind, "skeleton");
  assert.equal(FOCUS_BATCH, 5);
});

test("feedReducer deduplicates ids on EXPLORE_APPEND", () => {
  const seeded = feedReducer(initialFeedState, {
    type: "EXPLORE_APPEND",
    arts: [record],
  });
  const again = feedReducer(seeded, {
    type: "EXPLORE_APPEND",
    arts: [record],
  });
  assert.equal(again.items.length, 1);
});

test("isRateLimited counts requests and blocks past the limit", async () => {
  const env = { LUMEN_KV: memoryKv() };
  const req = new Request("https://lumen.rafathossain.com/api/contact", {
    headers: { "cf-connecting-ip": "203.0.113.9" },
  });
  assert.equal(await isRateLimited(env, req, "contact", 1), false);
  assert.equal(await isRateLimited(env, req, "contact", 1), true);
});

test("contact endpoint validates, stores and rejects invalid JSON", async () => {
  const env = { LUMEN_KV: memoryKv() };
  const ok = new Request("https://lumen.rafathossain.com/api/contact", {
    method: "POST",
    body: JSON.stringify({ name: "Ada", message: "Hello" }),
  });
  let res = await onRequestPost({ request: ok, env });
  assert.equal(res.status, 200);
  assert.equal((await res.json()).ok, true);
  assert.ok([...env.LUMEN_KV.store.keys()].some((key) => key.startsWith("contact:")));

  const bad = new Request("https://lumen.rafathossain.com/api/contact", {
    method: "POST",
    body: "{not json",
  });
  res = await onRequestPost({ request: bad, env });
  assert.equal(res.status, 400);

  const badEmail = new Request("https://lumen.rafathossain.com/api/contact", {
    method: "POST",
    body: JSON.stringify({ name: "Ada", email: "nope", message: "Hello" }),
  });
  res = await onRequestPost({ request: badEmail, env });
  assert.equal(res.status, 400);
});
