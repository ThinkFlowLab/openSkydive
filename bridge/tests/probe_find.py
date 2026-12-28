import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "qa" / "live"))
from instant_live import Clock
from instant_pages import Browser
from openskydive_bridge.foreground import WindowsFront
from tests.live_desktop import hosted


SCRIPT = """
$ErrorActionPreference='Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$window = [Windows.Automation.AutomationElement]::FromHandle([IntPtr]HANDLE)
$condition = New-Object Windows.Automation.PropertyCondition([Windows.Automation.AutomationElement]::ControlTypeProperty, [Windows.Automation.ControlType]::Document)
$clock = [Diagnostics.Stopwatch]::StartNew()
$focus = [Windows.Automation.AutomationElement]::FocusedElement
Write-Output "Focus type $($focus.Current.ControlType.ProgrammaticName)"
do {
    $docs = $window.FindAll([Windows.Automation.TreeScope]::Descendants, $condition)
    if ($docs.Count -gt 0) { break }
    Write-Output "Provider $($window.Current.ClassName) descendants $($window.FindAll([Windows.Automation.TreeScope]::Descendants, [Windows.Automation.Condition]::TrueCondition).Count)"
} while ($clock.ElapsedMilliseconds -lt 1500)
Write-Output "Elapsed $($clock.ElapsedMilliseconds)"
Write-Output "Documents $($docs.Count)"
foreach ($doc in $docs) {
    $pattern = $null
    if (!$doc.TryGetCurrentPattern([Windows.Automation.TextPattern]::Pattern, [ref]$pattern)) { Write-Output 'No pattern'; continue }
    $range = $pattern.DocumentRange
    $first = $range.FindText('OSDtextMarker', $false, $true)
    $last = $range.FindText('OSDtextMarker', $true, $true)
    if ($null -eq $first) { Write-Output 'Missing'; continue }
    Write-Output "Same $($first.Compare($last)) bounds $($first.GetBoundingRectangles().Count)"
    $first.ScrollIntoView($true)
    Write-Output "Visible $($first.GetBoundingRectangles().Count)"
}
"""


def run() -> None:
    if not hosted(os.environ) or sys.platform != "win32":
        raise RuntimeError("requires a manual hosted login")
    browser = Browser((), Clock(time.monotonic, time.sleep))
    try:
        assert browser.media_probe("""(() => {document.body.innerHTML='<p style="position:absolute;top:3200px">OSDtextMarker</p>';document.body.style.height='6000px';scrollTo(0,0);return document.hasFocus()})()""")
        pid, handle = WindowsFront().identity()
        assert pid == browser._process.pid
        ps = SCRIPT.replace("HANDLE", str(handle))
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps], check=True, timeout=20)
        print("Offset", browser.media_probe("scrollY"))
        assert browser.media_probe("document.querySelector('p').getBoundingClientRect().top < innerHeight && scrollY > 0")
    finally:
        browser.close()


if __name__ == "__main__":
    run()
