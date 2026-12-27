param([int]$BrowserPid, [ValidateSet('History','Downloads')][string]$Panel)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$root = [System.Windows.Automation.AutomationElement]::RootElement
$process = [System.Windows.Automation.PropertyCondition]::new(
    [System.Windows.Automation.AutomationElement]::ProcessIdProperty, $BrowserPid)
$label = if ($Panel -eq 'History') { 'Search history' } else { 'When you download files with the web,' }
$all = [System.Windows.Automation.Condition]::TrueCondition
foreach ($window in $root.FindAll([System.Windows.Automation.TreeScope]::Children, $process)) {
    foreach ($control in $window.FindAll([System.Windows.Automation.TreeScope]::Descendants, $all)) {
        $info = $control.Current
        if (!$info.IsOffscreen -and $info.Name.StartsWith($label)) {
            Write-Output 'visible'
            exit 0
        }
    }
}
