var windows = new ActiveXObject("Shell.Application").Windows();
for (var index = 0; index < windows.Count; index++) {
    var explorer = windows.Item(index);
    if (/\\explorer\.exe$/i.test(explorer.FullName)) {
        var selection = explorer.Document.SelectedItems();
        for (var item = 0; item < selection.Count; item++) {
            WScript.Echo(selection.Item(item).Path);
        }
    }
}
