var windows = new ActiveXObject("Shell.Application").Windows();
WScript.Echo("Windows: " + windows.Count);
for (var index = 0; index < windows.Count; index++) {
    var explorer = windows.Item(index);
    WScript.Echo("Explorer: " + (/\\explorer\.exe$/i.test(explorer.FullName)));
    if (/\\explorer\.exe$/i.test(explorer.FullName)) {
        var selection = explorer.Document.SelectedItems();
        WScript.Echo("Selected: " + selection.Count);
        for (var item = 0; item < selection.Count; item++) {
            WScript.Echo(selection.Item(item).Path);
        }
    }
}
