# CORTEX (multi-agent, bash-only, Linux/WSL2)

CORTEX runs **agents** on one shared engine. Today: **Revan** (general: coding, automation, research) and **Orion** (business: Facebook page, customers, orders). Web UI (FastAPI + polling) and a terminal client (`cli.py`) share the same chats.
No approval step except `sudo`: run it on a dedicated/isolated machine.

## The rule: agents differ only by prompt and model
Every agent runs on the same engine (`shared/agent.py`) with the same tools, skills, scripts, modules, memory and execution power.
An agent is a folder with two files, nothing else:
```
orion/agent.json   {"name": "Orion", "role": "...", "color": "#0061A4", "default": false}
orion/prompt.md    its system prompt; {{CORE}} pulls in shared/prompts/core.md (the common operating rules)
```
- **Model/combo:** `OMNIROUTE_MODEL_<FOLDER IN CAPITALS>` (e.g. `OMNIROUTE_MODEL_ORION`), falling back to `OMNIROUTE_MODEL`.
- **Add a new agent:** create `<key>/agent.json` + `<key>/prompt.md` (+ optionally `OMNIROUTE_MODEL_<KEY>`). It appears in the UI picker and the CLI and inherits everything in `shared/` and every module. No other file changes.
- Revan can do business tasks too (the business tools and rules are in its prompt through the module), and Orion can do everything Revan does.

## Shared resources (`shared/`) — plug and play
| What | Where | How it reaches every agent |
|---|---|---|
| Tools | `shared/tools/*.py` | every `@tool` in this package is registered automatically; drop a file in, all agents get it |
| Skills | `shared/skills/<name>/skill.md` (+ `<module>/skills/`) | listed in every prompt, loaded with `read_skill` |
| Scripts | `shared/scripts/` | `$SCRIPTS_DIR` for every agent (run, never edit) |
| Common rules | `shared/prompts/core.md` | included in each agent prompt through `{{CORE}}` |
| Engine, memory, LLM loop, chats | `shared/agent.py`, `memory.py`, `llm.py`, `chat.py`, `runner.py` | one implementation for all agents |
| Discovery | `shared/agents.py`, `shared/modules.py` | find agent and module folders at startup |

## Modules (`business/`)
A module is a folder with a `module.json`. It plugs into the whole system without editing core code:
```
{"name": "business", "tools": "tools", "router": ["fb_trigger:fb_router", "orders_api:orders_router"], "prompt": "prompt.md",
 "skills": "skills", "public_paths": ["/webhook"], "customer_tools": [ ... ]}
```
- `tools`: package whose import registers its tools (available to **all** agents)
- `router`: FastAPI router mounted by `main.py`
- `prompt`: text appended to **every** agent prompt (so any agent knows the module's tools and rules)
- `skills`: extra skills folder · `public_paths`: paths reachable from the internet · `customer_tools`: tools allowed in customer-facing turns

### Business module (Facebook)
`business/` holds the shop tools, the data and the Messenger webhook (`fb_trigger.py`). See `business/data/README.md` for the data layout and `business/CONNECTION_GUIDE.md`, `DEPLOYMENT_GUIDE.md`, `WEBHOOK_CALLBACK_URL.md`, `CLOUDFLARED_FIX.md`.
- **Customer memory:** one Markdown file per customer, named by the Meta PSID (`data/customers/<psid>.md`): profile, contact, preferences, traits, owner-granted special terms, pending order draft, past orders, notes, change log. The model gets a one-line memory status every turn and reads the file and the last 5-10 chats (`get_customer_memory`, `get_recent_chats`) only when needed (a break in the chat, yes/ok replies, price or offer talk, order or contact details; patterns in `data/config/memory_triggers.json`). Facts are saved at once with `update_customer_memory`; only the owner can grant discounts (`set_customer_terms`). Writes are atomic and locked per customer; hand edits survive.
- **Orders:** `place_order` takes product codes and quantities; the server prices them (catalog + the customer's special terms + `config/pricing.json`), checks and takes the stock, saves one row in `data/orders/orders.csv`, writes the order into the customer's file, sends a receipt (template `config/receipt.<lang>.txt`) into the customer's chat and pushes the order live to the admin dashboard (**Orders** button in the web UI: unread badge, toast, status buttons, receipt, customer file). The same basket confirmed twice returns the existing order.
- **Pictures from customers** are read first: a barcode scanner (pyzbar, OpenCV, or the `zbarimg` command; any one is enough), and OCR (`ocr` tool) when no catalog product was identified. The result reaches the model as an `[image analysis]` line. Barcode value = the product `code` in `products.csv`. OpenCV reads EAN/UPC and QR; install `pyzbar` + the zbar library (`apt install libzbar0` / `pkg install zbar`) for Code 128 and more.
- **Product pictures:** `fb_send_image` takes a product `code` and uploads the file `data/products/images/<code>.jpg|png|webp` directly (`<code>_1.jpg` also works). `python -m business.import_images` downloads the URLs in the `image` column into that folder.
- **CSV row by row:** `csv_read_rows` pages through `products` (everyone) or `orders` (owner) 25 rows at a time; the catalog code reads the file as a stream.
- **Facebook Page (owner only):** `fb_get_feed` (scroll with `after`), `fb_get_comments`, `fb_create_post` (optionally with a product picture), `fb_comment`. The Page token needs `pages_read_engagement`, `pages_manage_posts`, `pages_manage_engagement`.
- **Reliability:** a tool call the provider rejects is retried with a correction; an empty or invisible-space reply is re-asked; a failed customer turn is retried once, then the customer gets `config/fallback.json` text and the dashboard shows an alert. Customer turns use a prompt without bash.
- **Tests:** `python tests/replay_logs.py` (offline, 128 checks, runs in a temporary copy) and `NODE_PATH=<dir with jsdom> node tests/ui_smoke.js`.
- A customer message hits `POST /webhook`; Facebook gets its answer at once and a background worker runs one turn of **Orion** (change with `FB_AGENT`), one chat per customer (PSID), and sends the final answer to Messenger.
- **Customer turns get only `customer_tools` (no bash).** Customer text is untrusted input, so it can never reach `run_command`. The owner's turns (web UI, CLI, `/api/fb-owner`) have every tool.
- Duplicate deliveries (`mid`) and echo messages are ignored; `FB_APP_SECRET` (optional) verifies `X-Hub-Signature-256`.
- **Tunnel guard:** requests that arrive through a Cloudflare tunnel can only reach `public_paths` (`/webhook`). The UI and the agent API stay local. `ALLOW_PUBLIC_UI=1` turns this off (do not, unless you know why).

## Run
```
cp .env.example .env     # fill in the values
./start.sh               # activates ~/revan/pkg/bin venv, starts OmniRoute + the app
python main.py           # app only (web UI on 0.0.0.0:8000)
python cli.py            # terminal client (python cli.py --help; -a orion; /agent orion)
```
`start.sh` options: `VENV_BIN` (default `~/revan/pkg/bin`), `OMNIROUTE_CMD` (default `omniroute`), `OMNIROUTE_LOG`, `OMNIROUTE_WAIT`.

## .env
Required keys stop startup with `Missing X in .env`. Values in `.env` override shell variables. See `.env.example`.
Fixed in `shared/settings.py`: host `0.0.0.0`, port `8000`, workspace `./workspace`, request timeout `900` s, chunk size `14000` chars, large-input limit `22000` tokens, sudo wait `1800` s.

## UI
- **Agent picker** next to the input chooses who answers the next message; a chat remembers its last agent, and the sender name/colour is shown per turn. Context summaries are shared, so you can switch agents inside one chat.
- Thinking box (collapsible) and Reasoning box; themes Classic / Forest / Blue; no streaming connection: the page polls `GET /api/events` and the final answer fades in word by word.
- Delete button for chats and workspace files; "Latest" button while you read older output; PDF preview.

## Turns
- Plain (non-streaming) model requests in a worker thread; Stop closes the connection.
- A reply with only thinking is nudged twice; a reply cut by the token limit is continued up to 3 times; invalid tool JSON goes back to the model as an error.
- A turn runs in a background thread and is saved even if the browser disconnects. One turn per chat at a time.
- Turn memory has no model: each finished turn is a short summary (real tool log + clipped reply), shared by all agents in that chat.

## Sudo
A command containing `sudo` (or failing with "a password is required") pauses the turn and shows a card: password (empty = passwordless), Allow / Deny, optional "remember for this chat" (memory only). Deny returns `exit_code: -998`. The password goes through `SUDO_ASKPASS` using a 0600 temp file deleted after the command and is never written to the chat log. Stop ends the wait. The CLI asks on the terminal.

## Sessions and files
- Every chat has its folder `workspace/chat/<id>/` (the agent's cwd) with its files, threads and summaries; Facebook customers get their own chat each.
- `shared/scripts/`: ready-made scripts for all agents: run them, do not edit them; copy a failing one into the chat folder and edit the copy. Bash gets `$CHAT_DIR`, `$SCRIPTS_DIR`, `$WORKSPACE`.
- Attach button uploads into the current chat folder (`POST /api/upload`, 50 MB max).

## Tools
Every tool input schema is normalized by `strict_schema()` in `shared/tools/base.py`: root object, `additionalProperties: false` everywhere, primitive-only enums. `ocr(path, prompt, page)` reads an image or one PDF page through the vision model.

## Skill mode
`shared/skills/<name>/skill.md`: front matter with `name` and `description` (max 2 lines), then the body. The prompt lists `name: description` for every skill; `read_skill(name)` loads it, `list_skills` re-scans. Folders starting with `_` are ignored.

## Large inputs (above 22k tokens)
`large_open(path, job)` → `large_read(job, n)` one chunk at a time → `large_note(job, n, note)` (the agent writes the note) → `large_merge(job)`. PDFs need `pdftotext` (poppler-utils).

## CLI
`python cli.py` · `-s <id>` continue a chat · `-a <agent>` choose the agent · `-p "task"` one-shot · `--list` · `-v` · `--no-color`.
In chat: `/new /agent <name> /sessions /use <id|n> /files /help /quit`; Ctrl-C stops the running turn.

## Layout
See `structure.txt`.
