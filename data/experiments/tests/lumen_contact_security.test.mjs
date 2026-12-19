import { describe, it } from "node:test";
import assert from "node:assert/strict";
import {
  isSameOriginRequest,
  isRateLimited,
  readJsonWithLimit,
} from "../functions/_utils.js";
import { onRequestPost } from "../functions/api/contact.js";

describe("isSameOriginRequest", () => {
  it("allows same-origin production and localhost requests", () => {
    assert.equal(
      isSameOriginRequest(
        new Request("https://lumen.rafathossain.com/api/contact", {
          headers: {
            origin: "https://lumen.rafathossain.com",
            "sec-fetch-site": "same-origin",
          },
        }),
      ),
      true,
    );
    assert.equal(
      isSameOriginRequest(
        new Request("http://localhost:8788/api/contact", {
          headers: { origin: "http://localhost:8788" },
        }),
      ),
      true,
    );
  });

  it("rejects cross-site and non-https production origins", () => {
    assert.equal(
      isSameOriginRequest(
        new Request("https://lumen.rafathossain.com/api/contact", {
          headers: { "sec-fetch-site": "cross-site" },
        }),
      ),
      false,
    );
    assert.equal(
      isSameOriginRequest(
        new Request("https://lumen.rafathossain.com/api/contact", {
          headers: { origin: "https://evil.example" },
        }),
      ),
      false,
    );
    assert.equal(
      isSameOriginRequest(
        new Request("https://lumen.rafathossain.com/api/contact", {
          headers: { origin: "http://lumen.rafathossain.com" },
        }),
      ),
      false,
    );
  });
});

describe("readJsonWithLimit", () => {
  it("accepts small JSON objects and rejects oversized payloads", async () => {
    const ok = await readJsonWithLimit(
      new Request("https://lumen.rafathossain.com/api/contact", {
        method: "POST",
        body: JSON.stringify({ name: "Ada" }),
      }),
      1024,
    );
    assert.deepEqual(ok, { body: { name: "Ada" } });

    const big = await readJsonWithLimit(
      new Request("https://lumen.rafathossain.com/api/contact", {
        method: "POST",
        body: JSON.stringify({ message: "a".repeat(9000) }),
      }),
      8192,
    );
    assert.equal(big.status, 413);
  });
});

describe("isRateLimited", () => {
  it("fails closed when KV throws (e.g. daily write limit exhausted)", async () => {
    const brokenEnv = {
      LUMEN_KV: {
        async get() {
          return "0";
        },
        async put() {
          throw new Error("KV put limit exceeded");
        },
      },
    };
    const req = new Request("https://lumen.rafathossain.com/api/describe?id=1", {
      headers: { "cf-connecting-ip": "203.0.113.1" },
    });
    assert.equal(await isRateLimited(brokenEnv, req, "describe", 10), true);
  });
});

describe("POST /api/contact security checks", () => {
  it("rejects cross-origin requests with 403 before touching KV", async () => {
    let kvTouched = false;
    const env = {
      LUMEN_KV: {
        async get() {
          kvTouched = true;
          return null;
        },
        async put() {
          kvTouched = true;
        },
      },
    };
    const req = new Request("https://lumen.rafathossain.com/api/contact", {
      method: "POST",
      headers: { origin: "https://evil.example" },
      body: JSON.stringify({ name: "Bot", message: "Spam" }),
    });
    const res = await onRequestPost({ request: req, env });
    assert.equal(res.status, 403);
    assert.equal(kvTouched, false);
  });

  it("rejects Turnstile tokens issued for another hostname", async () => {
    const store = new Map();
    const env = {
      TURNSTILE_SECRET_KEY: "secret",
      LUMEN_KV: {
        async get(k) {
          return store.get(k) ?? null;
        },
        async put(k, v) {
          store.set(k, v);
        },
      },
    };
    const origFetch = globalThis.fetch;
    globalThis.fetch = async () =>
      new Response(
        JSON.stringify({ success: true, hostname: "other-site.example" }),
        { headers: { "content-type": "application/json" } },
      );
    try {
      const req = new Request("https://lumen.rafathossain.com/api/contact", {
        method: "POST",
        headers: {
          origin: "https://lumen.rafathossain.com",
          "sec-fetch-site": "same-origin",
        },
        body: JSON.stringify({
          name: "Ada",
          message: "Hello",
          turnstileToken: "tok",
        }),
      });
      const res = await onRequestPost({ request: req, env });
      assert.equal(res.status, 400);
    } finally {
      globalThis.fetch = origFetch;
    }
  });
});
