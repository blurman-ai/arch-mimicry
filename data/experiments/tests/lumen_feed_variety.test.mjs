import { test } from "node:test";
import assert from "node:assert/strict";
import {
  declutterBatch,
  isExcludedTitle,
  normalize,
  pickUnvisitedPage,
  seriesKeyOf,
} from "../src/lib/cma.js";

const makeRecord = (id, title, artist = "Artist A") => ({
  id,
  title,
  creators: [{ description: artist }],
  creation_date: "1890",
  technique: "Oil on canvas",
  type: "Painting",
  culture: ["France"],
  images: { web: { url: `https://example.test/${id}.jpg`, width: 800, height: 1000 } },
});

test("isExcludedTitle filters text-only and blank manuscript folios", () => {
  assert.equal(isExcludedTitle("Page from Tales of a Parrot (Tuti-nama): text page"), true);
  assert.equal(isExcludedTitle("Page from Tales of a Parrot (Tuti-nama): text page (blank)"), true);
  assert.equal(isExcludedTitle("Blank Leaf from a Sketchbook"), true);
  assert.equal(isExcludedTitle("Agra. The Fort"), false);
  assert.equal(isExcludedTitle("The Little Cavaliers"), false);
});

test("normalize drops blank/text folios and missing images", () => {
  const out = normalize([
    makeRecord(1, "Agra. The Fort"),
    makeRecord(2, "Page from Tales of a Parrot (Tuti-nama): text page"),
    { id: 3, title: "No image work", images: {} },
  ]);
  assert.deepEqual(
    out.map((a) => a.id),
    [1],
  );
});

test("seriesKeyOf groups multi-folio manuscripts and colon series", () => {
  assert.equal(
    seriesKeyOf({ title: "Page from Tales of a Parrot (Tuti-nama): The Parrot Speaks" }),
    "page from tales of a parrot (tuti-nama)",
  );
  assert.equal(
    seriesKeyOf({ title: "Page from Tales of a Parrot (Tuti-nama): Khujasta" }),
    "page from tales of a parrot (tuti-nama)",
  );
  assert.equal(seriesKeyOf({ title: "Agra. The Fort" }), null);
});

test("declutterBatch caps consecutive manuscript series and keeps index 0 when preserveFirst is true", () => {
  const arts = normalize([
    makeRecord(10, "Agra. The Fort", "Photoglob"),
    makeRecord(11, "Page from Tuti-nama: Scene 1", "Mughal"),
    makeRecord(12, "Page from Tuti-nama: Scene 2", "Mughal"),
    makeRecord(13, "Page from Tuti-nama: Scene 3", "Mughal"),
    makeRecord(14, "Page from Tuti-nama: Scene 4", "Mughal"),
    makeRecord(15, "The Little Cavaliers", "Daubigny"),
    makeRecord(16, "Water Lilies", "Monet"),
    makeRecord(17, "Still Life", "Cezanne"),
  ]);

  const out = declutterBatch(arts, { preserveFirst: true, rng: () => 0.5 });
  assert.equal(out[0].id, 10, "index 0 must stay pinned for LCP preload");
  const tutiCount = out.filter((a) => a.title.includes("Tuti-nama")).length;
  assert.equal(tutiCount, 1, "at most 1 work per series in a diverse batch");
});

test("declutterBatch avoids consecutive works by the same named artist", () => {
  const arts = normalize([
    makeRecord(1, "Work 1", "Monet"),
    makeRecord(2, "Work 2", "Monet"),
    makeRecord(3, "Work 3", "Degas"),
    makeRecord(4, "Work 4", "Cezanne"),
  ]);
  const out = declutterBatch(arts, { preserveFirst: false, rng: () => 0 });
  for (let i = 1; i < out.length; i++) {
    assert.notEqual(out[i].artist_display, out[i - 1].artist_display);
  }
});

test("pickUnvisitedPage counts visited pages per type, not globally", () => {
  const visited = new Set([
    "Painting:0",
    "Painting:1",
    "Painting:2",
    "Painting:3",
    "Painting:4",
    "Painting:5",
    "Tapestry:0",
    "Tapestry:1",
    "Tapestry:2",
  ]);
  // Tapestry has maxPage=4; global visited.size is 9 (>4), yet page 3 is unvisited!
  const chosen = pickUnvisitedPage("Tapestry", 4, visited, () => 0);
  assert.equal(chosen, 3);
});
