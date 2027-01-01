# gaming-deals-discord

Keeps three Discord messages up to date: **Free Loot**, **Top Deals**, and **Steam Playtests**. A successful scan rebuilds each board from what is currently on offer and edits the tracked message in place. The channel does not collect a new post every time a deal or playtest appears. The permanent posts stay in that order.

By default the boards show:

- the monthly PlayStation Plus Essential lineup
- Epic Games Store games that are currently free to claim in the US
- Steam or PlayStation Store games that are temporarily free to keep, when a store has one
- a paid-deal roundup split by store: Steam Top Deals, PlayStation 5 Top Deals, Epic Top Deals, and Xbox Top Deals
- a short Steam Playtests board of notable unreleased games whose playtests Steam currently marks open

Set `enable_deals` to `false` (or `ENABLE_DEALS=false`) if the channel should skip the Top Deals board. Free Loot and Steam Playtests still update.

The channel this is aimed at is mostly PS5 players. It runs on your machine or in GitHub Actions. It does not call an AI model, and every source it uses is public and keyless.

## What the boards show

Every board uses the same compact list style. There are no cover-art images and no Platform/Price/Ends field grids. The first embed of each message is a banner image with no title, description, or color. Free Loot uses `assets/banner-free.png`. Top Deals uses `assets/banner-paid.png`. Steam Playtests uses `assets/banner-playtests.png`. Each board stays in one message.

The banner URLs are the raw GitHub files on `main`:

- `https://raw.githubusercontent.com/olstromej/gaming-deals-discord/main/assets/banner-free.png`
- `https://raw.githubusercontent.com/olstromej/gaming-deals-discord/main/assets/banner-paid.png`
- `https://raw.githubusercontent.com/olstromej/gaming-deals-discord/main/assets/banner-playtests.png`

Those URLs live in `deals_bot/format.py`.

Store headings are wrapped in the server's custom emojis, for example `<:reddot:1570533045914570853> Steam Top Deals <:star:1570533079636775105>`. The same pattern is used for PlayStation 5 Top Deals, Epic Top Deals, Xbox Top Deals, Epic Free Games, Steam Free Games, PlayStation Free Games, Steam Playtests, and the PlayStation Plus Essential month heading. If a heading has to be shortened, the emoji markup stays intact.

Free-to-keep games go out as one color-coded embed per store:

- **Steam Free Games** (`#3c87c6`)
- **PlayStation Free Games** (`#d22314`)
- **Epic Free Games** (`#ede1c1`)

Each free game is a two-line entry with a clickable Markdown title link, **Free**, the original price when the store provides one, and `-100%`. A missing original price is left out. End times stay visible in Eastern Time (`America/New_York`). When every game in that embed ends at the same time, the time is shown once in the footer.

Each PlayStation Plus Essential month is still **one embed**, titled like `PlayStation Plus Essential — December 2026` and wrapped in the same emoji heading. The side color is `#d22314`. The embed title links to the PlayStation Blog post. Each game is its own entry with the platforms on the line beneath. The feed has no per-game store URLs, so the game titles are not linked. The claim window stays in the footer. When Free Loot includes both, PlayStation Plus comes before Epic Free Games.

Paid deals go out as **one Discord message** with up to four color-coded embeds, in this order:

- **Steam Top Deals** (`#3c87c6`)
- **PlayStation 5 Top Deals** (`#d22314`)
- **Epic Top Deals** (`#ede1c1`)
- **Xbox Top Deals** (`#107c10`)

A store embed is omitted when that store has no qualifying paid deals. Each paid deal is a two-line entry with a clickable Markdown title link, the sale price, the original price, and the discount. The line under each paid game carries that deal's own end time in Eastern Time, for example `#9 Top Seller · Ends Jan 4, 2027 at 1:00 PM ET` or `Deals Rank #27 · Ends Jan 9, 2027 at 2:59 AM ET`. The Steam footer is just `Steam`, so the date is not repeated. PlayStation Store end times are not in the deals grid; the bot reads them from each selected product's store page. If a date cannot be read, it is left off and the deal still stays on the board. Free-game and PlayStation Plus posts keep their current end-date text.

A deal that is still on offer and still a top pick stays on the board. Having been seen before does not hide it. A deal appears at most once on a board.

Steam Playtests is **one embed** with the Steam blue side color (`#3c87c6`) and the heading `Steam Playtests`. Each playtest is a two-line entry with a clickable Markdown title link to the Steam store page, **Join the Playtest** or **Request Access**, and a metadata line with the access note, publisher or genre when known, the planned release window when Steam provides one, and the end date. End times stay in Eastern Time (`America/New_York`). When the developers have not posted an end date, the line says `No end date posted`. The board lists at most 4 playtests (`steam.max_playtests`) and keeps only Latin-script titles so the featured slots stay readable in English. The last line of the embed is always `View all playtests: [Steam](https://store.steampowered.com/search/?category1=989) · [SteamPlaytests](https://steamplaytests.com/)`, including when the board is empty.

If a board has nothing on offer, the message stays. It keeps its banner and one short line: `Nothing is on offer right now.` The bot does not delete that message, so a later refill can edit the same post.

Messages stay within Discord's limits of 10 embeds and 6000 characters, counting the banner embed. If a board would overflow, the lowest-ranked entries are trimmed. The board is never split into a second message. Mentions are turned off (`allowed_mentions` is `{"parse": []}`). The bot waits between board updates and backs off when Discord returns HTTP 429. PlayStation Store GraphQL requests that return a transient HTTP 403 are retried with a short backoff.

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

A game is kept only when all of these hold:

- it has a current promotion window (`promotionalOffers`) whose start is now or earlier and whose end is still in the future
- that window is a giveaway: Epic encodes free as `discountPercentage` 0, and the current sale price is 0 when the feed includes a price
- the title is a real game, not a `Mystery Game` placeholder
- there is a usable store slug, so the alert can link to `https://store.epicgames.com/en-US/p/...`

Upcoming windows are ignored until the game is actually free. Ordinary paid discounts use a non-zero `discountPercentage` and are ignored. Permanently free titles with no limited window are ignored. A giveaway can list an original price of 0, as the holiday vault offers did, so a real original price is not required.

The claim deadline is shown in Eastern Time. Each giveaway is remembered by offer id and that window's start and end. A later, separate giveaway of the same game with a new window is a different offer.

Epic free giveaways stay on this feed. Paid Epic discounts are a separate Top Sellers roundup, described below.

If Epic fails or returns an unexpected payload, the run logs that, keeps Epic's still-valid deals already on the board, and still updates the other stores.

### PlayStation Plus Essential

The official PlayStation Blog category feed:

`https://blog.playstation.com/category/ps-plus/feed/`

Only posts titled **PlayStation Plus Monthly Games** are used. Those are the Essential-tier monthly games. **Game Catalog** posts are Extra and Premium, and they are ignored.

Each kept month is **one embed**. Each game is its own compact entry, with the platform from the article on the line beneath. The embed title links to the blog post. The feed does not include PlayStation Store product URLs, so the game titles are not linked. The claim window is read from wording like "from Tuesday, December 1 to Monday January 4" and stays in the footer.

A month stays on Free Loot until that announced claim window ends, even after the calendar month rolls over. The blog gives dates only, so the same US store cutoff cleanup uses applies here: 9:00 AM Pacific on the next calendar day (5:00 PM UTC while Pacific is on standard time). During the overlap at the start of a month, Free Loot shows both the still-claimable previous month and the newly announced month. The outgoing card keeps its end date in the footer, and the upcoming card keeps its start date. If the availability text cannot be parsed, the current and next calendar months stay, and the previous month stays through the 7th of the new month so a parse miss does not hide a still-claimable lineup or keep an expired one indefinitely. Older lineup posts still sitting in the feed are ignored.

The feed only carries the latest posts (about ten). A full scan about every six hours will see a new announcement while it is still in the feed. An announcement that has already scrolled off will not be detected.

These games require PlayStation Plus Essential. They are not free for people without the subscription.

### PlayStation Store, US

The public GraphQL endpoint the US store website calls, with no API key:

`https://web.np.playstation.com/api/graphql/v1/op?operationName=categoryGridRetrieve`

The category is the US **All Deals** grid, `3f772501-f6f8-49b7-abac-874a88ca4897` (`GMA_ALL_DEALS_(DYNAMIC)_2025`). With `x-psn-store-locale-override: en-us` it returns USD prices. On 13 December 2026 the first page matched the public deals page.

The persisted-query hash and the category id live in `config.json` because Sony changes them. If the query fails, PlayStation Store deals already on the board stay up when they are still on offer, and the other stores still update.

With paid deals off, the bot still walks that grid and keeps a product only when it is free to keep: the discount is 100%, or the sale price is free while the base price is not. The separate free-to-play category is permanently free and is not used. There is no second public feed of "claim it and keep it" PS Store giveaways. This grid is the reliable source, and it often has none.

The grid does not include when a discount ends.

### Steam deals

Paid deals are on by default. Set `enable_deals` to `false`, or set `ENABLE_DEALS=false`, for a channel that only wants free games. The paid-deal board is separate from Free Loot. The roundup lists at most 5 Steam base games, 3 PlayStation Store deals, 3 Epic Games Store deals, and 3 Xbox Store deals. A Steam game is included only when all of these hold:

- 40% off or more (`steam.min_discount_percent`)
- regular price at least $10 (`steam.min_original_price`), so a game whose everyday price is under $10 is skipped
- Very Positive or better (`steam.min_review_score`) and at least 80% positive reviews (`steam.min_percent_positive`)
- at least 1,000 reviews (`steam.min_review_count`)
- a base game. DLC, soundtracks, software, and bundles are excluded

Steam games are ranked by their position on the current global top-seller chart (`steam.topseller_rows`, default 200), then review count, then discount. A new release that is selling now can lead an older game with more lifetime reviews. PlayStation Store deals are ranked by current best-seller rank, then discount. Each Steam game is remembered by its app id and sale end time. A later sale, with a new end time, is a different offer. The end time is shown in Eastern Time when Steam provides it.

The Top Deals board is rebuilt on every successful full scan. There is no 72-hour wait between paid updates.

The query is `IStoreQueryService/Query` with no API key, limited to games. Do not set that discount floor to 100. Steam ignores `min_discount_percent: 100` and returns the whole catalog. Free-to-keep games stay on the search endpoint above.

PlayStation paid deals use the same flag. They are capped by `playstation.max_deals` and shown in their own PlayStation 5 embed beside the Steam deals.

### Epic Games Store deals

Paid Epic deals use the same `enable_deals` flag. They come from Epic's public Top Sellers chart, requested from `https://store.epicgames.com/graphql` with no login or API key. Chart order is the popularity rank shown as `#N Top Seller`.

A paid Epic game is included only when all of these hold:

- it is a base game on that chart (`epic.max_topseller_rank`, default 100)
- 40% off or more (`epic.min_discount_percent`)
- regular price at least $10 (`epic.min_original_price`)
- it is not a free giveaway, DLC, soundtrack, currency pack, or mature-tagged filler title

Epic games are ranked by Top Sellers position, then discount, and capped by `epic.max_deals` (default 3). If the same title is already in that roundup's Steam list, the Epic offer is left out unless Epic's sale price is cheaper. Each paid Epic offer is remembered by offer id, discount, and sale end time. A new sale window or a different discount is a different offer.

Epic's promotional `discountPercentage` is the share still charged, not the percent off, so the discount is computed from the US sale price and original price.

If the paid Epic chart fails, the run logs that, keeps Epic's still-valid paid deals already on the board, and still updates Steam and PlayStation.

### Xbox Store deals

Paid Xbox deals use the same `enable_deals` flag. They come from the public US Xbox Game Deals page, with no login or API key:

`https://www.xbox.com/en-US/games/browse/DynamicChannel.GameDeals`

Each listed product is confirmed against Microsoft's public DisplayCatalog API:

`https://displaycatalog.mp.microsoft.com/v7.0/products?bigIds=...&market=US&languages=en-US`

A paid Xbox game is included only when all of these hold:

- it is a full game on Xbox One or Xbox Series X|S
- 40% off or more (`xbox.min_discount_percent`)
- regular price at least $10 (`xbox.min_original_price`)
- DisplayCatalog still shows a paid US sale with a real end date
- it is not DLC, an add-on, virtual currency, a season pass, or other filler

Xbox games are ranked by Game Deals position, then discount, and capped by `xbox.max_deals` (default 3). Each deal links to its US Xbox Store product page. The sale end comes from DisplayCatalog and is shown in Eastern Time. Each paid Xbox offer is remembered by product id, discount, and sale end time.

If the Xbox lookup fails, the run logs that, keeps Xbox's still-valid paid deals already on the board, and still updates Steam, PlayStation, and Epic.

### Steam playtests

Open Steam playtests use public, keyless endpoints. The bot first reads Steam's Playtests category (`category1=989`) on the popular wishlist and popular coming soon charts. It does not use the top-sellers chart, because that list is dominated by games that have already released. Each candidate is confirmed on Steam before it is listed:

- `IStoreBrowseService/GetItems` must show a related playtest with `is_open` true
- the parent game must still be unreleased: GetItems `is_coming_soon` / `release.is_coming_soon` is true, and the game is not Early Access
- the parent game's store page must still include `playtests: [{"appid": ..., "is_open": 1}]`
- the store page must still mark the parent game coming soon, and must not mark it Early Access
- the store page must show **Join the Playtest** or **Request Access**

Already released games are left out even when a playtest or PTR app is still open. That includes paid releases, free-to-play releases, and Early Access. Closed, placeholder, adult-only, non-Latin-script, and unverified rows are also left out. Wishlist order is preferred, then coming soon, then the board is capped at 4.

If those Steam searches fail, the bot falls back to the public steamplaytests.com list at `https://steamplaytests.com/api/playtests` and still verifies every candidate on Steam, including the unreleased check. If the playtests lookup fails, the run logs that, keeps previously posted playtests that are still open and still unreleased, and still updates Free Loot and Top Deals.

A playtest comes off the board when Steam no longer marks it open, when the parent game has released, or when a posted end date has passed.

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

`--dry-run` prints what the boards would show and what cleanup would edit. It does not write state or change Discord.

`--seed` records the alerts that currently qualify and posts nothing. Do this once before the first real run. A real run with an unseeded state file exits without posting.

A manual `python -m deals_bot` run performs an immediate full refresh and edits the boards.

Run the commands from the repository root so `config.json` and `state/seen.json` resolve.

## Config

`config.json`:

| Setting | Default | Meaning |
| --- | --- | --- |
| `enable_deals` | `true` | Keep notable paid discounts on the Top Deals board. Free games, Epic giveaways, and the PS Plus month stay on Free Loot either way. |
| `min_discount_percent` | `75` | Minimum discount for paid deals, used only when `enable_deals` is true. |
| `min_original_price` | `19.99` | Minimum original price in dollars for a paid deal. |
| `max_deals_per_platform` | `5` | Most paid deals to keep per platform. `0` means no cap. |
| `min_metacritic` | `75` | Metacritic floor, used only when a source actually includes a score. |
| `steam.min_discount_percent` | `40` | Minimum Steam discount when deals are on. |
| `steam.topseller_rows` | `200` | How many global top-seller rows are read for the Steam rank. |
| `steam.min_original_price` | `10` | Skip Steam deals whose regular price is under this many dollars. |
| `steam.min_review_score` | `very_positive` | Steam review summary required for a paid deal. |
| `steam.min_percent_positive` | `80` | Minimum share of positive Steam reviews. |
| `steam.min_review_count` | `1000` | Minimum Steam review count for a paid deal. |
| `steam.max_deals` | `5` | Most Steam games on the Top Deals board. |
| `steam.max_playtests` | `4` | Most open Steam playtests for unreleased games on the Steam Playtests board. |
| `playstation.max_deals` | `3` | Most PlayStation Store paid deals on the Top Deals board. |
| `epic.max_deals` | `3` | Most Epic Games Store paid deals on the Top Deals board. |
| `epic.min_discount_percent` | `40` | Minimum Epic discount when deals are on. |
| `epic.min_original_price` | `10` | Skip Epic deals whose regular price is under this many dollars. |
| `epic.max_topseller_rank` | `100` | Paid Epic deals must appear this high on Epic's Top Sellers chart. `0` turns the rank gate off. |
| `xbox.max_deals` | `3` | Most Xbox Store paid deals on the Top Deals board. |
| `xbox.min_discount_percent` | `40` | Minimum Xbox discount when deals are on. |
| `xbox.min_original_price` | `10` | Skip Xbox deals whose regular price is under this many dollars. |
| `playstation.max_bestseller_rank` | `200` | Paid PS Store deals must be at least this high in the current best-seller list. `0` turns the rank gate off. |
| `state_path` | `state/seen.json` | Where seen items and board message ids are stored. |
| `request_pause_seconds` | `0.2` | Pause between store pages. |
| `discord.batch_size` | `10` | Embeds per Discord message. Discord's limit is 10. |
| `discord.pause_seconds` | `2` | Pause between board updates so a burst stays near 30 requests a minute. HTTP 429 uses `Retry-After`. |
| `steam.country` | `US` | Store country. Prices follow this. |
| `steam.language` | `english` | Store language. |
| `steam.page_size` | `100` | Games per Steam query page (1–100). |
| `playstation.locale` | `en-us` | PlayStation Store locale. |
| `playstation.deals_category_id` | US All Deals id | Category grid id. |
| `playstation.graphql_sha256` | current hash | Persisted-query hash for `categoryGridRetrieve`. |
| `playstation.feed_url` | PS Plus category RSS | Blog feed for monthly games. |
| `playstation.ps5_only` | `true` | Skip PS4-only store deals. |
| `playstation.classifications` | full game, bundle, premium edition | Product types that can appear. |

Environment variables override the file: `ENABLE_DEALS`, `MIN_DISCOUNT_PERCENT`, `MIN_ORIGINAL_PRICE`, `MAX_DEALS_PER_PLATFORM`, `STEAM_MIN_DISCOUNT_PERCENT`, `STEAM_MIN_ORIGINAL_PRICE`, `STEAM_MIN_PERCENT_POSITIVE`, `STEAM_MIN_REVIEW_COUNT`, `STEAM_MAX_DEALS`, `STEAM_MAX_PLAYTESTS`, `STEAM_TOPSELLER_ROWS`, `PS_MAX_DEALS`, `EPIC_MAX_DEALS`, `EPIC_MIN_DISCOUNT_PERCENT`, `EPIC_MIN_ORIGINAL_PRICE`, `EPIC_MAX_TOPSELLER_RANK`, `XBOX_MAX_DEALS`, `XBOX_MIN_DISCOUNT_PERCENT`, `XBOX_MIN_ORIGINAL_PRICE`, `MIN_STEAM_REVIEW_SCORE`, `MIN_METACRITIC`, `PS_MAX_BESTSELLER_RANK`, `STATE_PATH`, `DEALS_CONFIG`. Flags override those: `--min-discount`, `--min-price`, `--max-deals`, `--state`, `--config`.

An item is "the same" as one already recorded when the platform id, the discount, and (for Steam) the sale end timestamp match. A deeper discount, or a Steam sale with a new end time, is a different offer. An Epic giveaway is the same when the offer id and the claim window match. A paid Epic offer is the same when the offer id, discount, and sale end time match.

## Boards and cleanup

Each board is remembered in `state/seen.json` under `messages` and `boards`: the Discord message id, the banner, and the deals currently on that message. Discord returns the message only when the webhook POST uses `wait=true`, which this bot does when it has to create a board. Message ids are stored. The webhook URL and token are not.

The live Free Loot and Top Deals messages already tracked on `main` are reused:

- Free Loot `1584765726319972493`
- Top Deals `1584765736151416935`

The first run after this change edits those two messages and posts the Steam Playtests board once, then keeps editing that new message. No manual state edit is required.

On every scheduled run, before a full scan, the bot checks those tracked messages and takes ended deals off. Cleanup also runs when the full scan is skipped. An edit does not send a new notification.

A deal is removed when its known end time has passed:

- Steam sales, using the stored sale end
- Epic free games and Epic paid deals, using the stored window
- Xbox paid deals, using the stored sale end
- PlayStation Plus monthly games, using the blog window in the embed footer

The PlayStation Plus blog gives dates only, such as `Tuesday, December 1 to Monday January 4`, with no hour and no time zone. This bot does not convert that label into a timestamp when it posts. The US store keeps those games claimable until 9:00 AM Pacific on the next calendar day (5:00 PM UTC while Pacific is on standard time). December 2026's games stay up through that cutoff on January 5, 2027. Cleanup waits until then so the month is not removed on the announced last day.

PlayStation 5 Store deals have no end time in the All Deals grid. For those, cleanup opens that product's US store page and reads the purchase offer: the store's `offerAvailability` end time and the current price. If the offer has ended, or the price is no longer the posted price or better, the deal comes off the message. Leaving the bot's top picks, rank, or filters does not count as ended.

Steam, Epic, and Xbox offers are also checked on that specific product when the known end is still in the future, so a sale that ends early or whose price got worse can come down. A failed request, an empty response, a rate limit, or a missing product leaves the deal up until a later run.

Ended deals are removed by editing the message in place. Remaining deals keep the same look, order, wording, and prices. A store section with no deals left is dropped. If no deals remain, the board keeps its banner and the empty line.

A full scan rebuilds each board from the current store results and PATCHes the tracked message only when the content changed. If one store lookup fails, that store's still-valid deals stay on the board, the other stores update, and the section is not blanked. A genuine empty result is different: that store's section comes off. A failed lookup does not record the full scan as complete, so the next hourly attempt retries.

A new message is created only when the tracked one no longer exists (Discord 404 / unknown message) or no board has ever been posted. Timeouts, HTTP 429, and 5xx never cause a new post. If state tracks several messages of one kind, one is used deterministically and the rest are reported and left in place.

`--dry-run` prints the cleanup plan and the board preview and does not edit, post, or write state.

If posting uses a bot token instead of a webhook, the same edits go through the channel message API.

### Adopt older posts

Two live messages were posted before tracking existed:

- `1584765726319972493` — Free loot: PlayStation Plus December and the Epic free game
- `1584765736151416935` — Top Deals: 5 Steam, 3 PS5, 3 Epic

Those ids are already in `state/seen.json`. Adopt is still available if a message has to be tracked again, without editing or reposting:

```bash
python -m deals_bot --adopt 1584765726319972493,1584765736151416935
```

Or on the Actions tab, run **Deal alerts** with mode **adopt** and those ids in **message_ids**.

Adopt reads each webhook message, matches the embed text to `state/seen.json` (Steam app ids and PS5 product ids come from the links), and starts tracking. It fails without saving if a line cannot be matched to exactly one seen key. Message ids are checked before any request. Running adopt again on an id that is already tracked leaves that record unchanged.

## State file

Seen items and board ids are stored in `state/seen.json`. The file starts unseeded (`"seeded": false`). `--seed` sets that flag and records the current items.

GitHub Actions **commits this file back to the branch** after a seed, after adopt, after cleanup, or after a board update. The commit step runs even when the boards did not change, so cleanup changes are saved. The bot writes the state file immediately after each board is created or edited, so an interrupted run is less likely to post a second copy. The Actions cache is not used. GitHub can evict a cache at any time, and an evicted cache would make every current deal look new.

A store lookup that fails is logged. The other stores still update, and the failed store keeps its still-valid deals. The full scan is not marked complete until every lookup succeeds. A Discord failure after a board was accepted records that message id, so the next run edits it instead of posting another copy. Existing `state/seen.json` files keep loading. Older files may still contain `last_deals_post`; that field is ignored.

## GitHub Actions

`.github/workflows/tests.yml` runs pytest on push and on pull requests.

`.github/workflows/deals.yml` starts every hour at minute 17 (`17 * * * *`) and can also be started by hand. GitHub scheduling is best effort: a slot can start hours late, or GitHub can drop it. The hourly attempts are there so a missed start is recovered by the next one that actually runs.

A full store scan still happens about every 6 hours. The time of the last successful full check is stored in `state/seen.json` as `last_full_check`. A scheduled attempt that finds a successful check from the last 5 hours skips the scan, still cleans up ended deals, and exits successfully. The 5-hour window leaves room for start-time jitter so the cadence does not drift to 7 hours or more. A failed check does not update `last_full_check`, so the next attempt retries. Manual **run**, **seed**, and **adopt** always do their job and are never skipped by that recency check. A manual **run** performs an immediate full refresh. Overlapping runs still wait on the `deal-alerts` concurrency group. The workflow commits `state/seen.json` only when that file changed, so an hourly skip with nothing to clean up does not create a commit.

1. Add the repository secret `DISCORD_WEBHOOK_URL` (or `DISCORD_BOT_TOKEN` and `DISCORD_CHANNEL_ID`).
2. On the Actions tab, run **Deal alerts** once with the mode set to **seed**. That commits `state/seen.json` and posts nothing.
3. The two live posts are already tracked in `state/seen.json`. If they ever need to be adopted again, run **Deal alerts** with mode **adopt** and `message_ids` set to `1584765726319972493,1584765736151416935`.
4. Later scheduled attempts clean up ended deals on every start. About every 6 hours they also scan the stores, edit the three boards, and commit the updated state file.

Until that seed has been committed, the scheduled run exits on purpose and posts nothing. Existing `state/seen.json` files without `last_full_check` still load. The next successful full check writes that field. No reseed is required.

The default branch has to allow GitHub Actions to push. The workflow uses `GITHUB_TOKEN` with `contents: write`.

### Scheduled workflows and 60 days of inactivity

GitHub disables scheduled workflows after 60 days without repository activity (commits, issues, or pull requests). Turning a workflow on does not count, and a disabled schedule does not turn itself back on. You re-enable it from the Actions tab.

`.github/workflows/keepalive.yml` commits a timestamp to `.github/keepalive` on the first day of each month, which is repository activity. Deal-state commits also count, but a quiet stretch with no board changes would not. The keepalive only helps if it runs before the 60 days are up. If both schedules have already been disabled, run the keepalive workflow by hand (or push any commit) and re-enable the workflows on the Actions tab.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

Tests use saved responses under `tests/fixtures/` (Steam search HTML, a Steam query page, Steam playtest search and store pages, the steamplaytests.com list, the PlayStation Blog RSS feed, PlayStation Plus overlap and year-rollover feeds, a PlayStation Store deals page, Epic Games Store promotions, the Epic Top Sellers chart, Xbox Game Deals, and Xbox DisplayCatalog products). They cover parsing, the discount cutoff, Discord embed formatting, Eastern Time sale ends, PlayStation Store 403 retries, Epic giveaway windows, Epic paid-deal selection, Xbox paid-deal selection, Steam overlap, Steam playtest open-state checks, playtest end dates, store failures that must not blank a board, in-place board edits, unchanged boards that make no Discord request, empty boards that refill the same message, 404 recreation, 5xx/timeout/429 failures that must not create a second post, Discord size limits, migration from the current `state/seen.json`, message cleanup, PlayStation Plus cutoff timing, PlayStation Plus month overlap, PS5 product-page checks, adopt, webhook-token redaction, hourly scheduled attempts, skipped scans after a recent success, and retries after a failed check. They do not call the network.
