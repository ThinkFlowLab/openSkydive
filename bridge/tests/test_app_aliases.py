"""The apps listed at a task's start name each app's other names (restart.py): the element-number ledger takes any
of them as the same app (``IdLedger.know_apps``)."""

from openskydive_bridge.id_ledger import IdLedger

READ = 'app = computer.app("计算器")\napp.read(view="tree", full=True)'
TREE = 'Window 0, App: "计算器"\nTree: full\n10 button 7'


def test_an_app_read_by_one_of_its_names_may_be_clicked_by_another_the_listing_gives():
    """Mac 12-22: the model read 计算器 and clicked through "Calculator" (both names of one app in the opening
    listing); the ledger took them for two apps and refused the click as stale."""
    click = 'app = computer.app("Calculator")\napp.element(10).click()'
    ledger = IdLedger()
    ledger.given(READ, TREE)
    ledger.plan()
    assert ledger.stale(click)  # nothing says they are one app
    ledger.know_apps([("计算器", 1, ("Calculator",)), ("备忘录", 1, ("Notes",))])
    assert not ledger.stale(click)
    assert ledger.stale('app = computer.app("Notes")\napp.element(10).click()')  # another app's numbers are not these
    ledger.renew()
    ledger.plan()
    assert ledger.stale(click)  # a new driver session still renumbers


def test_a_name_two_apps_share_joins_neither():
    ledger = IdLedger()
    ledger.know_apps([("Chrome", 1, ("Helper",)), ("Code", 1, ("Helper",))])
    ledger.given('app = computer.app("Chrome")\napp.read(view="tree", full=True)', 'Window 0, App: "Chrome"\nTree: full\n1 x')
    ledger.plan()
    assert ledger.stale('app = computer.app("Helper")\napp.element(1).click()')
