"""GooglePlayReplies against a mocked Developer API transport."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import httpx
import pytest

from app_reviews import (
    AuthError,
    GooglePlayAuth,
    GooglePlayReplies,
    HttpClient,
    NotFoundError,
    ParseError,
    RateLimitError,
    ReplyOutcomeUnknownError,
    ReplyRejectedError,
    ReviewReply,
)
from app_reviews.googleplay.auth import GoogleAuth
from tests.app_reviews.concurrency import ObservedLock
from tests.app_reviews.factories import make_review, service_account_json
from tests.app_reviews.transport import client_for

_REVIEWS = (
    "https://androidpublisher.googleapis.com/androidpublisher/v3"
    "/applications/com.example.app/reviews"
)


class _Api:
    """Answers the token exchange itself; queues answers for everything else."""

    def __init__(self, *responses: httpx.Response) -> None:
        self.requests: list[httpx.Request] = []
        self.token_exchanges = 0
        self._responses = list(responses)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            self.token_exchanges += 1
            return httpx.Response(200, json={"access_token": "tok"})
        self.requests.append(request)
        return (
            self._responses.pop(0) if len(self._responses) > 1 else self._responses[0]
        )


def _replies(handler, *, retries: int = 3) -> GooglePlayReplies:
    auth = GooglePlayAuth(service_account_info=service_account_json())
    return client_for(GooglePlayReplies, handler, retries=retries, auth=auth)


def _reply_result(text="Thanks!") -> dict:
    return {"result": {"replyText": text, "lastEdited": {"seconds": "1790000000"}}}


def _review(*comments: dict) -> dict:
    return {"reviewId": "gp-1", "authorName": "A", "comments": list(comments)}


_USER = {"userComment": {"text": "Great", "starRating": 5}}


def _play_review(**overrides):
    fields = {
        "store": "googleplay",
        "source": "googleplay_official",
        "id": "gp-1",
        "app_id": "com.example.app",
    }
    return make_review(**(fields | overrides))


class TestReplyToReview:
    def test_sends_to_the_reviews_own_id_and_package(self):
        api = _Api(httpx.Response(200, json=_reply_result()))

        reply = _replies(api).reply(_play_review(), "Thanks!")

        assert str(api.requests[0].url) == f"{_REVIEWS}/gp-1:reply"
        assert json.loads(api.requests[0].content) == {"replyText": "Thanks!"}
        assert reply.review_id == "gp-1"

    async def test_async_twin_sends_the_same_request(self):
        api = _Api(httpx.Response(200, json=_reply_result()))

        await _replies(api).areply(_play_review(), "Thanks!")

        assert str(api.requests[0].url) == f"{_REVIEWS}/gp-1:reply"

    def test_matching_package_name_is_accepted(self):
        api = _Api(httpx.Response(200, json=_reply_result()))

        _replies(api).reply(_play_review(), "Hi", package_name="com.example.app")

        assert len(api.requests) == 1

    def test_mismatched_package_raises_before_any_request(self):
        api = _Api(httpx.Response(200, json=_reply_result()))

        with pytest.raises(ValueError, match="does not match"):
            _replies(api).reply(_play_review(), "Hi", package_name="com.other")

        assert api.requests == []

    def test_scraper_review_raises_before_any_request(self):
        api = _Api(httpx.Response(200, json=_reply_result()))
        scraped = _play_review(source="googleplay_scraper")

        with pytest.raises(ValueError, match="googleplay_scraper"):
            _replies(api).reply(scraped, "Hi")

        assert api.requests == []

    def test_id_without_package_name_raises_before_any_request(self):
        api = _Api(httpx.Response(200, json=_reply_result()))

        with pytest.raises(ValueError, match="package_name"):
            _replies(api).reply("gp-1", "Hi")

        assert api.requests == []

    async def test_async_id_without_package_name_raises(self):
        api = _Api(httpx.Response(200, json=_reply_result()))

        with pytest.raises(ValueError, match="package_name"):
            await _replies(api).areply("gp-1", "Hi")

        assert api.requests == []


class TestReply:
    def test_posts_reply_text_and_returns_a_published_reply(self):
        api = _Api(httpx.Response(200, json=_reply_result()))

        reply = _replies(api).reply("gp-1", "Thanks!", package_name="com.example.app")

        request = api.requests[0]
        assert request.method == "POST"
        assert str(request.url) == f"{_REVIEWS}/gp-1:reply"
        assert request.headers["authorization"] == "Bearer tok"
        assert json.loads(request.content) == {"replyText": "Thanks!"}
        assert reply == ReviewReply(
            review_id="gp-1",
            reply_id=None,
            text="Thanks!",
            state="published",
            updated_at=datetime.fromtimestamp(1790000000, tz=UTC),
        )

    def test_exactly_350_characters_is_sent(self):
        api = _Api(httpx.Response(200, json=_reply_result("x" * 350)))

        _replies(api).reply("gp-1", "x" * 350, package_name="com.example.app")

        assert len(api.requests) == 1

    def test_351_characters_is_rejected_before_any_request(self):
        api = _Api(httpx.Response(200, json=_reply_result()))

        with pytest.raises(ReplyRejectedError) as caught:
            _replies(api).reply("gp-1", "x" * 351, package_name="com.example.app")

        assert caught.value.reason == "too_long"
        assert api.requests == []
        assert api.token_exchanges == 0

    async def test_the_async_pre_check_sends_nothing_either(self):
        api = _Api(httpx.Response(200, json=_reply_result()))

        with pytest.raises(ReplyRejectedError, match="351"):
            await _replies(api).areply(
                "gp-1", "x" * 351, package_name="com.example.app"
            )

        assert api.requests == []

    @pytest.mark.parametrize("status", [500, 503])
    def test_a_5xx_is_sent_once_and_its_outcome_is_unknown(self, status):
        api = _Api(httpx.Response(status))

        with pytest.raises(ReplyOutcomeUnknownError):
            _replies(api).reply("gp-1", "Thanks!", package_name="com.example.app")

        assert len(api.requests) == 1

    def test_a_dropped_connection_is_sent_once_and_its_outcome_is_unknown(self):
        calls = []

        def handler(request):
            if request.url.host == "oauth2.googleapis.com":
                return httpx.Response(200, json={"access_token": "tok"})
            calls.append(request)
            raise httpx.RemoteProtocolError("peer closed", request=request)

        with pytest.raises(ReplyOutcomeUnknownError):
            _replies(handler).reply("gp-1", "Thanks!", package_name="com.example.app")

        assert len(calls) == 1

    async def test_the_async_write_is_not_retried(self):
        api = _Api(httpx.Response(502))

        with pytest.raises(ReplyOutcomeUnknownError):
            await _replies(api).areply("gp-1", "Hi", package_name="com.example.app")

        assert len(api.requests) == 1

    @pytest.mark.parametrize("asynchronous", [False, True])
    async def test_a_redirected_write_is_not_followed(self, asynchronous):
        """Following a 307/308 would make httpx post the reply a second time."""
        api = _Api(
            httpx.Response(307, headers={"Location": f"{_REVIEWS}/elsewhere"}),
            httpx.Response(200, json=_reply_result()),
        )
        replies = _replies(api)

        with pytest.raises(ReplyOutcomeUnknownError):
            if asynchronous:
                await replies.areply("gp-1", "Hi", package_name="com.example.app")
            else:
                replies.reply("gp-1", "Hi", package_name="com.example.app")

        assert len(api.requests) == 1

    def test_a_429_is_rate_limited_with_the_asked_wait(self):
        api = _Api(httpx.Response(429, headers={"Retry-After": "30"}))

        with pytest.raises(RateLimitError) as caught:
            _replies(api).reply("gp-1", "Hi", package_name="com.example.app")

        assert caught.value.retry_after == 30.0
        assert len(api.requests) == 1

    def test_a_403_without_the_permission_is_an_auth_error(self):
        body = {"error": {"code": 403, "status": "PERMISSION_DENIED"}}

        with pytest.raises(AuthError):
            _replies(_Api(httpx.Response(403, json=body))).reply(
                "gp-1", "Hi", package_name="com.example.app"
            )

    def test_a_4xx_refusal_carries_googles_status(self):
        body = {
            "error": {
                "code": 400,
                "message": "Reply text is too long.",
                "status": "INVALID_ARGUMENT",
            }
        }

        with pytest.raises(ReplyRejectedError) as caught:
            _replies(_Api(httpx.Response(400, json=body))).reply(
                "gp-1", "Hi", package_name="com.example.app"
            )

        assert caught.value.reason == "INVALID_ARGUMENT"
        assert "Reply text is too long." in str(caught.value)

    def test_an_accepted_reply_with_an_unreadable_answer_is_a_parse_error(self):
        with pytest.raises(ParseError, match="accepted"):
            _replies(_Api(httpx.Response(200, json={}))).reply(
                "gp-1", "Hi", package_name="com.example.app"
            )

    def test_the_package_and_review_cannot_retarget_the_request(self):
        api = _Api(httpx.Response(200, json=_reply_result()))

        _replies(api).reply("../x", "Hi", package_name="../../other")

        assert api.requests[0].url.raw_path == (
            b"/androidpublisher/v3/applications/..%2F..%2Fother/reviews/..%2Fx:reply"
        )


class TestGetReply:
    def test_reads_the_developer_comment(self):
        developer = {
            "developerComment": {"text": "Thanks!", "lastModified": {"seconds": "5"}}
        }
        api = _Api(httpx.Response(200, json=_review(_USER, developer)))

        reply = _replies(api).get_reply("gp-1", package_name="com.example.app")

        assert str(api.requests[0].url) == f"{_REVIEWS}/gp-1"
        assert reply == ReviewReply(
            review_id="gp-1",
            reply_id=None,
            text="Thanks!",
            state="published",
            updated_at=datetime.fromtimestamp(5, tz=UTC),
        )

    def test_a_review_without_a_developer_comment_is_none(self):
        api = _Api(httpx.Response(200, json=_review(_USER)))

        assert _replies(api).get_reply("gp-1", package_name="com.example.app") is None

    def test_an_unknown_review_is_not_found(self):
        with pytest.raises(NotFoundError):
            _replies(_Api(httpx.Response(404))).get_reply(
                "gp-1", package_name="com.example.app"
            )

    def test_reads_are_retried_under_the_normal_policy(self):
        api = _Api(httpx.Response(503), httpx.Response(200, json=_review(_USER)))

        assert _replies(api).get_reply("gp-1", package_name="com.example.app") is None
        assert len(api.requests) == 2

    def test_a_malformed_review_is_a_parse_error(self):
        api = _Api(httpx.Response(200, json={"comments": [{"developerComment": {}}]}))

        with pytest.raises(ParseError):
            _replies(api).get_reply("gp-1", package_name="com.example.app")

    @pytest.mark.parametrize("stray", [None, "text", 7, ["developerComment"]])
    async def test_a_stray_non_object_comment_is_skipped(self, twin, stray):
        developer = {"developerComment": {"text": "Thanks!"}}
        api = _Api(httpx.Response(200, json=_review(stray, _USER, developer)))

        reply = await twin.call(
            _replies(api), "get_reply", "gp-1", package_name="com.example.app"
        )

        assert reply is not None
        assert reply.text == "Thanks!"

    async def test_a_null_developer_comment_is_no_reply(self, twin):
        api = _Api(httpx.Response(200, json=_review(_USER, {"developerComment": None})))

        reply = await twin.call(
            _replies(api), "get_reply", "gp-1", package_name="com.example.app"
        )

        assert reply is None

    async def test_a_null_developer_comment_is_skipped_for_a_later_real_one(self, twin):
        real = {"developerComment": {"text": "Thanks!"}}
        body = _review(_USER, {"developerComment": None}, real)
        api = _Api(httpx.Response(200, json=body))

        reply = await twin.call(
            _replies(api), "get_reply", "gp-1", package_name="com.example.app"
        )

        assert reply is not None
        assert reply.text == "Thanks!"

    async def test_async_get_reply_matches(self):
        developer = {"developerComment": {"text": "Hi"}}
        api = _Api(httpx.Response(200, json=_review(_USER, developer)))

        reply = await _replies(api).aget_reply("gp-1", package_name="com.example.app")

        assert reply is not None
        assert (reply.text, reply.updated_at) == ("Hi", None)


class TestCredentials:
    def test_an_unusable_key_fails_before_anything_is_sent(self):
        calls = []
        replies = GooglePlayReplies(
            GooglePlayAuth(service_account_info={"client_email": ""}),
            http=HttpClient(transport=httpx.MockTransport(calls.append)),
        )

        with pytest.raises(AuthError):
            replies.get_reply("gp-1", package_name="com.example.app")

        assert calls == []

    def test_one_token_serves_several_calls(self):
        api = _Api(httpx.Response(200, json=_review(_USER)))
        replies = _replies(api)

        replies.get_reply("gp-1", package_name="com.example.app")
        replies.get_reply("gp-2", package_name="com.example.app")

        assert api.token_exchanges == 1

    async def test_one_token_serves_several_calls_on_both_paths(self, twin):
        api = _Api(httpx.Response(200, json=_review(_USER)))
        replies = _replies(api)

        await twin.call(replies, "get_reply", "gp-1", package_name="com.example.app")
        await twin.call(replies, "get_reply", "gp-2", package_name="com.example.app")

        assert api.token_exchanges == 1

    async def test_closing_drops_the_token(self, twin):
        api = _Api(httpx.Response(200, json=_review(_USER)))
        replies = _replies(api)
        await twin.call(replies, "get_reply", "gp-1", package_name="com.example.app")

        await twin.call(replies, "close")
        await twin.call(replies, "get_reply", "gp-2", package_name="com.example.app")

        assert api.token_exchanges == 2

    async def test_closing_before_any_request_is_safe(self, twin):
        api = _Api(httpx.Response(200, json=_review(_USER)))

        await twin.call(_replies(api), "close")

        assert api.token_exchanges == 0


class TestTheKeyIsLoadedOnceUnderConcurrentFirstRequests:
    def test_two_threads_asking_at_once_share_one_token_client(self, monkeypatch):
        """One ``GoogleAuth`` serves every thread that makes the first call."""
        built: list[object] = []
        started = threading.Event()
        release = threading.Event()

        class SlowToBuild(GoogleAuth):
            def __init__(self, *args, **kwargs):
                built.append(self)
                started.set()
                assert release.wait(timeout=2)
                super().__init__(*args, **kwargs)

        monkeypatch.setattr("app_reviews.googleplay.api.GoogleAuth", SlowToBuild)
        replies = _replies(_Api(httpx.Response(200, json=_review(_USER))))
        observed_lock = ObservedLock(replies._token_source_lock)
        monkeypatch.setattr(replies, "_token_source_lock", observed_lock)

        with ThreadPoolExecutor(max_workers=2) as threads:
            first = threads.submit(replies.get_reply, "gp-1", package_name="com.app")
            try:
                assert started.wait(timeout=2)
                second = threads.submit(
                    replies.get_reply, "gp-2", package_name="com.app"
                )
                assert observed_lock.second_attempt.wait(timeout=2)
            finally:
                release.set()
            first.result(timeout=2)
            second.result(timeout=2)

        assert len(built) == 1


class TestATimeoutStatusMeansTheOutcomeIsUnknown:
    """A 408 or 425 on a write says the store gave up or declined to process it
    now; it may still have applied the reply, so a caller must not resend blindly."""

    @pytest.mark.parametrize("status", [408, 425])
    async def test_the_write_is_sent_once_and_its_outcome_is_unknown(
        self, twin, status
    ):
        api = _Api(httpx.Response(status))

        with pytest.raises(ReplyOutcomeUnknownError) as caught:
            await twin.call(
                _replies(api), "reply", "gp-1", "Thanks!", package_name="com.example"
            )

        assert len(api.requests) == 1
        assert caught.value.status == status
