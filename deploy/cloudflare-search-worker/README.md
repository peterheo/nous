# Nous Cloudflare Search Worker

This dependency-free Worker implements Nous's ratified `GET /search?q=...` provider contract and
proxies bounded queries to Brave Search API. The Brave key stays in a Cloudflare Worker secret;
Nous receives only normalized title, URL, and snippet fields.

## Test

```bash
npm test
```

## Deploy

From this directory, authenticate Wrangler and create both secrets. Obtain `BRAVE_API_KEY` from the
Brave Search API dashboard. Generate `NOUS_SEARCH_TOKEN` locally; it is the only search credential
also stored on the Mac.

```bash
npx wrangler login
npx wrangler secret put BRAVE_API_KEY
```

Generate the Worker token once, send it to Wrangler over standard input, and save that same value to
Keychain without printing it:

```zsh
TOKEN="$(openssl rand -hex 32)"
printf '%s' "$TOKEN" | npx wrangler secret put NOUS_SEARCH_TOKEN
/usr/bin/security add-generic-password -U -a "$USER" \
  -s "nous-harness/web_search" -w "$TOKEN"
unset TOKEN
npx wrangler deploy
```

Wrangler prints an exact `*.workers.dev` hostname after deployment. Configure it separately from the
existing reminder adapter and add both exact hosts to the allowlist:

```toml
[egress]
enabled = true
allowed_hosts = [
  "nous-search.example.workers.dev",
  "peter-sys.example.ts.net",
]

[providers]
search_host = "nous-search.example.workers.dev"
reminder_host = "peter-sys.example.ts.net"
```

Restart Nous after changing configuration. Verify the Worker without exposing the secret in shell
history:

```zsh
curl --fail-with-body -sS https://nous-search.example.workers.dev/health
read -r -s "TOKEN?Worker bearer token: "
printf '\n'
curl --fail-with-body -sS \
  -H "Authorization: Bearer $TOKEN" \
  --get --data-urlencode "q=Nous agent" \
  https://nous-search.example.workers.dev/search
unset TOKEN
```

`/health` is public and returns only `{"status":"ok"}`. Search responses use `Cache-Control:
no-store`; Worker observability is disabled. Do not put either secret in `.dev.vars`, `.env`, Git,
Nous configuration, command arguments, logs, or chat.
