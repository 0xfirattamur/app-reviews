# Paging and cursors

`fetch()` walks every page for you. When you need to own the loop (to checkpoint progress, to resume in another process, or to rate-limit yourself), use the lower rungs.

If you only want the reviews and not the pages, skip to [Streaming reviews](#streaming-reviews): `iter_reviews()` is the rung between `iter_pages()` and `fetch()`, and it is what most streaming code wants.

______________________________________________________________________

## One page at a time

`fetch_page()` fetches exactly one page and hands back the cursor. That page can cost more than one request: the HTTP client's retries apply, and the App Store RSS feed may ask the same page again as XML when the JSON feed answers it empty or unreadable:

```
from app_reviews import AppStoreReviews

with AppStoreReviews() as client:
    page = client.fetch_page("324684580", country="us")
    print(len(page.reviews), page.next_cursor)
```

`next_cursor` is opaque. Persist it verbatim and pass it back to resume:

```
with AppStoreReviews() as client:
    page = client.fetch_page("324684580", country="us", cursor=saved_cursor)
```

A cursor only means something to the app, country and client settings that issued it, so it records them. Resuming it under different ones raises `ValueError` ("this cursor was produced for a different app, country or client settings") before any request is sent. For `AppStoreReviews` with `auth`, the client settings are `server_ratings`, `server_territories` and `server_sort`. The cursor's format is not part of the API; do not parse or build one. Cursors saved by version 1.3 carry no record and are still accepted as they are.

`next_cursor is None` means there are no more pages.

A failed page comes back with `page.error` set rather than raising, including a credential token exchange that fails mid-request. `AuthError` is the exception: an unusable credential raises on every rung.

______________________________________________________________________

## Iterating one country

`iter_pages()` drives the loop and owns the `since` early stop:

```
from datetime import datetime, timedelta, UTC

since = datetime.now(UTC) - timedelta(days=2)

for page in client.iter_pages("324684580", country="us", since=since):
    store(page.reviews)
    checkpoint(page.next_cursor)
```

The last page yielded carries `stopped_because`: `"exhausted"`, `"limit"`, `"since"`, `"cycle"`, `"stalled"`, `"max_pages"` or `"error"`. Every earlier page has `stopped_because is None`. See [Models](https://0xfirattamur.github.io/app-reviews/reference/models/#stopreason) for what each value means and [Source capabilities](https://0xfirattamur.github.io/app-reviews/reference/capabilities/index.md) for which sources honor `since`.

`iter_pages()` also accepts `limit`, which bounds *this walk*: it stops once `limit` reviews have been yielded across pages.

```
for page in client.iter_pages("324684580", country="us", limit=100):
    store(page.reviews)
```

`fetch()` does not always apply the same bound for the same `limit`. It drives the identical page walk internally, but decides for itself whether stopping early is safe, and exhausts pagination instead when it is not: with a non-newest `sort`, or on a source that does not guarantee newest-first ordering, since neither lets it know in advance which of the first `limit` reviews fetched will be the ones the caller actually wants. With a `ratings`/`until` filter on a newest-first `Sort.NEWEST` walk, it stops once `limit` *matching* reviews have been collected, rather than `limit` unfiltered ones. See [Source capabilities](https://0xfirattamur.github.io/app-reviews/reference/capabilities/index.md) for which sources guarantee newest-first ordering.

`aiter_pages()` is the async twin. If you stop consuming it early, wrap the stream in `contextlib.aclosing()` so leaving the context closes it explicitly:

```
import asyncio
from contextlib import aclosing

from app_reviews import AppStoreReviews


async def main():
    async with (
        AppStoreReviews() as client,
        aclosing(client.aiter_pages("324684580", country="us")) as pages,
    ):
        async for page in pages:
            print(len(page.reviews), page.next_cursor)
            break


asyncio.run(main())
```

The client context closes the connection pool it owns; the `aclosing` context closes the stream before the client exits. These are separate lifetimes: `async with client` alone does not close a suspended stream. A caller's `break` leaves the outer async generator suspended. Its inner page walk is closed when the outer generator returns (including when it reaches `limit`) or is explicitly closed, not merely when the caller leaves `async for`.

______________________________________________________________________

## Streaming reviews

Reach for `iter_pages()` when you care about pages: cursors, checkpoints, per-page errors. When you just want reviews, `iter_reviews()` yields them one at a time and spans countries, so the nested loop disappears:

```
for review in client.iter_reviews("324684580", countries=["us", "gb"]):
    handle(review)
```

versus the same thing a rung lower:

```
for country in ["us", "gb"]:
    for page in client.iter_pages("324684580", country=country):
        for review in page.reviews:
            handle(review)
```

The difference from `fetch()` is memory, not convenience. `fetch()` filters, sorts and limits across the whole corpus, so it must hold every review of every country before it returns anything; with `Country.ALL` that is 155 storefronts at once. `iter_reviews()` holds one page.

That is also the trade: no cross-country sorting, because that needs the full set in hand. `ratings` and `until` are not arguments of this rung either: both are per-review tests you can apply to the stream yourself. Reviews arrive in fetch order, country by country, walked in sequence rather than concurrently, because a concurrent fan-out would have to buffer to put results back in order, which is the cost this rung exists to avoid.

`limit` here means "yield at most this many", counted across countries, not `fetch()`'s "the N best under `sort`". `since` behaves as it does in `iter_pages()`, stopping the walk early where the source guarantees ordering.

Because a generator has nowhere to hand a `FetchError` back, a country whose walk fails is logged at WARNING and skipped. Pass `on_page` to receive every page as data, failures included:

```
def on_page(country, page):
    if page.error is not None:
        report(country, page.error)


for review in client.iter_reviews("324684580", countries=["us", "gb"], on_page=on_page):
    handle(review)
```

It is called with `(country, page)` once per fetched page, empty and failed ones included, before that page's reviews are yielded. `country` is `None` for a global source. `page.reviews` counts what was fetched, before `since` and `limit` trim what is yielded. The callback runs inline on both twins, so keep it quick; an exception from it ends the stream.

`aiter_reviews()` is the async twin. As with async pages, explicitly close the outer stream if you break early:

```
import asyncio
from contextlib import aclosing

from app_reviews import AppStoreReviews


async def main():
    async with (
        AppStoreReviews() as client,
        aclosing(
            client.aiter_reviews("324684580", countries=["us", "gb"])
        ) as reviews,
    ):
        async for review in reviews:
            print(review.body)
            break


asyncio.run(main())
```

Leaving `aclosing` closes the review stream and its inner country/page generators before the owning client's context closes its connection pool.

______________________________________________________________________

## Deadline and memory bounds

Two limits shape a long walk, and they differ between the sync and async twins.

**Time per request.** `HttpClient(max_duration=...)` (120 seconds by default) caps one attempt, body read included, so a server that trickles a response cannot hold a walk open forever. The async twins cancel the attempt at the deadline. The sync twins cannot interrupt a read that is in progress: they check the deadline between body chunks, and each socket wait is capped by `timeout`, so a sync attempt can overrun `max_duration` by up to a few socket waits before it is abandoned. Set `timeout` as well when a tight bound matters on the sync path.

**Memory per fetch.** `fetch()` keeps every review it collects, `raw` payload included, until it returns. For each country that is up to `max_pages` pages of reviews, and `Country.ALL` multiplies it by 155 storefronts. Bound a large walk with `max_pages` and `limit`, or stream it with `iter_reviews()` (or `aiter_reviews()`), which holds one page at a time.

______________________________________________________________________

## Errors

`iter_pages()` reports failures rather than raising: a failed page is yielded with `.error` set and the walk stops, so you keep the pages you already consumed. The one exception is `AuthError`: an unusable credential is configuration that every country and page would repeat, so it is raised rather than reported N times:

```
for page in client.iter_pages("324684580", country="us"):
    if page.error:
        if page.error.retryable:
            schedule_retry(page.error)
        break
    store(page.reviews)
```

See [Models](https://0xfirattamur.github.io/app-reviews/reference/models/#fetcherror) for `ErrorKind`.
