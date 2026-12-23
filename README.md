# TicketWatch

A weekly monitor for official ticket listings. It starts with **FVDED in the Park 2027** (July 9–11, Holland Park, Surrey BC). It sends Telegram alerts for changes and a weekly HTML email report, with prices in CAD and USD for one and two people. It runs on GitHub Actions within the free allowance, so it keeps working while your laptop is asleep.

## How it gets data (read this first)

FVDED tickets are sold through Front Gate, which is owned by Ticketmaster. Ticketmaster's Terms of Use forbid automated access to its sites without written permission. TicketWatch therefore **does not read the Front Gate pages**. It uses Ticketmaster's free **Discovery API**, which covers Front Gate listings.

| Data | Source | Label in alerts |
|---|---|---|
| New listings, tiers, presales, sale dates, on-sale status | Discovery API | as reported |
| Face-value price | Discovery API `priceRanges` | "face value" |
| Fees, tax and all-in totals | Fee model from your verified Dec 23 checkout (FMF fee $12 fixed, service fee as a share of base, 5% tax) | **"(est.)"** |
| USD | Bank of Canada daily rate (free, no key) | "USD estimate" |
| Layaway terms | Not available from the API | shown as unknown |

If you get written permission from Front Gate, the `generic_html` provider can read pages directly. It refuses to run until `page_access_permitted: true` and a `permission_note` are set in the event config.

Weekly sampling can miss short sales. Every alert shows the **observation time**, which may be later than the actual release time.

## One-time setup

1. **Repository:** `wooshoe/ticketwatch` (private). Under Settings → Billing → Budgets, set the Actions budget to **$0** so it can never incur charges. A weekly run uses about 3 minutes; GitHub Free includes 2,000 minutes a month for private repos.
2. **Ticketmaster API key:** register at <https://developer.ticketmaster.com/>, create an app, and copy its *Consumer Key*.
3. **Telegram:**
   1. On your iPhone, open Telegram and message [@BotFather](https://t.me/BotFather). Send `/newbot`, follow the prompts, and copy the token.
   2. Open your new bot, tap **Start** and send it any message.
   3. In a browser, open `https://api.telegram.org/bot<TOKEN>/getUpdates`. Your chat ID is the number at `"chat":{"id":...`. Keep this URL private, because it contains your token.
   4. Turn on notifications for the bot chat in iOS Settings → Telegram.
4. **Email:** use an account with SMTP access and an app password. For Gmail: turn on 2-Step Verification, create an app password at <https://myaccount.google.com/apppasswords>, and use host `smtp.gmail.com` with port `587` (STARTTLS) or `465` (implicit TLS). Port 465 uses implicit TLS; any other port uses STARTTLS. Unencrypted SMTP is never used.
5. **Secrets:** add each value under repo **Settings → Secrets and variables → Actions → New repository secret**. Never paste them in chat or commit them.

   | Secret | Example |
   |---|---|
   | `TICKETMASTER_API_KEY` | consumer key |
   | `TELEGRAM_BOT_TOKEN` | `123456:ABC...` |
   | `TELEGRAM_CHAT_ID` | `987654321` |
   | `SMTP_HOST` / `SMTP_PORT` | `smtp.gmail.com` / `587` |
   | `SMTP_USERNAME` / `SMTP_APP_PASSWORD` | your address / app password |
   | `EMAIL_FROM` / `EMAIL_TO` | sender / recipients (comma-separated) |

6. **Verify, in this order.** Go to **Actions → TicketWatch monitor → Run workflow**.
   1. `mode = dry-run`: confirms the key works and FVDED listings are found. Nothing is written or sent.
   2. `mode = test-notifications`: you should receive a labelled 🧪 TEST on Telegram and a `[TEST]` email.
   3. `mode = check`: the first live run. It sets the baseline, commits files under `data/fvded_2027/`, and sends a Telegram alert only for passes that aren't in your reference list.
7. After that, it runs automatically every **Monday at 9:15 AM Pacific**, with daylight saving handled by GitHub's `timezone:` field.

## Local use

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
PYTHONPATH=src python -m pytest -q                       # offline tests (no secrets, no network)
PYTHONPATH=src python -m ticketwatch --mode dry-run      # needs TICKETMASTER_API_KEY in env
PYTHONPATH=src python -m ticketwatch --mode status       # health, last success, undelivered messages
PYTHONPATH=src python -m ticketwatch --mode test-notifications
PYTHONPATH=src python -m ticketwatch --mode check --event fvded_2027
```

Local secrets go in `.env`, which is git-ignored (copy `.env.example`). Export them before running.

## Modes

| Mode | Writes history | Sends | Notes |
|---|---|---|---|
| `check` (scheduled) | yes | Telegram for changes; weekly email always | Unchanged weeks produce an email only |
| `check` (manual) | yes | Telegram plus one alert email if there are changes | Never repeats the weekly digest |
| `dry-run` | **no** | **no** | Prints what would be sent |
| `test-notifications` | no | labelled test on both channels | Isolated from real history |
| `status` | no | no | Local only |

## What triggers an alert

New passes (single-day, two-day including Fri+Sun, weekend), new tiers, announcements, presales, sale-date changes, promotions, price increases and decreases, fee or tax changes with a flat total, payment-plan changes, sold-out (only with positive evidence), restocks, confirmed removals, provider or domain changes, and listings missing for 2 complete runs (labelled as not confirmed removed). Exchange-rate moves alone never trigger an alert, because prices are compared in CAD.

Failures: after retries, the **first** failed run sends a ⚠️ alert with the error, the last verified time and a fix. A 🔵 recovery alert follows the next success. A failed or partial check never counts as a sale, removal or price change; the last verified values are kept.

## Data

Everything is committed to this private repo by the workflow, using the built-in `GITHUB_TOKEN` with `contents: write` only. Those commits don't trigger new runs.

```
data/<event_id>/latest.json          verified current state per offer
data/<event_id>/history.csv          every observation (opens in Excel)
data/<event_id>/changes.csv          every detected change, unique IDs
data/<event_id>/exchange_rates.csv   Bank of Canada rate history
data/<event_id>/notifications.json   pending/sent status per channel
data/<event_id>/health.json          last success, failure streak, last error
reports/<event_id>/*.png             charts (after 2+ observations)
```

Writes are atomic. Messages are saved as pending before sending and marked sent afterward, so a failed channel retries on the next run without resending the channel that already worked. Pushes rebase onto newer data rather than overwriting it. No secrets or chat IDs are written to these files.

## Adding an event

Copy `config/events/example_event.yaml` to `config/events/<event_id>.yaml`. Then set the dates, timezone, `provider_options.keyword`/`country_code`/`source`, `approved_domains` and `source_currency`, and set `enabled: true`. If the event is listed on Ticketmaster, Front Gate, Universe or TM Resale, no code is needed. Run a `dry-run` with `event_id` set to check the match.

A new provider needs code (a class in `src/ticketwatch/providers/` implementing `fetch()`) when the site has its own API, or when it allows reading pages but its layout can't be described with CSS selectors.

## Changing the schedule

Edit the cron in `.github/workflows/monitor.yml`. For daily checks, use `'15 9 * * *'`; usage stays well within the free allowance. Note that GitHub can delay scheduled runs at busy times, and it disables schedules in repos with no activity for 60 days. The weekly data commits count as activity.

## Troubleshooting

- **Run marked failed:** open the run log. The `Mark incomplete runs` step fails whenever a source or a delivery failed, and data is still committed.
- **Missed runs:** check the Actions tab for gaps. `health.json` → `last_success` shows the last good check.
- **Undelivered messages:** `--mode status` shows the count, and `notifications.json` holds each channel's `last_error`. They retry automatically on the next run, up to 10 attempts.
- **"returned no matching listings":** the API answered but found nothing for the keyword. Try `keyword: FVDED in the Park` or remove `source`.
- **401 from the API:** the `TICKETMASTER_API_KEY` secret is wrong or expired.

See `docs/feasibility.md` for the source review and its limits.
