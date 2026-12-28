param([int]$BrowserPid, [ValidateSet('History','Downloads')][string]$Panel)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class EdgeWindow {
    [DllImport("user32.dll")]
    public static extern IntPtr GetAncestor(IntPtr hwnd, uint flag);
}
'@
$root = [System.Windows.Automation.AutomationElement]::RootElement
$process = [System.Windows.Automation.PropertyCondition]::new(
    [System.Windows.Automation.AutomationElement]::ProcessIdProperty, $BrowserPid)
$label = if ($Panel -eq 'History') { 'Search history' } else { "When you download files from the web, they'll show up here." }
$name = [System.Windows.Automation.PropertyCondition]::new(
    [System.Windows.Automation.AutomationElement]::NameProperty, $label)
$visible = [System.Windows.Automation.PropertyCondition]::new(
    [System.Windows.Automation.AutomationElement]::IsOffscreenProperty, $false)
$match = [System.Windows.Automation.AndCondition]::new($name, $visible)
foreach ($window in $root.FindAll([System.Windows.Automation.TreeScope]::Children, $process)) {
    if (!$window.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $match)) { continue }
    $owner = [EdgeWindow]::GetAncestor([IntPtr]$window.Current.NativeWindowHandle, 3)
    if ($owner -ne [IntPtr]::Zero) {
        $parent = [System.Windows.Automation.AutomationElement]::FromHandle($owner)
        if ($parent.Current.ProcessId -eq $BrowserPid) { Write-Output $parent.Current.Name }
    }
}
