# telegram-photo-calendar-bot

A Telegram bot that reads **handwritten schedule photos** and turns them into a shared calendar — using RapidOCR + Claude (haiku/opus) in a hybrid pipeline.

## Architecture

```
Photo → RapidOCR (local, CPU) → Claude LLM (structured parse) → JSONL ledger
Text command → Claude LLM (intent parse) → JSONL ledger
JSONL ledger → ICS / XLSX export + push reminders
```

- **OCR stage**: [RapidOCR](https://github.com/RapidAI/RapidOCR) (PP-OCR onnx, no AVX2 needed) extracts glyph text from the photo
- **LLM stage**: the local `claude` CLI (Claude subscription auth) structures the text into calendar events
- **Consensus voting**: the image is parsed `image_passes` times in parallel; disagreements are flagged `❓` for human review
- **Storage**: append-only JSONL ledger (`data/events.jsonl`); current state is reconstructed by folding ops — no in-place edits, no data loss
- **Export**: `.ics` (Apple Calendar / Google Calendar) and `.xlsx` month-grid

## Requirements

- Python 3.10+
- [`claude` CLI](https://docs.anthropic.com/en/docs/claude-code) installed and authenticated (uses your Claude subscription — no separate `ANTHROPIC_API_KEY` needed)
- A Telegram bot token from [@BotFather](https://t.me/BotFather)
- Optional (for OCR): `pip install rapidocr_onnxruntime pillow`
- Optional (for XLSX export): `pip install openpyxl`
- Optional (for Traditional Chinese normalization): `pip install opencc-python-reimplemented`
- Required (for config): `pip install pyyaml`

## Setup

### 1. Create your bot via @BotFather

```
/newbot
```

Copy the token you receive.

### 2. Configure secrets

```bash
cp secrets.yaml.example secrets.yaml
# Edit secrets.yaml and paste your BotFather token
```

### 3. Configure the bot

```bash
cp config.yaml.example config.yaml
# Edit config.yaml:
#   - Set trigger.mode (command / mention_or_reply / all)
#   - Add known_terms (names/places that appear in your handwritten calendars)
#   - Adjust reminders settings
```

### 4. Add the bot to your group and capture IDs

Add your bot to a Telegram group, then @mention it once. Then run:

```bash
python3 setup_capture_chatid.py
```

This writes `bot_id`, `bot_username`, and `group_chat_id` into `config.yaml` automatically.

### 5. Test with dry_run

In `config.yaml`, keep `dry_run: true`. Run:

```bash
python3 bot.py
```

Send a test message like `/cal 下週三晚上七點全家聚餐` in your group. Verify the bot parses it correctly.

### 6. Go live

Set `dry_run: false` in `config.yaml`. The bot will now actually send messages.

## Usage

| Action | How |
|---|---|
| Add event | `/cal 下週三晚上七點全家聚餐` |
| Add from photo | Send a photo of a handwritten calendar (with `/cal` caption or as a reply to the bot) |
| List upcoming | `/cal 這週有什麼` |
| Export | `/cal 匯出` (sends .ics + .xlsx) |
| Cancel event | `/cal 取消週三聚餐` |
| Update event | `/cal 把週三聚餐改到晚上八點` |

When a photo is parsed, the bot shows a preview and asks for confirmation before saving. You can edit individual entries before confirming.

## Running as a service (systemd)

```bash
cp telegram-photo-calendar-bot.service ~/.config/systemd/user/
# Edit the file: set WorkingDirectory and ExecStart to your actual paths
systemctl --user daemon-reload
systemctl --user enable --now telegram-photo-calendar-bot
```

## Running reminders from cron

```bash
# Every hour, check for due reminders
0 * * * *  cd /path/to/telegram-photo-calendar-bot && python3 reminders.py
```

Or rely on the bot's built-in periodic scan (configured via `reminders.check_seconds` in config.yaml).

## Tests

```bash
pip install pytest
python3 -m pytest tests/ -q
```

70 tests; all pass without a live Telegram token (claude CLI calls are mocked).

## Project structure

```
bot.py              — long-poll loop, trigger gate, dispatch, photo handler
nlu.py              — LLM-based intent parsing and image consensus voting
ocr.py              — RapidOCR wrapper (local CPU OCR, no AVX2 required)
calendar_store.py   — append-only JSONL ledger
export.py           — ICS + XLSX export
reminders.py        — due-reminder scan + daily digest
telegram_io.py      — Telegram Bot API (stdlib urllib, no extra deps)
schema_guard.py     — output-side schema validation (security boundary)
zh.py               — Traditional Chinese normalization + annotation resolver
setup_capture_chatid.py — one-shot setup to capture group/bot IDs
config.yaml.example — annotated configuration template
secrets.yaml.example — token template (never commit secrets.yaml)
tests/              — 70 pytest tests (all runnable without live credentials)
```

## Security notes

- The bot token lives only in gitignored `secrets.yaml` — never in `config.yaml` or source code
- The `claude` CLI is invoked with `--disallowedTools` to block all tools when processing untrusted input (Telegram messages, OCR text) — prevents prompt injection from running commands
- NLU output is validated against a strict JSON schema before any calendar write (rejects oversized/injected content in free-text fields)

## License

MIT
