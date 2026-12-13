# Changelog

All notable changes to `app-reviews` are recorded here. Release details for
recent versions are also kept in
[`.github/release-notes`](https://github.com/0xfirattamur/app-reviews/tree/main/.github/release-notes).

## Unreleased

## [1.4.0] - 2026-12-13

Failure checks, scoped cursors, hashable reviews, and hardened store boundaries.
Review equality and serialized output have changed; see the
[release notes](https://github.com/0xfirattamur/app-reviews/blob/main/.github/release-notes/v1.4.0.md#migration) before upgrading.

### Added

- `FetchResult.ok` is `True` when no country failed, the same test as `not
  result.errors`.
- `Review.key` is the `(store, source, id)` tuple to deduplicate reviews on.
- `AppVersionEntry.to_dict()` and `AppStoreVersion.to_dict()` return JSON-safe
  dicts with ISO 8601 dates.
- `Country.AFRICA` groups the Sub-Saharan African storefronts, and
  `Country.MIDDLE_EAST` is documented as including only `DZ`, `EG` and `TN` from
  North Africa.
- Cursors from `fetch_page` and `iter_pages` now record their app, country and
  client settings, and resuming one under different settings raises `ValueError`
  before any request is sent; cursors saved by 1.3 still work.
- `FetchResult.to_dict()` now starts with `"schema_version": 1`, so a stored
  envelope can be told apart if its shape changes.
- `GooglePlayReplies.reply()` and `areply()` accept a `Review` from
  `GooglePlayReviews(auth=...)` in place of a review id, and `package_name` is
  optional when one is given.

### Changed

- `Review` equality and hash now ignore `raw` and `fetched_at`, so
  `set(reviews)` deduplicates reviews whose remaining fields match. Use
  `Review.key` for identity-only deduplication.
- `AppStoreVersion` is now hashable; its `release_notes` still count for
  equality.

### Fixed

- A non-string App Store `private_key`, or a non-string `client_email`,
  `private_key` or `token_uri` in a Google service account, now raises
  `AuthError` when the key is loaded instead of a bare `TypeError`.
- `HttpClient` decodes a response naming a charset Python does not know
  (`Content-Type: ...; charset=bogus`) as UTF-8 instead of raising
  `LookupError`.
- `HttpResponse.body` is left out of `repr()`, so a token-exchange body cannot
  leak through logs or tracebacks.
- `Retry-After` reads only plain ASCII digits as seconds and ignores an
  overflowing date, so a hostile header (`1_0`, `inf`, `Sun, 06 Nov 1994
  08:49:37 +9999999999999999`) no longer crashes a request, and retry schedules
  past 1023 attempts no longer overflow.
- Store responses nested deeper than Python can parse are now reported as
  `ParseError`, or as a page `error` of kind `"parse"`, instead of raising
  `RecursionError`.
- `HttpClient` rebuilds its async pool when the running event loop changes, so
  one client reused across separate `asyncio.run()` calls no longer fails with
  `Event loop is closed`.
- `GooglePlayReviews` token exchange now raises `AuthError` when Google answers
  400 with `invalid_grant`, `invalid_client` or `unauthorized_client`, instead
  of a request error.
- `GooglePlayReviews` now reports a rejected page token as a `FetchError` of
  kind `"request"` instead of ending the walk as if the reviews had run out.
- `fetch()` / `afetch()` stop starting queued country walks after a fatal error
  such as `AuthError`, instead of running every remaining country against the
  rejected credential.
- `HttpClient(retry=RetryConfig(timeout=...))` now uses `RetryConfig.timeout`
  for requests; an explicit `HttpClient(timeout=...)` still wins.
- `RetryConfig` now rejects `bool` counts, `nan` or infinite `timeout`,
  `backoff_factor` and `max_backoff`, and `retry_on` entries that are not HTTP
  status codes.
- `GooglePlayReviews` token exchange now raises `ParseError` for a missing,
  empty or non-string `access_token`, and caps `expires_in` at one hour.
- `AppStoreReviews`, `AppStoreVersions`, `AppStoreReplies`, `GooglePlayReviews`
  and `GooglePlayReplies` now raise `ValueError` for an id or country of `.` or
  `..` instead of sending a request to another path, and `AppStoreSearch` no
  longer treats non-ASCII digits such as `²` as a trackId.
- `AppStoreVersions.versions()` and `aversions()` now raise `ParseError` when
  `links.next` repeats a page or the walk passes `AppStoreVersions.MAX_PAGES`,
  instead of returning a partial list or never ending.
- `AppStoreSearch.lookup()` and `alookup()` now raise `ParseError` when the
  store returns a result with no usable app, instead of returning `None` as if
  the app did not exist.
- `reply()` and `areply()` on `AppStoreReplies` and `GooglePlayReplies` now
  raise `ReplyOutcomeUnknownError` for HTTP 408 and 425 instead of
  `ReplyRejectedError`, since the store may have applied the write.
- `ReviewReply.updated_at` is now timezone-aware for App Store Connect replies
  whose `lastModifiedDate` carries no offset, read as UTC like `Review`
  timestamps.
- `GooglePlaySearch` and `AppStoreSearch.version_history()` now parse a page
  full of unclosed script markers in linear time instead of stalling.
- `aiter_reviews()` and `aiter_pages()` explicitly close their inner page walks
  when the outer generator returns (including at a `limit`) or is closed. A
  caller's early `break` does not close that generator: use
  `contextlib.aclosing()` around the stream for prompt cleanup.
- `close()` and `aclose()` on a client whose async pool was built under an event
  loop that has since closed (`asyncio.run(client.afetch(...))` then
  `client.close()`) no longer raise `Event loop is closed`.
- `GooglePlayReplies.get_reply()` and `aget_reply()` skip a non-object entry in
  the review's `comments` instead of raising `ParseError`.
- `AppStoreVersions` refuses a `links.next` carrying control characters, a
  fragment or user-info, the same way `AppStoreReviews` does, instead of
  following it with the JWT.
- `Review` now raises `ValueError` when its `source` does not belong to its
  `store`.

## [1.3.0] - 2026-10-25

Developer replies, Play device data and translation on fetched reviews, App
Store Connect server-side filters, a page callback for streams, and malformed
store answers reported instead of read as empty. Backward compatible.

### Added

- `Review.developer_reply`: reviews fetched through App Store Connect (now
  requested with `include=response`) or the Play Developer API carry the
  developer's reply as a `ReviewReply`, with no extra request per review.
- Play Developer API fields on `Review`: `device`, `device_metadata` (a new
  `DeviceMetadata`), `thumbs_up_count`, `thumbs_down_count`, `app_version_code`
  and `android_os_version`. `None` means not reported; an unusable value costs
  only that field.
- `GooglePlayReviews(translation_language=...)` asks the Developer API to
  translate reviews; `body` holds the translation and `Review.original_text` the
  reviewer's own words.
- `AppStoreReviews(server_ratings=..., server_territories=..., server_sort=...)`
  makes App Store Connect filter by rating and territory and order the pages
  before sending them. `ConnectSort` names the orders; any order but
  `"-createdDate"` turns off the newest-first early stops.
- `iter_reviews(on_page=...)` / `aiter_reviews(on_page=...)` calls back with
  `(country, page)` for every fetched page, failures included, so a stream can
  see what `fetch()` keeps on its outcomes.
- `ReviewReply.to_dict()` and `DeviceMetadata.to_dict()`.

  All new `Review` fields are keyword-only and default to `None`, so 1.2
  positional construction is unchanged; `Review.to_dict()` now includes them.

- `PageResult.xml_fallback_error` and `CountryOutcome.xml_fallback_error`, with
  the derived `FetchResult.xml_fallback_errors`: when the App Store RSS JSON feed
  answers a page empty and the XML feed asked to confirm it cannot be read, the
  parse failure is now kept as a diagnostic instead of only logged. The page
  still counts as the JSON answer; `error` and `stopped_because` are unchanged.
  `to_dict()` on all three includes the new key.

### Changed

- An iTunes Search or Lookup response without its `results` envelope now raises
  `ParseError` instead of reading as no results. A valid `{"results": []}` is
  still empty.
- An App Store RSS JSON body without its `feed` envelope is a parse failure that
  goes through the existing XML recovery, instead of reading as an exhausted
  storefront. A feed with no `entry` is still a valid empty page.
- Google Play search raises `ParseError` when the results section holds entries
  but none of them can be read. Genuinely empty results and partly readable
  pages behave as before.
- Internal helpers outside every `__all__` were renamed:
  `app_reviews.googleplay.developer_api.protobuf_timestamp` is now
  `parse_protobuf_timestamp`, and `models.result.to_aware_datetime` takes
  `boundary` instead of `d`.

### Fixed

- `fetch_page()` / `afetch_page()` report a failed token exchange (or any other
  raised package error except `AuthError`) on `PageResult.error`, as the page
  walks already did, instead of raising it.
- Google Play release dates and App Store version-history dates parse under any
  process locale; a non-English `LC_TIME` used to drop them or raise.
- A Google Play price too large for a float degrades to `"Unknown"` instead of
  aborting the whole search or lookup.
- `max_duration` now also covers a response that arrives late with no body, and
  each socket wait is capped at the attempt budget. Async attempts are
  cancelled at the deadline; a sync attempt can still overrun by a few socket
  waits before it is rejected.

### Documentation

- Correct outdated reply support, client inventory, authentication setup, token
  refresh, pagination budgets, filtering, and connection-pooling descriptions.
- Include replies and version history in the feature overviews and align model
  reference fields with the public API.

See the [v1.3.0 release notes](https://github.com/0xfirattamur/app-reviews/blob/main/.github/release-notes/v1.3.0.md).

## [1.2.0] - 2026-09-28

Reply to reviews on both stores, list App Store versions from App Store Connect,
and pass credentials without a key file. Backward compatible.

### Added

- `AppStoreAuth(key_id, issuer_id, key_path=None, private_key=None)` takes the
  `.p8` either as a path or as PEM text, and `GooglePlayAuth(
  service_account_path=None, service_account_info=None)` takes the service
  account either as a path or as the parsed JSON mapping. Each needs exactly one
  of its two sources (`ValueError` otherwise); neither shows the key in `repr`
  or in the frames of a validation error.
- `AppStoreReplies(auth)` with `reply()`, `get_reply()`, and `delete_reply()`,
  and `GooglePlayReplies(auth)` with `reply(..., package_name=)` and
  `get_reply(..., package_name=)`, each with an async twin. They create or
  replace, read, and (App Store only) delete the developer reply through App
  Store Connect `customerReviewResponses` and the Play Developer API
  `reviews.reply` / `reviews.get`.
- `ReviewReply(review_id, reply_id, text, state, updated_at)` and
  `ReplyState = Literal["published", "pending"]`. Apple can keep a reply
  `"pending"` for up to 24 hours.
- `ReplyRejectedError(reason)`, a `RequestError`: the store refused the reply,
  or a Play reply was over 350 characters (`reason="too_long"`, raised before
  sending). `ReplyOutcomeUnknownError`, an `HttpError`: a write timed out, lost
  its connection, or got a 5xx, so it may or may not have taken effect.
- `RateLimitError.retry_after`, the wait in seconds a 429 asked for, on reads and
  writes alike.
- `AppStoreVersions(auth).versions(app_id)` / `aversions()`, returning
  `list[AppStoreVersion]` from App Store Connect `appStoreVersions`, with
  `whatsNew` per locale in `release_notes`. The official API has no release
  date: `created_at` (`createdDate`) and `earliest_release_date`
  (`earliestReleaseDate`) are named for what they are, `state` is
  `appVersionState`, and `AppStoreSearch.version_history()` remains the source
  for release dates.
- `HttpClient.send_once(method, url, body=, headers=)` / `asend_once()`: one
  attempt, never retried and never redirected, for a request that must not be
  applied twice. `HttpResponse.retry_after` carries the final attempt's
  `Retry-After`.

### Changed

- Reply writes are never retried, whatever `RetryConfig` says, and never follow
  a redirect, since following a 307/308 re-sends the write; a 3xx raises
  `ReplyOutcomeUnknownError`. Reads, token exchanges, and every other request
  keep the normal retry policy.
- A 429 from the Google token exchange now carries `RateLimitError.retry_after`.
- `GoogleAuth` also takes `service_account_info=`; `service_account_path` (by
  position or keyword) works as before, and exactly one of the two is required.

### Fixed

- A service-account file that is truncated or not UTF-8 no longer leaves its
  contents, private key included, in the frames of the raised `AuthError`. A
  `.p8` or service-account file that is not UTF-8 raises `AuthError` instead
  of `UnicodeDecodeError`.

See the [v1.2.0 release notes](https://github.com/0xfirattamur/app-reviews/blob/main/.github/release-notes/v1.2.0.md).

## [1.1.0] - 2026-09-28

A shared rate limit for processes that fetch many apps from one address, App
Store release history with exact dates, and App Store reviews read from the XML
feed when the JSON feed comes back empty. Backward compatible except for one
reclassification: an App Store RSS 403 is now a retryable `rate_limited`
failure instead of `request` (see Changed). The XML fallback also applies
without opting in. Otherwise, omitting the new parameters keeps 1.0.0 behavior.

### Added

- `RateLimiter(rate, burst=1, *, initial_penalty=30.0, max_penalty=900.0)`, a
  thread-safe and asyncio-safe token bucket one process can share across every
  client, thread, and task. `penalize(seconds)` pauses every holder.
- `rate_limiter=` on `HttpClient`, `AppStoreReviews`, `GooglePlayReviews`,
  `AppStoreSearch`, and `GooglePlaySearch`. Every attempt, retries included,
  takes a token. A 429, or a 403 from a credential-free request, pauses the
  limiter for `Retry-After`, else for 30 seconds doubling per consecutive
  throttled answer, capped at `max_penalty`; a success resets the doubling.
  Passing it alongside `http=` raises `TypeError`, like `proxy=` and `retry=`.
- `RequestLimiter`, the protocol `rate_limiter=` accepts: `acquire()`,
  `aacquire()`, and `record(status, retry_after)`, which `HttpClient` calls once
  per response (not for a transport failure, nor for a 403 on a credentialed
  request). `RateLimiter` implements it; any other object with those methods,
  such as a limiter shared across processes, can be passed instead.
- `AppStoreSearch.version_history(app_id, *, country="us")` and
  `aversion_history()`, returning the app's App Store "Version History" as
  `list[AppVersionEntry]`, newest first. Read from the public product page
  through the client's `HttpClient`, so `proxy=`, `retry=`, and `rate_limiter=`
  apply. An unknown app (HTTP 404) or a page without a history returns `[]`; a
  history that cannot be read raises `ParseError`. This is a scraped source:
  best-effort, App Store only, and it may break when Apple changes the page. An
  official source from App Store Connect is planned for 1.2.0.
- `AppVersionEntry(version, released_at, release_notes)`, a frozen dataclass
  exported from `app_reviews`. `released_at` is timezone-aware UTC, and
  `release_notes` is named like `AppMetadata.release_notes`.
- `AppMetadata.release_notes`, the current version's "What's New" text: from
  iTunes `releaseNotes` on every App Store result, and from the Google Play
  detail page on `lookup()` and the featured search hit. `None` when absent.
- `PageResult.feed_format` and `CountryOutcome.feed_format` (`"json"`, `"xml"`,
  or `None`), also in both `to_dict()` envelopes, and the `FeedFormat` type.
  They say which App Store RSS feed answered; `None` for other sources.

### Fixed

- App Store RSS pages the JSON feed answers 200 with no entries, or with an
  unreadable body, are asked again from the same page's XML (Atom) feed, and
  its entries are used when it has any. Duolingo, Spotify, Facebook, and
  Instagram storefronts have been seen answering an empty JSON page 1 while the
  XML page held 50 reviews, which 1.0.0 reported as an exhausted storefront.
  The XML request goes through the same `HttpClient`, so retry, proxy, and rate
  limiter apply. It is made on page 1, and on a later page unless the previous
  page was short. Both feeds empty is still a normal `"exhausted"`; an
  unreadable XML body leaves the JSON answer standing; a failed XML request is
  reported as the page's `FetchError`.

### Changed

- An App Store RSS 403 is now `FetchError(kind="rate_limited", retryable=True,
  status=403)` instead of a non-retryable `request` failure. The feed answers
  403 while it throttles an address. Credentialed endpoints keep 403 as `auth`,
  and the 403 is not retried inside the package.

See the [v1.1.0 release notes](https://github.com/0xfirattamur/app-reviews/blob/main/.github/release-notes/v1.1.0.md).

## [1.0.0] - 2026-09-22

The first stable API release.

### Added

- Complete `FetchResult.to_dict()` envelopes with reviews, outcomes, errors,
  retryability, stop reasons, skipped-record counts, and optional raw payloads.
- Explicit `max_pages` request budgets across buffered and streaming review
  fetches.
- Context management plus public protocol and transport types for typing,
  lower-level use, and direct built-in provider integration. Custom providers
  cannot be injected into the high-level clients or paging engine in v1.
- Root exports for `HttpResponse`, `ReviewProvider`, `TokenSource`, and the new
  non-retryable `RequestError` classification.
- Reviewer language and legacy-title mapping for Google Play's official API.

### Changed

- Review IDs are required. Naive timestamps get UTC attached; already-aware
  offsets are preserved.
- Date-only `until` filters include the complete UTC day.
- The default multi-storefront concurrency is capped at eight.
- Negative limits raise; zero limits and explicit empty or all-blank country
  collections make no requests.
- Google Play rejects any nonblank review-country selection before network I/O;
  its search and metadata storefront selector remains supported.
- Permanent HTTP client errors are non-retryable and RSS access blocks receive a
  source-appropriate classification.
- Google Play prices retain the storefront's formatted currency.
- Provider pages report malformed records instead of silently losing them.

### Security

- App Store Connect pagination cursors are bound to the expected review endpoint
  and app before a credential-bearing request is sent.

See the [v1.0.0 release notes](https://github.com/0xfirattamur/app-reviews/blob/main/.github/release-notes/v1.0.0.md) for migration
instructions.

## [0.6.0] - 2026-08-02

Introduced the page/cursor ladder, native async entry points, typed outcomes,
pooled connections, bounded retry behavior, and a redesigned public review API.
This was a breaking prerelease. See the
[v0.6.0 release notes](https://github.com/0xfirattamur/app-reviews/blob/main/.github/release-notes/v0.6.0.md).

## [0.5.0] - 2026-07-29

Removed the terminal UI and CLI, made the package library-focused, and corrected
review identifiers. See the
[v0.5.0 release notes](https://github.com/0xfirattamur/app-reviews/blob/main/.github/release-notes/v0.5.0.md).

## [0.4.0] - 2026-04-09

Added the earlier unified review/search API and expanded tests and packaging.

## [0.3.1] - 2026-04-08

Corrected prerelease packaging and provider behavior.

## [0.3.0] - 2026-04-08

Expanded store search and review fetching capabilities.

## [0.2.1] - 2026-04-07

Corrected metadata and distribution details.

## [0.2.0] - 2026-04-07

Added the first cross-store public API.

## [0.1.1] - 2026-04-04

Corrected initial package behavior and metadata.

## [0.1.0] - 2026-04-04

Initial release.

[1.3.0]: https://github.com/0xfirattamur/app-reviews/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/0xfirattamur/app-reviews/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/0xfirattamur/app-reviews/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/0xfirattamur/app-reviews/compare/v0.6.0...v1.0.0
[0.6.0]: https://github.com/0xfirattamur/app-reviews/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/0xfirattamur/app-reviews/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/0xfirattamur/app-reviews/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/0xfirattamur/app-reviews/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/0xfirattamur/app-reviews/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/0xfirattamur/app-reviews/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/0xfirattamur/app-reviews/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/0xfirattamur/app-reviews/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/0xfirattamur/app-reviews/releases/tag/v0.1.0
[1.4.0]: https://github.com/0xfirattamur/app-reviews/compare/v1.3.0...v1.4.0
