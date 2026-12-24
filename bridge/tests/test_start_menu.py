"""The installed apps' names on Windows, read from the Start menu's folder of apps."""

import sys
import threading
import time

import pytest

from openskydive_bridge import start_menu


def test_only_names_are_given_each_once(monkeypatch):
    monkeypatch.setattr(start_menu, "_read", lambda stop: iter(["Microsoft Edge", " 计算器 ", "", None, "Microsoft Edge"]))
    assert start_menu.names(1.0) == ["Microsoft Edge", "计算器"]


def test_a_slow_read_is_given_up_and_told_to_stop(monkeypatch):
    ended = threading.Event()

    def slow(stop):
        yield "Microsoft Edge"
        stop.wait(10)
        ended.set()

    monkeypatch.setattr(start_menu, "_read", slow)
    began = time.monotonic()
    assert start_menu.names(0.05) is None  # part of a list is not given as the list
    assert time.monotonic() - began < 2 and ended.wait(2)


def test_a_read_that_never_answers_is_not_started_again(monkeypatch):
    """A shell extension that hangs would else leave one more thread behind at each name not found."""
    release, started = threading.Event(), []

    def hung(stop):
        started.append(1)
        release.wait(10)
        yield "x"

    monkeypatch.setattr(start_menu, "_read", hung)
    try:
        assert start_menu.names(0.05) is None and start_menu.names(0.05) is None
        assert started == [1]
    finally:
        release.set()


def test_a_read_that_fails_gives_nothing_and_logs_no_name(monkeypatch, caplog):
    def broken(stop):
        yield "Secret App"
        raise OSError("Secret App")

    monkeypatch.setattr(start_menu, "_read", broken)
    caplog.set_level("DEBUG")
    assert start_menu.names(1.0) is None and "Secret" not in caplog.text


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has a Start menu")
def test_there_is_no_start_menu_to_read_elsewhere():
    assert start_menu.names(1.0) is None


@pytest.mark.skipif(sys.platform != "win32", reason="reads the Start menu of Windows")
def test_windows_lists_its_apps():
    found = start_menu.names(10.0)
    assert found and len(found) == len(set(found)) and all(name.strip() == name for name in found)
