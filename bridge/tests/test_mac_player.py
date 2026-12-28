import subprocess
from unittest.mock import Mock, call

import pytest

from openskydive_bridge import mac_automation as mac, mac_player
from openskydive_bridge.protocol import Command
from tests.test_local_answers import Told, _wait_for
from tests.test_show_app import LISTING


def listing(name: str) -> str:
    bundle = "com.apple.Music" if name == "Music" else "com.spotify.client"
    return LISTING.replace("com.apple.Notes", bundle).replace("Notes", name)


@pytest.mark.parametrize("names", [[], ["Music", "Spotify"], ["Music", "Music"], ["Spotify", "Spotify"]])
def test_needs_one_running_music_app(names: list[str]) -> None:
    assert mac_player.player_in("".join(map(listing, names))) is None


@pytest.mark.parametrize("name,bundle", [("Music", "com.apple.Music"), ("Spotify", "com.spotify.client")])
def test_identify_the_player_by_bundle(name: str, bundle: str) -> None:
    assert mac_player.player_in(listing(name)) == mac_player.Player(name, bundle, 4242)
    assert mac_player.player_in(listing(name).replace(bundle, "other")) is None
    assert mac_player.player_in(listing(name).replace("4242", "0")) is None


@pytest.fixture
def player(monkeypatch: pytest.MonkeyPatch) -> mac_player.Player:
    item = mac_player.Player("Music", "com.apple.Music", 4242)
    monkeypatch.setattr(mac_player, "running", lambda: item)
    return item


@pytest.fixture
def consent(monkeypatch: pytest.MonkeyPatch) -> Mock:
    probe = Mock(return_value=mac.Consent.GRANTED)
    monkeypatch.setattr(mac, "permission", probe)
    return probe


@pytest.fixture
def send(monkeypatch: pytest.MonkeyPatch) -> Mock:
    script = Mock(return_value=subprocess.CompletedProcess([], 0, stdout="yes\n"))
    monkeypatch.setattr(mac_player, "send", script)
    return script


def trial(mode: str) -> Told:
    app = Told(mode=mode)
    app.session.use_mac_music("darwin")
    return app


@pytest.mark.asyncio
@pytest.mark.parametrize("words,wish", [("play music", "play"), ("暂停音乐", "pause"), ("next song", "next"), ("上一首", "previous")])
async def test_single_player_without_a_model(player: mac_player.Player, words: str, wish: str, consent: Mock, send: Mock) -> None:
    app = await trial("act").says(words)
    assert app.kinds[-1] == "done" and not app.planner.queries
    assert consent.call_args_list == [call(player.bundle, False), call(player.bundle, False)]
    send.assert_called_once_with(player, wish)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_preview_requires_no_player_information(mode: str, monkeypatch: pytest.MonkeyPatch, consent: Mock, send: Mock) -> None:
    monkeypatch.setattr(mac_player, "running", Mock(side_effect=AssertionError("listed apps")))
    app = await trial(mode).says("pause the music")
    assert app.kinds[-1] == "done" and not app.planner.queries
    assert not consent.called and not send.called


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["play the podcast一下", "pause the ｖｉｄｅｏ", "ｐｌａｙ ｔｈｅ ｐｏｄｃａｓｔ", "pause the video", "play the podcast", "play music and next song", "pause the audio"])
async def test_other_media_never_address_the_music_player(player: mac_player.Player, words: str, consent: Mock, send: Mock) -> None:
    app = await trial("act").says(words)
    assert len(app.planner.queries) == 1 and not consent.called and not send.called


@pytest.mark.asyncio
@pytest.mark.parametrize("allow", [True, False])
async def test_question_names_the_app_and_requires_an_answer(player: mac_player.Player, consent: Mock, send: Mock, allow: bool) -> None:
    consent.side_effect = [mac.Consent.PROMPT, mac.Consent.GRANTED, mac.Consent.GRANTED]
    app = trial("act")
    try:
        await app.session.handle(Command("start", {"task": "t", "text": "暂停音乐", "mode": "act"}))
        question = await _wait_for(app._events, "confirm", "done", "failed")
        assert question.type == "confirm" and "Music" in str(question.fields["question"])
        assert consent.call_args_list == [call(player.bundle, False)]
        await app.session.handle(Command("answer", {"id": question.fields["id"], "allow": allow}))
        await _wait_for(app._events, "done")
        assert not app.planner.queries and send.call_count == int(allow)
        assert consent.call_args_list.count(call(player.bundle, True)) == int(allow)
    finally:
        await app.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("when", ["before", "after", "no player"])
async def test_no_access_hands_off_once(player: mac_player.Player, when: str, consent: Mock, send: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    if when == "before":
        consent.return_value = mac.Consent.DENIED
    elif when == "after":
        consent.side_effect = [mac.Consent.GRANTED, mac.Consent.DENIED]
    else:
        monkeypatch.setattr(mac_player, "running", lambda: None)
    app = await trial("act").says("pause the music")
    assert len(app.planner.queries) == 1 and not send.called


@pytest.mark.asyncio
async def test_uncertain_result_never_replays(player: mac_player.Player, consent: Mock, send: Mock) -> None:
    send.side_effect = subprocess.TimeoutExpired("osascript", 2)
    app = await trial("act").says("next song")
    assert app.kinds[-1] == "failed" and send.call_count == 1 and not app.planner.queries


@pytest.mark.parametrize("wish,verb,state", [
    ("pause", "pause", "paused"), ("play", "play", "playing"),
    ("next", "next track", ""), ("previous", "previous track", ""),
])
def test_spotify_receives_one_command(monkeypatch: pytest.MonkeyPatch, wish: str, verb: str, state: str) -> None:
    spotify = mac_player.Player("Spotify", "com.spotify.client", 4242)
    run = Mock(return_value=subprocess.CompletedProcess([], 0, stdout="yes\n"))
    monkeypatch.setattr(subprocess, "run", run)
    mac_player.send(spotify, wish)
    args = run.call_args.args[0]
    run.assert_called_once_with(args, check=True, capture_output=True, text=True, timeout=2)
    assert args[:2] == ["/usr/bin/osascript", "-e"]
    assert args[2].splitlines()[:3] == [
        'if application id "com.spotify.client" is not running then return "absent"',
        'tell application id "com.spotify.client"', "    " + verb,
    ]
    if state:
        assert f'if player state is {state} then return "yes"' in args[2]
    else:
        assert args[2].endswith('end tell\nreturn "yes"')


def test_discovery_does_not_open_a_player(monkeypatch: pytest.MonkeyPatch) -> None:
    run = Mock(return_value=subprocess.CompletedProcess([], 0, stdout=listing("Music")))
    monkeypatch.setattr(subprocess, "run", run)
    assert mac_player.running() == mac_player.Player("Music", "com.apple.Music", 4242)
    run.assert_called_once_with(["/usr/bin/lsappinfo", "list"], check=True, capture_output=True, text=True, timeout=1)


@pytest.mark.parametrize("cut", ["before", "after", "restarted", "gone", "uncertain"])
def test_cutoff_before_dispatch_or_failed_verification(monkeypatch: pytest.MonkeyPatch, player: mac_player.Player,
                                                      consent: Mock, send: Mock, cut: str) -> None:
    calls = Mock(return_value=player)
    allowed = Mock(return_value=True)
    monkeypatch.setattr(mac_player, "running", calls)
    match cut:
        case "before":
            allowed.return_value = False
        case "after":
            allowed.side_effect = [True, False]
        case "restarted":
            calls.return_value = mac_player.Player(player.name, player.bundle, 4243)
        case "gone":
            calls.return_value = None
        case "uncertain":
            send.return_value.stdout = "unconfirmed"
    assert not mac_player.apply(player, "play", allowed)
    assert calls.call_count == int(cut != "before")
    assert send.call_count == int(cut == "uncertain")


@pytest.mark.asyncio
@pytest.mark.parametrize("cause", ["private", "changed", "denied"])
async def test_cutoff_during_consent(monkeypatch: pytest.MonkeyPatch, player: mac_player.Player, consent: Mock, send: Mock, cause: str) -> None:
    consent.side_effect = [mac.Consent.PROMPT, mac.Consent.DENIED]
    app = trial("act")
    try:
        await app.session.handle(Command("start", {"task": "t", "text": "pause music", "mode": "act"}))
        question = await _wait_for(app._events, "confirm", "done", "failed")
        assert question.type == "confirm"
        if cause == "changed":
            monkeypatch.setattr(mac_player, "running", lambda: None)
        elif cause == "private":
            for value in (True, False):
                await app.session.handle(Command("private_mode", {"on": value}))
        await app.session.handle(Command("answer", {"id": question.fields["id"], "allow": True}))
        await _wait_for(app._events, "done")
        assert not send.called
        assert consent.call_count == 1 + int(cause == "denied")
        assert len(app.planner.queries) == int(cause == "denied")
    finally:
        await app.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["disabled", "private", "model", "win32", "linux", "unregistered"])
async def test_only_local_mac_requests_reach_the_player(reason: str, player: mac_player.Player, consent: Mock, send: Mock) -> None:
    app = Told(instant=reason != "disabled")
    if reason != "unregistered":
        app.session.use_mac_music(reason if reason in {"win32", "linux"} else "darwin")
    if reason == "private":
        await app.session.handle(Command("private_mode", {"on": True}))
    if reason == "model":
        await app.says("what is on screen?", "pause the music")
    else:
        await app.says("pause the music")
    assert not consent.called and not send.called


@pytest.mark.asyncio
async def test_stop_before_start_neither_reads_apps_nor_hands_off(monkeypatch: pytest.MonkeyPatch, consent: Mock, send: Mock) -> None:
    find = Mock(return_value=None)
    monkeypatch.setattr(mac_player, "running", find)
    app = trial("act")
    try:
        await app.session.handle(Command("start", {"task": "t", "text": "pause music", "mode": "act"}))
        for value in (True, False):
            change = Command("private_mode", {"on": value})
            app.session.arrived(change)
            await app.session.handle(change)
        await _wait_for(app._events, "done", "failed")
        assert not find.called and not app.planner.queries and not send.called
    finally:
        await app.session.close()


@pytest.mark.asyncio
async def test_pending_player_request_checks_privacy_after_approval(monkeypatch: pytest.MonkeyPatch, player: mac_player.Player,
                                                                    consent: Mock, send: Mock) -> None:
    app = trial("act")

    def permission(bundle: str, ask: bool) -> mac.Consent:
        if consent.called:
            for value in (True, False):
                app.session.arrived(Command("private_mode", {"on": value}))
        return consent(bundle, ask)

    monkeypatch.setattr(mac, "permission", permission)
    await app.says("pause the music")
    assert consent.call_count == 2 and not send.called and not app.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [FileNotFoundError(), subprocess.TimeoutExpired("lsappinfo", 1)])
@pytest.mark.parametrize("stage", ["lookup", "permission", "final_lookup", "final_permission"])
async def test_failure_before_playback_goes_to_the_planner_once(monkeypatch: pytest.MonkeyPatch, player: mac_player.Player,
                                                                consent: Mock, send: Mock, error: Exception, stage: str) -> None:
    if stage == "lookup":
        monkeypatch.setattr(mac_player, "running", Mock(side_effect=error))
    elif stage == "final_lookup":
        monkeypatch.setattr(mac_player, "running", Mock(side_effect=[player, error]))
    elif stage == "final_permission":
        consent.side_effect = [mac.Consent.GRANTED, error]
    else:
        consent.side_effect = error
    app = await trial("act").says("pause the music")
    assert len(app.planner.queries) == 1 and not send.called
