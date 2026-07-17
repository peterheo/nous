const BRAVE_SEARCH_URL = "https://api.search.brave.com/res/v1/web/search";
const MAX_QUERY_CHARACTERS = 400;
const MAX_QUERY_WORDS = 50;
const MAX_RESULTS = 8;

function json(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "cache-control": "no-store",
      "content-type": "application/json; charset=utf-8",
    },
  });
}

function equalSecret(left, right) {
  const encoder = new TextEncoder();
  const leftBytes = encoder.encode(left);
  const rightBytes = encoder.encode(right);
  let difference = leftBytes.length ^ rightBytes.length;
  const length = Math.max(leftBytes.length, rightBytes.length);
  for (let index = 0; index < length; index += 1) {
    difference |= (leftBytes[index] ?? 0) ^ (rightBytes[index] ?? 0);
  }
  return difference === 0;
}

function authorized(request, token) {
  const header = request.headers.get("authorization") ?? "";
  const expected = `Bearer ${token ?? ""}`;
  return Boolean(token) && equalSecret(header, expected);
}

function clipped(value, maximum) {
  return typeof value === "string" ? value.slice(0, maximum) : "";
}

function normalizedUrl(value) {
  if (typeof value !== "string") {
    return "";
  }
  try {
    const url = new URL(value);
    if (url.protocol !== "https:" && url.protocol !== "http:") {
      return "";
    }
    // Search-provider tracking and canonical IDs are not needed by Nous and
    // can resemble credentials to the high-entropy detector.
    url.search = "";
    url.hash = "";
    return clipped(url.toString(), 2048);
  } catch {
    return "";
  }
}

function normalizeResults(payload) {
  const results = Array.isArray(payload?.web?.results) ? payload.web.results : [];
  return results.slice(0, MAX_RESULTS).map((result) => ({
    title: clipped(result?.title, 300),
    url: normalizedUrl(result?.url),
    snippet: clipped(result?.description, 1200),
  }));
}

export default {
  async fetch(request, env, context = {}) {
    const url = new URL(request.url);

    if (request.method !== "GET") {
      return json({ error: "method_not_allowed" }, 405);
    }
    if (url.pathname === "/health") {
      return json({ status: "ok" });
    }
    if (url.pathname !== "/search") {
      return json({ error: "not_found" }, 404);
    }
    if (!env?.BRAVE_API_KEY || !env?.NOUS_SEARCH_TOKEN) {
      return json({ error: "service_unavailable" }, 503);
    }
    if (!authorized(request, env.NOUS_SEARCH_TOKEN)) {
      return json({ error: "unauthorized" }, 401);
    }

    const query = (url.searchParams.get("q") ?? "").trim();
    const wordCount = query ? query.split(/\s+/u).length : 0;
    if (
      !query ||
      query.length > MAX_QUERY_CHARACTERS ||
      wordCount > MAX_QUERY_WORDS
    ) {
      return json({ error: "invalid_query" }, 400);
    }

    const braveUrl = new URL(BRAVE_SEARCH_URL);
    braveUrl.searchParams.set("q", query);
    braveUrl.searchParams.set("count", String(MAX_RESULTS));
    braveUrl.searchParams.set("safesearch", "strict");
    const upstreamFetch = context.fetch ?? globalThis.fetch;

    let response;
    try {
      response = await upstreamFetch(braveUrl, {
        headers: {
          Accept: "application/json",
          "X-Subscription-Token": env.BRAVE_API_KEY,
        },
      });
    } catch {
      return json({ error: "upstream_unavailable" }, 502);
    }
    if (!response.ok) {
      return json({ error: "upstream_unavailable" }, 502);
    }

    let payload;
    try {
      payload = await response.json();
    } catch {
      return json({ error: "upstream_invalid_response" }, 502);
    }
    return json({ results: normalizeResults(payload) });
  },
};
