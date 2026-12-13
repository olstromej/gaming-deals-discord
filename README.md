# gaming-deals-discord

Posts **new** Steam and PlayStation deals to a Discord channel. A run that finds nothing new sends no message. There is no daily "nothing new" post.

The channel this is aimed at is mostly PS5 players, so PlayStation Plus Essential games and PS5 store deals are listed ahead of Steam sales. It runs on your machine or in GitHub Actions. It does not call an AI model, and every source it uses is public and keyless.

## What it posts

Each item is one Discord embed:

- title
- platform
- price and discount
- how long it lasts, when the source actually says
- store or announcement link
- image

Messages are sent in batches of up to 10 embeds. Mentions are turned off (`allowed_mentions` is `{"parse": []}`). The bot waits between batches and backs off when Discord returns HTTP 429.

## Sources

Prices below are the US store. Checked against the live endpoints on 13 December 2026.

### Steam, temporarily free to keep

`https://store.steampowered.com/search/results/` with `maxprice=free`, `specials=1`, `hidef2p=1`, and `category1=998` (the Games category).

That is the same search the store uses. `specials=1` leaves out games that are permanently free to play. The games category leaves out DLC and packs. On 13 December 2026 this returned **no full games**. Two non-game packs were 100% off when the games filter was removed; those are ignored on purpose.

The search HTML does not include when the free offer ends, so these alerts omit the end time.

Free weekends are not included. They are not free to keep.

### Steam, big discounts

`https://api.steampowered.com/IStoreQueryService/Query/v1/` with no API key. This is the query the Steam storefront uses. The request asks for games only, US prices, and `min_discount_percent` set to your cutoff (default **75%**). Results are paged in alphabetical order (`sort=1`), which is what makes the pages repeatable. Each row includes the current price, the discount percent, and the discount end time.

Do not point this query at 100% off. Steam ignores `min_discount_percent: 100` and returns the whole catalog (on the order of 200,000 rows). The bot refuses that result. Free-to-keep games come only from the search above.

On 13 December 2026 the 75% query matched about 3,000 games. After you seed, only games that newly cross the cutoff are posted. A sale weekend can still be a lot of messages. Raise `min_discount_percent`, or set `max_posts_per_run`, if the channel should stay quieter. Items left past the cap stay unseen and go out on a later run, highest discount first.

The header image is Steam's public header URL for that app id (`.../steam/apps/<appid>/header.jpg`).

### PlayStation Plus Essential

The official PlayStation Blog category feed:

`https://blog.playstation.com/category/ps-plus/feed/`

Only posts titled **PlayStation Plus Monthly Games** are used. Those are the Essential-tier monthly games. **Game Catalog** posts are Extra and Premium, and they are ignored.

One embed is sent per game named in the title. The link is the blog post. The feed does not include PlayStation Store product URLs, so those links stay on the announcement. Platform labels (PS5, PS4) and images are taken from the article when it labels that game. The claim window is read from wording like "from Tuesday, December 1 to Monday January 4".

The feed only carries the latest posts (about ten, which is a few months of monthly games plus catalog posts). A run every six hours will see a new announcement while it is still in the feed. An announcement that has already scrolled off will not be detected.

These games require PlayStation Plus Essential. They are not free for people without the subscription.

### PlayStation Store, US

The public GraphQL endpoint the US store website calls, with no API key:

`https://web.np.playstation.com/api/graphql/v1/op?operationName=categoryGridRetrieve`

The category is the US **All Deals** grid, `3f772501-f6f8-49b7-abac-874a88ca4897` (`GMA_ALL_DEALS_(DYNAMIC)_2025`). With `x-psn-store-locale-override: en-us` it returns USD prices. On 13 December 2026 the first page matched the deals page (Madden NFL 27, Red Dead Redemption 2, Gran Turismo 7, and so on).

The persisted-query hash and the category id live in `config.json` because Sony changes them. If the query starts failing, the run stops and posts nothing.

Default filters:

- PS5, including cross-gen PS4 and PS5 games. PS4-only deals are skipped. Set `playstation.ps5_only` to `false` to include them.
- Full games, game bundles, and premium editions. Add-ons, costumes, and virtual currency are skipped.
- The same discount cutoff as Steam (default 75%).

This grid does not include a discount end time. Those alerts omit how long the deal lasts.

A product is treated as free to keep only when the store shows 100% off, or the discounted price is free while the base price is not. The separate free-to-play category is permanently free and is not used. There is no second public feed that reliably lists "claim it and keep it" PS Store giveaways beyond that price signal.

Not covered, because there is no stable public source wired up for them:

- PlayStation Plus Extra and Premium catalog additions, other than ignoring those blog posts
- the extra "save more with PS Plus" member price
- regions other than the US
- deals that are not in the All Deals grid

## Setup

Python 3.11 or newer. The bot itself has no third-party dependencies.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt   # pytest only; skip this if you are not running tests
cp .env.example .env
```

Put a Discord webhook in `.env`:

```bash
DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
```

Or, instead of a webhook, set both `DISCORD_BOT_TOKEN` and `DISCORD_CHANNEL_ID`. The bot needs permission to send messages in that channel. If both a webhook and a bot token are set, the webhook is used.

`.env` is gitignored. Do not commit it.

Then:

```bash
python -m deals_bot --dry-run
python -m deals_bot --seed
python -m deals_bot
```

`--dry-run` prints what would be posted and does not write state or call Discord.

`--seed` records everything currently live as already seen and posts nothing. Do this once before the first real run. A real run with an unseeded state file exits without posting, so the channel does not get every current 75% off game at once.

Run the commands from the repository root so `config.json` and `state/seen.json` resolve.

## Config

`config.json`:

| Setting | Default | Meaning |
| --- | --- | --- |
| `min_discount_percent` | `75` | Minimum discount for paid Steam and PS Store deals. Free-to-keep games and PS Plus monthly games are always eligible. `100` means those two only; the Steam query is not asked for 100% off. |
| `max_posts_per_run` | `0` | `0` posts every new item. A positive number posts that many (PS Plus, then free games, then the steepest PS5 deals, then Steam) and leaves the rest for the next run. |
| `state_path` | `state/seen.json` | Where seen items are stored. |
| `request_pause_seconds` | `0.2` | Pause between store pages. |
| `discord.batch_size` | `10` | Embeds per Discord message. Discord's limit is 10. |
| `discord.pause_seconds` | `2` | Pause between messages so a burst stays near 30 requests a minute. HTTP 429 uses `Retry-After`. |
| `steam.country` | `US` | Store country. Prices follow this. |
| `steam.language` | `english` | Store language. |
| `steam.page_size` | `100` | Games per Steam query page (1–100). |
| `playstation.locale` | `en-us` | PlayStation Store locale. |
| `playstation.deals_category_id` | US All Deals id | Category grid id. |
| `playstation.graphql_sha256` | current hash | Persisted-query hash for `categoryGridRetrieve`. |
| `playstation.feed_url` | PS Plus category RSS | Blog feed for monthly games. |
| `playstation.ps5_only` | `true` | Skip PS4-only store deals. |
| `playstation.classifications` | full game, bundle, premium edition | Product types that can alert. |

Environment variables override the file: `MIN_DISCOUNT_PERCENT`, `MAX_POSTS_PER_RUN`, `STATE_PATH`, `DEALS_CONFIG`. Flags override those: `--min-discount`, `--max-posts`, `--state`, `--config`.

An item is "the same" as one already seen when the platform id, the discount, and (for Steam) the sale end timestamp match. A deeper discount, or a Steam sale with a new end time, can alert again.

## State file

Seen items are stored in `state/seen.json`. The file starts unseeded (`"seeded": false`). `--seed` sets that flag and records the current items.

GitHub Actions **commits this file back to the branch** after a seed or after new items are posted. The Actions cache is not used. GitHub can evict a cache at any time, and an evicted cache would make every current deal look new.

A source that fails (HTTP error, a PlayStation hash Sony has rotated, a nonsense Steam row count) aborts the run before anything is posted or recorded. A Discord failure after some messages were accepted records only those, so they are not sent twice.

## GitHub Actions

`.github/workflows/tests.yml` runs pytest on push and on pull requests.

`.github/workflows/deals.yml` runs every 6 hours (`17 */6 * * *`) and can also be started by hand.

1. Add the repository secret `DISCORD_WEBHOOK_URL` (or `DISCORD_BOT_TOKEN` and `DISCORD_CHANNEL_ID`).
2. On the Actions tab, run **Deal alerts** once with the mode set to **seed**. That commits `state/seen.json` and posts nothing.
3. Later scheduled runs post only new items and commit the updated state file.

Until that seed has been committed, the scheduled run exits on purpose and posts nothing.

The default branch has to allow GitHub Actions to push. The workflow uses `GITHUB_TOKEN` with `contents: write`.

### Scheduled workflows and 60 days of inactivity

GitHub disables scheduled workflows after 60 days without repository activity (commits, issues, or pull requests). Turning a workflow on does not count, and a disabled schedule does not turn itself back on. You re-enable it from the Actions tab.

`.github/workflows/keepalive.yml` commits a timestamp to `.github/keepalive` on the first day of each month, which is repository activity. Deal-state commits also count, but a quiet stretch with no new deals would not. The keepalive only helps if it runs before the 60 days are up. If both schedules have already been disabled, run the keepalive workflow by hand (or push any commit) and re-enable the workflows on the Actions tab.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

Tests use saved responses under `tests/fixtures/` (Steam search HTML, a Steam query page, the PlayStation Blog RSS feed, and a PlayStation Store deals page). They cover parsing, the discount cutoff, seen-state dedupe, and Discord embed formatting. They do not call the network.
