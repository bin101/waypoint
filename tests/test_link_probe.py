"""Tests for waypoint.link_probe: deciding whether a LiveTrack link can be
embedded in an iframe, or must fall back to a plain redirect.

Client-side JS cannot reliably detect that a cross-origin page refused to be
framed (a blocked iframe just renders blank; no onerror fires and
contentDocument/contentWindow access doesn't distinguish "blocked" from
"loading"). So the decision is made server-side, once per link, by
inspecting the response headers Garmin actually sends.
"""

from unittest.mock import MagicMock, patch

from waypoint.link_probe import (
    evaluate_cookie_policy,
    evaluate_frame_policy,
    probe_iframe_embeddable,
)


def test_no_restrictive_headers_allows_embedding():
    assert evaluate_frame_policy({}) is True


def test_x_frame_options_deny_blocks_embedding():
    assert evaluate_frame_policy({"X-Frame-Options": "DENY"}) is False


def test_x_frame_options_sameorigin_blocks_embedding():
    # We are never "the same origin" as livetrack.garmin.com.
    assert evaluate_frame_policy({"X-Frame-Options": "SAMEORIGIN"}) is False


def test_header_lookup_is_case_insensitive():
    assert evaluate_frame_policy({"x-frame-options": "deny"}) is False


def test_csp_frame_ancestors_none_blocks_embedding():
    headers = {"Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'"}
    assert evaluate_frame_policy(headers) is False


def test_csp_frame_ancestors_self_blocks_embedding():
    headers = {"Content-Security-Policy": "frame-ancestors 'self'"}
    assert evaluate_frame_policy(headers) is False


def test_csp_frame_ancestors_wildcard_allows_embedding():
    headers = {"Content-Security-Policy": "frame-ancestors *"}
    assert evaluate_frame_policy(headers) is True


def test_csp_without_frame_ancestors_directive_allows_embedding():
    headers = {"Content-Security-Policy": "default-src 'self'"}
    assert evaluate_frame_policy(headers) is True


# Cookies: a cross-origin iframe neither stores nor sends SameSite=Lax/Strict
# cookies, so a page that depends on one (Garmin's livetrack_csrf, needed for
# every /api/v2/sessions call) loads but stays empty inside our iframe.


def test_no_cookies_allows_embedding():
    assert evaluate_cookie_policy([]) is True


def test_samesite_none_cookie_allows_embedding():
    assert evaluate_cookie_policy(["a=1; Path=/; SameSite=None; Secure"]) is True


def test_samesite_lax_cookie_blocks_embedding():
    assert evaluate_cookie_policy(["a=1; Path=/; Secure; HttpOnly; SameSite=lax"]) is False


def test_samesite_strict_cookie_blocks_embedding():
    assert evaluate_cookie_policy(["a=1; SameSite=Strict"]) is False


def test_cookie_without_samesite_blocks_embedding():
    # Browsers default a missing SameSite attribute to Lax.
    assert evaluate_cookie_policy(["a=1; Path=/; Secure"]) is False


def test_samesite_attribute_is_case_insensitive():
    assert evaluate_cookie_policy(["a=1; samesite = NONE ; Secure"]) is True


def test_garmin_mixed_cookies_block_embedding():
    cookies = [
        "livetrack_csrf=Fe26.2*1*abc; Path=/; Secure; HttpOnly; SameSite=lax",
        "__cflb=02Di; HttpOnly; SameSite=None; Secure; Path=/; "
        "Expires=Mon, 21 Dec 2026 14:02:48 GMT",
    ]
    assert evaluate_cookie_policy(cookies) is False


def _fake_response(headers, set_cookies=()):
    response = MagicMock()
    response.headers = headers
    response.raw.headers.getlist.return_value = list(set_cookies)
    response.status_code = 200
    return response


def test_probe_returns_true_for_permissive_response():
    with patch("waypoint.link_probe.requests.get", return_value=_fake_response({})) as get:
        assert probe_iframe_embeddable("https://livetrack.garmin.com/session/a/token/1") is True
        get.assert_called_once()
        assert get.call_args.kwargs.get("stream") is True


def test_probe_returns_false_for_restrictive_response():
    response = _fake_response({"X-Frame-Options": "DENY"})
    with patch("waypoint.link_probe.requests.get", return_value=response):
        assert probe_iframe_embeddable("https://livetrack.garmin.com/session/a/token/1") is False


def test_probe_closes_response_without_downloading_body():
    response = _fake_response({})
    with patch("waypoint.link_probe.requests.get", return_value=response):
        probe_iframe_embeddable("https://livetrack.garmin.com/session/a/token/1")
    response.close.assert_called_once()


def test_probe_fails_safe_to_redirect_on_network_error():
    with patch("waypoint.link_probe.requests.get", side_effect=OSError("boom")):
        assert probe_iframe_embeddable("https://livetrack.garmin.com/session/a/token/1") is False


def test_probe_fails_safe_to_redirect_on_non_2xx_status():
    response = _fake_response({})
    response.status_code = 403
    with patch("waypoint.link_probe.requests.get", return_value=response):
        assert probe_iframe_embeddable("https://livetrack.garmin.com/session/a/token/1") is False


def test_probe_returns_false_when_response_sets_samesite_lax_cookie():
    response = _fake_response({}, ["livetrack_csrf=x; Path=/; SameSite=lax"])
    with patch("waypoint.link_probe.requests.get", return_value=response):
        assert probe_iframe_embeddable("https://livetrack.garmin.com/session/a/token/1") is False
    response.raw.headers.getlist.assert_called_with("Set-Cookie")


def test_probe_fails_safe_when_cookie_headers_unreadable():
    response = _fake_response({})
    response.raw.headers.getlist.side_effect = AttributeError("no raw headers")
    with patch("waypoint.link_probe.requests.get", return_value=response):
        assert probe_iframe_embeddable("https://livetrack.garmin.com/session/a/token/1") is False
