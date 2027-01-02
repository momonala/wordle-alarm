import json
import logging

import httpx
import pytest

from src import push


def test_push_goes_to_service_monitor():
    requests: list[httpx.Request] = []

    def service_monitor(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200)

    push.send_push("Wordle solved", "1/6", transport=httpx.MockTransport(service_monitor))

    [request] = requests
    assert str(request.url) == "http://localhost:5001/api/alert"
    assert json.loads(request.content) == {
        "message": "Wordle solved\n1/6",
        "app": "wordle",
        "expires_in": 3600,
    }


def _refuse(request: httpx.Request) -> httpx.Response:
    return httpx.Response(502)


def _drop(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("offline")


@pytest.mark.parametrize("service_monitor", [_refuse, _drop])
def test_push_problems_are_logged_not_raised(caplog, service_monitor):
    push.send_push("Wordle solved", transport=httpx.MockTransport(service_monitor))

    assert [r.levelno for r in caplog.records if r.name == "src.push"] == [logging.ERROR]
