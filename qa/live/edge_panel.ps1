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
$label = if ($Panel -eq 'History') { 'Search history' } else { 'When you download files' }
$all = [System.Windows.Automation.Condition]::TrueCondition
foreach ($window in $root.FindAll([System.Windows.Automation.TreeScope]::Children, $process)) {
    [Console]::Error.WriteLine("top $($window.Current.Name) hwnd $($window.Current.NativeWindowHandle)")
    foreach ($control in $window.FindAll([System.Windows.Automation.TreeScope]::Descendants, $all)) {
        $info = $control.Current
        if ($info.Name -match 'download|history|when you|recent') {
            [Console]::Error.WriteLine("label $($info.Name) $($info.ControlType.ProgrammaticName) offscreen $($info.IsOffscreen)")
        }
        if (!$info.IsOffscreen -and $info.Name.StartsWith($label)) {
            $owner = [EdgeWindow]::GetAncestor([IntPtr]$window.Current.NativeWindowHandle, 3)
            if ($owner -ne [IntPtr]::Zero) {
                $parent = [System.Windows.Automation.AutomationElement]::FromHandle($owner)
                [Console]::Error.WriteLine("root $($parent.Current.Name) hwnd $owner PID matches $($parent.Current.ProcessId -eq $BrowserPid)")
                if ($parent.Current.ProcessId -eq $BrowserPid) { Write-Output $parent.Current.Name }
            }
            break
        }
    }
}
