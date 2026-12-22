# gaming-deals-discord

Posts **new** free games and notable paid discounts to a Discord channel. A run that finds nothing new sends no message. There is no daily "nothing new" post.

By default it posts:

- Steam games that are temporarily free to keep
- Epic Games Store games that are currently free to claim in the US
- the monthly PlayStation Plus Essential lineup, as **one embed for the month**
- PlayStation Store games that are temporarily free to keep, when the US deals grid shows one
- a paid-deal roundup at most every 3 days, split by store: Steam Top Deals, PlayStation 5 Top Deals, and Epic Top Deals

Set `enable_deals` to `false` (or `ENABLE_DEALS=false`) if the channel should only see free games.

The channel this is aimed at is mostly PS5 players. It runs on your machine or in GitHub Actions. It does not call an AI model, and every source it uses is public and keyless.

## What it posts

Every post uses the same compact list style. There are no cover-art images and no Platform/Price/Ends field grids. The first embed of each message is a banner image with no title, description, or color. Free-game and PlayStation Plus messages use `assets/banner-free.png`. The paid roundup uses `assets/banner-paid.png`. If free posts split across several messages, the banner is only on the first one. A run with no deals never posts a banner by itself.

The banner URLs are the raw GitHub files on `main`:

- `https://raw.githubusercontent.com/olstromej/gaming-deals-discord/main/assets/banner-free.png`
- `https://raw.githubusercontent.com/olstromej/gaming-deals-discord/main/assets/banner-paid.png`

Both URLs live in `deals_bot/format.py`.

Store headings are wrapped in the server's custom emojis, for example `<:reddot:1570533045914570853> Steam Top Deals <:star:1570533079636775105>`. The same pattern is used for PlayStation 5 Top Deals, Epic Top Deals, Epic Free Games, Steam Free Games, PlayStation Free Games, and the PlayStation Plus Essential month heading. If a heading has to be shortened, the emoji markup stays intact.

Free-to-keep games go out as one color-coded embed per store:

- **Steam Free Games** (`#3c87c6`)
- **PlayStation Free Games** (`#d22314`)
- **Epic Free Games** (`#ede1c1`)

Each free game is a two-line entry with a clickable Markdown title link, **Free**, the original price when the store provides one, and `-100%`. A missing original price is left out. End times stay visible in Eastern Time (`America/New_York`). When every game in that embed ends at the same time, the time is shown once in the footer.

Each PlayStation Plus Essential month is still **one embed**, titled like `PlayStation Plus Essential — December 2026` and wrapped in the same emoji heading. The side color is `#d22314`. The embed title links to the PlayStation Blog post. Each game is its own entry with the platforms on the line beneath. The feed has no per-game store URLs, so the game titles are not linked. The claim window stays in the footer. When a free-game message includes both, PlayStation Plus comes before Epic Free Games.

Paid deals go out as **one Discord message** with up to three color-coded embeds, in this order:

- **Steam Top Deals** (`#3c87c6`)
- **PlayStation 5 Top Deals** (`#d22314`)
- **Epic Top Deals** (`#ede1c1`)

A store embed is omitted when that store has no qualifying paid deals. Each paid deal is a two-line entry with a clickable Markdown title link, the sale price, the original price, and the discount. The line under each paid game carries that deal's own end time in Eastern Time, for example `#9 Top Seller · Ends Jan 4, 2027 at 1:00 PM ET` or `Deals Rank #27 · Ends Jan 9, 2027 at 2:59 AM ET`. The Steam footer is just `Steam`, so the date is not repeated. PlayStation Store end times are not in the deals grid; the bot reads them from each selected product's store page. If a date cannot be read, it is left off and the deal still posts. Free-game and PlayStation Plus posts keep their current end-date text.

Messages stay within Discord's limits of 10 embeds and 6000 characters, counting the banner embed. Mentions are turned off (`allowed_mentions` is `{"parse": []}`). The bot waits between batches and backs off when Discord returns HTTP 429. PlayStation Store GraphQL requests that return a transient HTTP 403 are retried with a short backoff.

## Sources

Prices below are the US store. Checked against the live endpoints on 13 December 2026.

### Steam, temporarily free to keep

`https://store.steampowered.com/search/results/` with `maxprice=free`, `specials=1`, `hidef2p=1`, and `category1=998` (the Games category).

That is the same search the store uses. `specials=1` leaves out games that are permanently free to play. The games category leaves out DLC and packs. On 13 December 2026 this returned **no full games**. Two non-game packs were 100% off when the games filter was removed; those are ignored on purpose.

The search HTML does not include when the free offer ends, so these alerts omit the end time.

Free weekends are not included. They are not free to keep.

### Epic Games Store, free to claim

The public US promotions feed, with no API key:

`https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions?locale=en-US&country=US&allowCountries=US`

Checked on 22 December 2026. That response listed one active giveaway, Demonic Mahjong, and one upcoming placeholder, Mystery Game 7 - Holiday Sale 2026. Holiday giveaways can last only 24 hours.

A game is posted only when all of these hold:

- it has a current promotion window (`promotionalOffers`) whose start is now or earlier and whose end is still in the future
- that window is a giveaway: Epic encodes free as `discountPercentage` 0, and the current sale price is 0 when the feed includes a price
- the title is a real game, not a `Mystery Game` placeholder
- there is a usable store slug, so the alert can link to `https://store.epicgames.com/en-US/p/...`

Upcoming windows are ignored until the game is actually free. Ordinary paid discounts use a non-zero `discountPercentage` and are ignored. Permanently free titles with no limited window are ignored. A giveaway can list an original price of 0, as the holiday vault offers did, so a real original price is not required.

The claim deadline is shown in Eastern Time. Each giveaway is remembered by offer id and that window's start and end, so the same giveaway never posts twice. A later, separate giveaway of the same game with a new window can post.

Epic free giveaways stay on this feed. Paid Epic discounts are a separate Top Sellers roundup, described below.

If Epic fails or returns an unexpected payload, the run logs that and still posts Steam and PlayStation alerts.

### PlayStation Plus Essential

The official PlayStation Blog category feed:

`https://blog.playstation.com/category/ps-plus/feed/`

Only posts titled **PlayStation Plus Monthly Games** are used. Those are the Essential-tier monthly games. **Game Catalog** posts are Extra and Premium, and they are ignored.

Each kept month is **one embed**. Each game is its own compact entry, with the platform from the article on the line beneath. The embed title links to the blog post. The feed does not include PlayStation Store product URLs, so the game titles are not linked. The claim window is read from wording like "from Tuesday, December 1 to Monday January 4" and stays in the footer.

Only the current month and the next month are posted. Older lineup posts still sitting in the feed are ignored, so a catch-up run does not replay the last several months.

The feed only carries the latest posts (about ten). A full scan about every six hours will see a new announcement while it is still in the feed. An announcement that has already scrolled off will not be detected.

These games require PlayStation Plus Essential. They are not free for people without the subscription.

### PlayStation Store, US

The public GraphQL endpoint the US store website calls, with no API key:

`https://web.np.playstation.com/api/graphql/v1/op?operationName=categoryGridRetrieve`

The category is the US **All Deals** grid, `3f772501-f6f8-49b7-abac-874a88ca4897` (`GMA_ALL_DEALS_(DYNAMIC)_2025`). With `x-psn-store-locale-override: en-us` it returns USD prices. On 13 December 2026 the first page matched the public deals page.

The persisted-query hash and the category id live in `config.json` because Sony changes them. If the query starts failing, the run stops and posts nothing.

With paid deals off, the bot still walks that grid and posts a product only when it is free to keep: the discount is 100%, or the sale price is free while the base price is not. The separate free-to-play category is permanently free and is not used. There is no second public feed of "claim it and keep it" PS Store giveaways. This grid is the reliable source, and it often has none.

The grid does not include when a discount ends.

### Steam deals

Paid deals are on by default. Set `enable_deals` to `false`, or set `ENABLE_DEALS=false`, for a channel that only wants free games. The paid-deal roundup is separate from the free-game alerts. Free games still post on every run. The roundup lists at most 5 Steam base games, 3 PlayStation Store deals, and 3 Epic Games Store deals. A Steam game is included only when all of these hold:

- 40% off or more (`steam.min_discount_percent`)
- regular price at least $10 (`steam.min_original_price`), so a game whose everyday price is under $10 is skipped
- Very Positive or better (`steam.min_review_score`) and at least 80% positive reviews (`steam.min_percent_positive`)
- at least 1,000 reviews (`steam.min_review_count`)
- a base game. DLC, soundtracks, software, and bundles are excluded

Steam games are ranked by their position on the current global top-seller chart (`steam.topseller_rows`, default 200), then review count, then discount. A new release that is selling now can lead an older game with more lifetime reviews. PlayStation Store deals are ranked by current best-seller rank, then discount. Each Steam game is remembered by its app id and sale end time, so the same sale is not posted again. A later sale, with a new end time, can post. The end time is shown in Eastern Time when Steam provides it.

The roundup is sent at most once per `deals_interval_hours` (default 72, which is 3 days). The last post time is stored in `state/seen.json`. A run before that interval elapses skips deals and still posts free games. `--dry-run` reports whether the roundup would post or the Eastern Time it is skipped until, and it does not write state. `--dry-run --force-deals` previews the roundup even when it would be skipped.

The query is `IStoreQueryService/Query` with no API key, limited to games. Do not set that discount floor to 100. Steam ignores `min_discount_percent: 100` and returns the whole catalog. Free-to-keep games stay on the search endpoint above.

PlayStation paid deals use the same flag. They are capped by `playstation.max_deals` and posted in their own PlayStation 5 embed beside the Steam deals.

### Epic Games Store deals

Paid Epic deals use the same `enable_deals` flag and the same 72-hour roundup. They come from Epic's public Top Sellers chart, requested from `https://store.epicgames.com/graphql` with no login or API key. Chart order is the popularity rank shown as `#N Top Seller`.

A paid Epic game is included only when all of these hold:

- it is a base game on that chart (`epic.max_topseller_rank`, default 100)
- 40% off or more (`epic.min_discount_percent`)
- regular price at least $10 (`epic.min_original_price`)
- it is not a free giveaway, DLC, soundtrack, currency pack, or mature-tagged filler title

Epic games are ranked by Top Sellers position, then discount, and capped by `epic.max_deals` (default 3). If the same title is already in that roundup's Steam list, the Epic offer is left out unless Epic's sale price is cheaper. Each paid Epic offer is remembered by offer id, discount, and sale end time, so the same sale is not posted again. A new sale window or a different discount can post.

Epic's promotional `discountPercentage` is the share still charged, not the percent off, so the discount is computed from the US sale price and original price.

If the paid Epic chart fails, the run logs that and still posts Steam and PlayStation deals. Existing `state/seen.json` files have no paid Epic keys, so qualifying Epic deals can post in the next eligible roundup.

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

`--dry-run` prints what would be posted and what cleanup would edit or delete. It does not write state or change Discord.

`--seed` records the alerts that currently qualify and posts nothing. Do this once before the first real run. A real run with an unseeded state file exits without posting.

Run the commands from the repository root so `config.json` and `state/seen.json` resolve.

## Config

`config.json`:

| Setting | Default | Meaning |
| --- | --- | --- |
| `enable_deals` | `true` | Post notable paid discounts. Free games, Epic giveaways, and the PS Plus month post either way. |
| `min_discount_percent` | `75` | Minimum discount for paid deals, used only when `enable_deals` is true. |
| `min_original_price` | `19.99` | Minimum original price in dollars for a paid deal. |
| `max_deals_per_platform` | `5` | Most paid deals to post per platform each run. `0` means no cap. |
| `min_metacritic` | `75` | Metacritic floor, used only when a source actually includes a score. |
| `steam.min_discount_percent` | `40` | Minimum Steam discount when deals are on. |
| `steam.topseller_rows` | `200` | How many global top-seller rows are read for the Steam rank. |
| `steam.min_original_price` | `10` | Skip Steam deals whose regular price is under this many dollars. |
| `steam.min_review_score` | `very_positive` | Steam review summary required for a paid deal. |
| `steam.min_percent_positive` | `80` | Minimum share of positive Steam reviews. |
| `steam.min_review_count` | `1000` | Minimum Steam review count for a paid deal. |
| `steam.max_deals` | `5` | Most Steam games in the paid-deal roundup. |
| `playstation.max_deals` | `3` | Most PlayStation Store paid deals in the paid-deal roundup. |
| `epic.max_deals` | `3` | Most Epic Games Store paid deals in the paid-deal roundup. |
| `epic.min_discount_percent` | `40` | Minimum Epic discount when deals are on. |
| `epic.min_original_price` | `10` | Skip Epic deals whose regular price is under this many dollars. |
| `epic.max_topseller_rank` | `100` | Paid Epic deals must appear this high on Epic's Top Sellers chart. `0` turns the rank gate off. |
| `deals_interval_hours` | `72` | Minimum time between deals roundups (3 days). Free games are not limited by this. |
| `playstation.max_bestseller_rank` | `200` | Paid PS Store deals must be at least this high in the current best-seller list. `0` turns the rank gate off. |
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

Environment variables override the file: `ENABLE_DEALS`, `DEALS_INTERVAL_HOURS`, `MIN_DISCOUNT_PERCENT`, `MIN_ORIGINAL_PRICE`, `MAX_DEALS_PER_PLATFORM`, `STEAM_MIN_DISCOUNT_PERCENT`, `STEAM_MIN_ORIGINAL_PRICE`, `STEAM_MIN_PERCENT_POSITIVE`, `STEAM_MIN_REVIEW_COUNT`, `STEAM_MAX_DEALS`, `STEAM_TOPSELLER_ROWS`, `PS_MAX_DEALS`, `EPIC_MAX_DEALS`, `EPIC_MIN_DISCOUNT_PERCENT`, `EPIC_MIN_ORIGINAL_PRICE`, `EPIC_MAX_TOPSELLER_RANK`, `MIN_STEAM_REVIEW_SCORE`, `MIN_METACRITIC`, `PS_MAX_BESTSELLER_RANK`, `STATE_PATH`, `DEALS_CONFIG`. Flags override those: `--min-discount`, `--min-price`, `--max-deals`, `--state`, `--config`. `--dry-run --force-deals` previews a deals roundup that the interval would skip.

An item is "the same" as one already seen when the platform id, the discount, and (for Steam) the sale end timestamp match. A deeper discount, or a Steam sale with a new end time, can alert again. An Epic giveaway is the same when the offer id and the claim window match. A later giveaway of that game with a new window can alert again. A paid Epic offer is the same when the offer id, discount, and sale end time match.

## Cleanup

Each successful post is remembered in `state/seen.json` under `messages`: the Discord message id, the banner, and the deals in that message. Discord returns the message only when the webhook POST uses `wait=true`, which this bot now does. Message ids are stored. The webhook URL and token are not.

On every scheduled run, before new deals are posted, the bot checks those tracked messages. Cleanup also runs when there is nothing new to post, and when the paid roundup is skipped by the 72-hour interval. An edit or delete does not send a new notification. Removing a deal from a message does not clear its seen key, so that same offer is not posted again.

A deal is removed when its known end time has passed:

- Steam sales, using the stored sale end
- Epic free games and Epic paid deals, using the stored window
- PlayStation Plus monthly games, using the blog window in the embed footer

The PlayStation Plus blog gives dates only, such as `Tuesday, December 1 to Monday January 4`, with no hour and no time zone. This bot does not convert that label into a timestamp when it posts. The US store keeps those games claimable until 9:00 AM Pacific on the next calendar day (5:00 PM UTC while Pacific is on standard time). December 2026's games stay up through that cutoff on January 5, 2027. Cleanup waits until then so the month is not removed on the announced last day.

Paid messages posted before each deal showed its own end date are updated once, in place, on the next cleanup. That edit does not send a new message and does not change seen keys, so a deal that already posted is not posted again. Later cleanups leave the message alone when nothing ended. PlayStation deals in those older records have no stored end time; cleanup reads the product page and adds the date when the store still shows one.

PlayStation 5 Store deals have no end time in the All Deals grid. For those, cleanup opens that product's US store page and reads the purchase offer: the store's `offerAvailability` end time and the current price. If the offer has ended, or the price is no longer the posted price or better, the deal comes off the message. Leaving the bot's top picks, rank, or filters does not count as ended.

Steam and Epic offers are also checked on that specific product when the known end is still in the future, so a sale that ends early or whose price got worse can come down. A failed request, an empty response, a rate limit, or a missing product leaves the deal up until a later run.

Ended deals are removed by editing the message in place. Remaining deals keep the same look, order, wording, and prices. A store section with no deals left is dropped. If no deals remain, the whole message is deleted. A message is never left with only the banner.

A 404 means the message was deleted by hand. The bot stops tracking it and does not repost. Discord rate limits are retried. A cleanup failure is logged and does not block new posts. A posting failure does not throw away cleanup that already succeeded. Old `state/seen.json` files without `messages` still load and do not reseed or repost. Deleted messages are dropped from state so the tracked list does not grow forever.

`--dry-run` prints the cleanup plan and does not edit, delete, or write state.

If posting uses a bot token instead of a webhook, cleanup edits and deletes through the channel message API the same way.

### Adopt older posts

Two live messages were posted before tracking existed:

- `1584765726319972493` — Free loot: PlayStation Plus December and the Epic free game
- `1584765736151416935` — Top Deals: 5 Steam, 3 PS5, 3 Epic

Adopt them once, without editing or reposting:

```bash
python -m deals_bot --adopt 1584765726319972493,1584765736151416935
```

Or on the Actions tab, run **Deal alerts** with mode **adopt** and those ids in **message_ids**.

Adopt reads each webhook message, matches the embed text to `state/seen.json` (Steam app ids and PS5 product ids come from the links), and starts tracking. It fails without saving if a line cannot be matched to exactly one seen key. Message ids are checked before any request. Running adopt again on an id that is already tracked leaves that record unchanged.

## State file

Seen items are stored in `state/seen.json`. The file starts unseeded (`"seeded": false`). `--seed` sets that flag and records the current items.

GitHub Actions **commits this file back to the branch** after a seed, after adopt, after cleanup, or after new items are posted. The commit step runs even when nothing new was posted, so cleanup changes are saved. The Actions cache is not used. GitHub can evict a cache at any time, and an evicted cache would make every current deal look new.

A Steam or PlayStation source that fails (HTTP error, a PlayStation hash Sony has rotated, a nonsense Steam row count) aborts the run before anything is posted or recorded. An Epic failure or unexpected Epic payload is logged and skipped, so Steam and PlayStation alerts still go out. A Discord failure after some messages were accepted records only those, so they are not sent twice. Existing `state/seen.json` files keep loading. Epic giveaways that are live when this source is added can post as new. Paid Epic deals that are not yet in state can post in the next eligible roundup.

## GitHub Actions

`.github/workflows/tests.yml` runs pytest on push and on pull requests.

`.github/workflows/deals.yml` starts every hour at minute 17 (`17 * * * *`) and can also be started by hand. GitHub scheduling is best effort: a slot can start hours late, or GitHub can drop it. The hourly attempts are there so a missed start is recovered by the next one that actually runs.

A full store scan, and any new posts, still happen about every 6 hours. The time of the last successful full check is stored in `state/seen.json` as `last_full_check`. A scheduled attempt that finds a successful check from the last 5 hours skips the scan, still cleans up ended deals, and exits successfully. The 5-hour window leaves room for start-time jitter so the cadence does not drift to 7 hours or more. A failed check does not update `last_full_check`, so the next attempt retries. Manual **run**, **seed**, and **adopt** always do their job and are never skipped by that recency check. Overlapping runs still wait on the `deal-alerts` concurrency group. The workflow commits `state/seen.json` only when that file changed, so an hourly skip with nothing to clean up does not create a commit.

1. Add the repository secret `DISCORD_WEBHOOK_URL` (or `DISCORD_BOT_TOKEN` and `DISCORD_CHANNEL_ID`).
2. On the Actions tab, run **Deal alerts** once with the mode set to **seed**. That commits `state/seen.json` and posts nothing.
3. To start cleaning the two posts from before tracking, run **Deal alerts** with mode **adopt** and `message_ids` set to `1584765726319972493,1584765736151416935`. That reads those messages and commits the tracked records. It does not edit or repost them.
4. Later scheduled attempts clean up ended deals on every start. About every 6 hours they also scan the stores, post only new items, and commit the updated state file.

Until that seed has been committed, the scheduled run exits on purpose and posts nothing. Existing `state/seen.json` files without `last_full_check` still load. The next successful full check writes that field. No reseed is required.

The default branch has to allow GitHub Actions to push. The workflow uses `GITHUB_TOKEN` with `contents: write`.

### Scheduled workflows and 60 days of inactivity

GitHub disables scheduled workflows after 60 days without repository activity (commits, issues, or pull requests). Turning a workflow on does not count, and a disabled schedule does not turn itself back on. You re-enable it from the Actions tab.

`.github/workflows/keepalive.yml` commits a timestamp to `.github/keepalive` on the first day of each month, which is repository activity. Deal-state commits also count, but a quiet stretch with no new deals would not. The keepalive only helps if it runs before the 60 days are up. If both schedules have already been disabled, run the keepalive workflow by hand (or push any commit) and re-enable the workflows on the Actions tab.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

Tests use saved responses under `tests/fixtures/` (Steam search HTML, a Steam query page, the PlayStation Blog RSS feed, a PlayStation Store deals page, Epic Games Store promotions, and the Epic Top Sellers chart). They cover parsing, the discount cutoff, seen-state dedupe, Discord embed formatting, Eastern Time sale ends, PlayStation Store 403 retries, Epic giveaway windows, Epic paid-deal selection, Steam overlap, Epic failures that must not block the other stores, message cleanup, PlayStation Plus cutoff timing, PS5 product-page checks, adopt, webhook-token redaction, hourly scheduled attempts, skipped scans after a recent success, retries after a failed check, and the one-time paid-deal end-date refresh. They do not call the network.
