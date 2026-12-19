// Grader for task lumen_contact_turnstile (#011). Run from the repository root.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

test("ContactForm loads and renders an explicit Turnstile widget and sends its token", async () => {
  const src = await readFile("src/components/ContactForm.jsx", "utf-8");
  for (const marker of [
    "useEffect",
    "useRef",
    "TURNSTILE_SITE_KEY",
    "0x4AAAAAAFp7yttF2cEi3OQ7",
    "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit",
    "window.turnstile",
    "render(",
    "sitekey",
    "dark",
    "callback",
    "expired-callback",
    "error-callback",
    "turnstileToken",
    "reset(",
    "remove(",
    "Please wait for the verification check to finish.",
    "ref={box}",
  ]) {
    assert.ok(src.includes(marker), `missing marker: ${marker}`);
  }
});
