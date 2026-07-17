import assert from "node:assert/strict";
import test from "node:test";

import worker from "../src/index.js";

const ENV = {
  BRAVE_API_KEY: "brave-secret-fixture",
  NOUS_SEARCH_TOKEN: "worker-secret-fixture",
};

function request(path, init = {}) {
  return new Request(`https://search.example.com${path}`, init);
}

test("health is available without credentials", async () => {
  const response = await worker.fetch(request("/health"), ENV);
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), { status: "ok" });
});

test("search rejects missing or invalid bearer credentials before upstream fetch", async () => {
  let upstreamCalls = 0;
  const context = {
    fetch: async () => {
      upstreamCalls += 1;
      return new Response();
    },
  };

  for (const authorization of [undefined, "Bearer wrong-token"]) {
    const headers = authorization ? { authorization } : {};
    const response = await worker.fetch(request("/search?q=nous", { headers }), ENV, context);
    assert.equal(response.status, 401);
  }
  assert.equal(upstreamCalls, 0);
});

test("search calls Brave with its secret header and returns capped normalized results", async () => {
  const calls = [];
  const context = {
    fetch: async (url, init) => {
      calls.push({ url: new URL(url), init });
      return Response.json({
        web: {
          results: [
            {
              title: "Nous result",
              url: "https://example.com/nous?canonicalCityId=aB3dE5fG7hI9jK1mN3pQ5rS7tV9xZ1",
              description: "A useful snippet",
              extra: "must not cross the boundary",
            },
            ...Array.from({ length: 10 }, (_, index) => ({
              title: index === 0 ? "t".repeat(400) : `Result ${index}`,
              url:
                index === 0
                  ? `https://example.com/${"u".repeat(3000)}`
                  : `https://example.com/${index}`,
              description: "x".repeat(1500),
            })),
          ],
        },
      });
    },
  };
  const response = await worker.fetch(
    request("/search?q=phase%204+nous", {
      headers: { authorization: `Bearer ${ENV.NOUS_SEARCH_TOKEN}` },
    }),
    ENV,
    context,
  );

  assert.equal(response.status, 200);
  assert.equal(response.headers.get("cache-control"), "no-store");
  const body = await response.json();
  assert.equal(body.results.length, 8);
  assert.deepEqual(body.results[0], {
    title: "Nous result",
    url: "https://example.com/nous",
    snippet: "A useful snippet",
  });
  assert.equal(body.results[1].title.length, 300);
  assert.equal(body.results[1].url.length, 2048);
  assert.equal(body.results[1].snippet.length, 1200);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url.origin, "https://api.search.brave.com");
  assert.equal(calls[0].url.pathname, "/res/v1/web/search");
  assert.equal(calls[0].url.searchParams.get("q"), "phase 4 nous");
  assert.equal(calls[0].url.searchParams.get("count"), "8");
  assert.equal(calls[0].init.headers["X-Subscription-Token"], ENV.BRAVE_API_KEY);
  assert.equal(JSON.stringify(body).includes(ENV.BRAVE_API_KEY), false);
});

test("search validates query shape and does not call Brave", async () => {
  let upstreamCalls = 0;
  const context = {
    fetch: async () => {
      upstreamCalls += 1;
      return new Response();
    },
  };
  const headers = { authorization: `Bearer ${ENV.NOUS_SEARCH_TOKEN}` };

  assert.equal((await worker.fetch(request("/search", { headers }), ENV, context)).status, 400);
  assert.equal(
    (await worker.fetch(request(`/search?q=${"x".repeat(401)}`, { headers }), ENV, context))
      .status,
    400,
  );
  const tooManyWords = Array.from({ length: 51 }, () => "word").join(" ");
  assert.equal(
    (
      await worker.fetch(
        request(`/search?q=${encodeURIComponent(tooManyWords)}`, { headers }),
        ENV,
        context,
      )
    ).status,
    400,
  );
  assert.equal(upstreamCalls, 0);
});

test("search hides upstream errors and configuration secrets", async () => {
  const context = {
    fetch: async () => new Response(`upstream leaked ${ENV.BRAVE_API_KEY}`, { status: 429 }),
  };
  const response = await worker.fetch(
    request("/search?q=nous", {
      headers: { authorization: `Bearer ${ENV.NOUS_SEARCH_TOKEN}` },
    }),
    ENV,
    context,
  );
  const text = await response.text();

  assert.equal(response.status, 502);
  assert.equal(text.includes(ENV.BRAVE_API_KEY), false);
  assert.equal(text.includes(ENV.NOUS_SEARCH_TOKEN), false);
});

test("unknown paths and methods are rejected", async () => {
  assert.equal((await worker.fetch(request("/unknown"), ENV)).status, 404);
  assert.equal((await worker.fetch(request("/search?q=nous", { method: "POST" }), ENV)).status, 405);
});
