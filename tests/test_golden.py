import json
import os
import time
from urllib.parse import parse_qsl, urlencode

import pytest

from mrtallyman.db import (
    delete_team_user,
    get_team_config,
    get_team_user,
    reset_all_team_scores,
    reset_team_quotas,
    update_team_config,
    update_team_user,
)
from mrtallyman.slack import generate_signature


@pytest.fixture
def golden(app):
    original = get_team_config("TEAM")
    settings = dict(golden_threshold=3, golden_emoji="medal", reset_interval="monthly")
    update_team_config("TEAM", **settings)
    yield
    update_team_config("TEAM", **{key: original[key] for key in settings})


def test_conversion_and_reset(golden, create_team_user, requests_mock, monkeypatch):
    messages = requests_mock.post(
        "https://slack.com/api/chat.postMessage", json={"ok": True}
    )
    create_team_user(
        "TEAM", "USER", rewards_received=2, golden_received=1, rewards_given_today=1
    )
    user = update_team_user("TEAM", "USER", "rewards_received", 1, "GIVER")
    assert (user["rewards_received"], user["golden_received"]) == (0, 2)
    assert messages.call_count == 2
    assert dict(parse_qsl(messages.last_request.body)) == {
        "channel": "USER",
        "text": "You have earned 1 :medal:! Your :banana: have been reset to 0.",
    }
    for column in (
        "rewards_given",
        "trolls_received",
        "trolls_given",
        "bonuses_given",
        "bonuses_received",
    ):
        assert update_team_user("TEAM", "USER", column, 4)[column] == 4
    update_team_user("TEAM", "USER", "rewards_received", -1)
    assert messages.call_count == 2
    reset_team_quotas()
    user = get_team_user("TEAM", "USER")
    assert user["rewards_given_today"] == 0
    assert user["rewards_given"] == 4
    for approvals in ("", "OTHER:monthly TEAM:weekly"):
        monkeypatch.setenv("APPROVED_SCORE_RESETS", approvals)
        reset_all_team_scores("monthly")
        assert get_team_user("TEAM", "USER")["rewards_given"] == 4
    monkeypatch.setenv("APPROVED_SCORE_RESETS", "TEAM:monthly")
    reset_all_team_scores("monthly")
    user = get_team_user("TEAM", "USER")
    assert user["rewards_given"] == 0
    assert user["bonuses_received"] == user["bonuses_given"] == 0
    assert user["golden_received"] == 2


def test_first_reward_can_earn_multiple_golds(golden, requests_mock):
    messages = requests_mock.post(
        "https://slack.com/api/chat.postMessage", json={"ok": True}
    )
    try:
        update_team_user("TEAM", "NEW", "rewards_received", 7)
        user = get_team_user("TEAM", "NEW")
        assert (user["rewards_received"], user["golden_received"]) == (1, 2)
        assert "earned 2 :medal:" in dict(parse_qsl(messages.last_request.body))["text"]
    finally:
        delete_team_user("TEAM", "NEW")


def test_threshold_submission(golden, client):
    for value in ("0", "-1", "abc", "2147483648", "5", ""):
        payload = dict(
            type="dialog_submission",
            callback_id="config",
            team={"id": "TEAM"},
            submission={"golden_threshold": value},
        )
        body = urlencode({"payload": json.dumps(payload)})
        timestamp = str(time.time())
        signature = generate_signature(
            timestamp, os.environ["SLACK_SIGNING_SECRET"], body
        )
        response = client.post(
            "/slack/action",
            data=body,
            content_type="application/x-www-form-urlencoded",
            headers={
                "X-Slack-Request-Timestamp": timestamp,
                "X-Slack-Signature": signature,
            },
        )
        assert response.status_code == 200
        if value not in ("5", ""):
            assert response.json["errors"][0]["name"] == "golden_threshold"
            assert get_team_config("TEAM")["golden_threshold"] == 3
        else:
            assert get_team_config("TEAM")["golden_threshold"] == (5 if value else None)


def test_menu(client):
    assert b"How It Works" in client.get("/").data
