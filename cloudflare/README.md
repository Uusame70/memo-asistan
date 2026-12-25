# Memo Cloud (Cloudflare)

This folder is the first cloud-native migration track for Memo. It runs a Flask-compatible Python Worker, serves the browser UI from Worker Static Assets, and stores chat/settings/sites in Cloudflare D1.

## What is moved in this first migration slice

- Cloudflare Python Worker + Flask WSGI adapter.
- Browser-served frontend assets.
- Persistent chat history, saved sites, and voice preference in D1.
- Text chat, safe arithmetic, basic Turkish commands, browser-based speech recognition/speech synthesis.
- Existing desktop app remains untouched in the repository.

## Important feature differences

A Cloudflare Worker cannot control the user's local Windows desktop. The old `pyautogui`, `pygame`, `PyAudio`, `playsound`, `subprocess`, `ctypes`, and local `webbrowser` actions are not part of the cloud runtime. Those capabilities must be redesigned as browser-side, user-approved actions where a browser API exists. Native Windows actions (lock workstation, launch Notepad/Calculator, global hotword listening while the page is closed) cannot be provided by a website alone.

The old `web_analyzer.py` uses sockets, threads, and local filesystem reports. It is not imported by this Worker. A Cloudflare-compatible scanner needs a separate implementation using the Workers Fetch API and durable background processing (Queues/Workflows), plus bounded URL/redirect/SSRF controls. The current Web Analiz page is retained as a UI asset, but its scan API is not yet connected in this first slice.

## Cloudflare setup

1. Create a Cloudflare D1 database named `memo-cloud-db`.
2. Replace `REPLACE_WITH_D1_DATABASE_ID` in `wrangler.jsonc` with its actual database ID.
3. From this folder, install Node.js and `uv`, then run:
   ```bash
   uv sync
   uv run pywrangler d1 migrations apply memo-cloud-db --local
   uv run pywrangler dev
   ```
4. Apply the migration to the remote database before deployment:
   ```bash
   uv run pywrangler d1 migrations apply memo-cloud-db --remote
   uv run pywrangler deploy
   ```
5. Protect the production hostname with Cloudflare Access before using it with personal chat data. Do not expose the assistant publicly without authentication.

The exact CLI subcommand syntax may vary with the installed Wrangler/pywrangler version; verify with `uv run pywrangler --help` if a command is unavailable.

## Next migration milestones

1. Finish browser voice UX and migrate the remaining safe command rules.
2. Replace local-only computer actions with explicit browser actions (open links, search, download reports).
3. Port Web Analiz to Workers Fetch + Queues/Workflows and persist scan jobs/reports in D1/R2.
4. Add Cloudflare Access identity-aware user separation and per-user chat/settings.
5. Add automated tests and a preview deployment before switching production traffic.

## Development

```bash
uv sync
uv run pywrangler dev
```
