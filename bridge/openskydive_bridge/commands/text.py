"""What is selected or typed in the page, or in the app in front."""

from .shortcut import Shortcut, by_system, ctrl_or_cmd, everywhere, sentence

COMMANDS = (
    Shortcut(
        "copy",
        sentence(r"copy(?: (?:this|that|it|the selection|the selected text))?", r"复制(?:这个|选中的?(?:内容|文字)?)?"),
        ctrl_or_cmd("c"),
        step="copy", step_zh="复制所选内容", done="copy", done_zh="已复制所选内容。",
        may_mean_the_answer=True, place="anywhere", needs="selection",
    ),
    Shortcut(
        "cut",
        sentence(r"cut(?: (?:this|that|it|the selection|the selected text))", r"剪切(?:这个|选中的?(?:内容|文字)?)?"),
        ctrl_or_cmd("x"),
        step="cut", step_zh="剪切所选内容", done="cut", done_zh="已剪切所选内容。",
        may_mean_the_answer=True, place="anywhere",
    ),
    Shortcut(
        "paste",
        sentence(r"paste(?: (?:it|that|here|it here|that here))?", r"粘贴(?:到?这里|到此处)?"),
        ctrl_or_cmd("v"),
        step="paste", step_zh="粘贴", done="paste", done_zh="已粘贴。",
        may_mean_the_answer=True, place="anywhere",
    ),
    Shortcut(
        "select_all",
        sentence(r"select (?:all|everything)(?: of it)?", r"全选|全部选中|选中全部"),
        ctrl_or_cmd("a"),
        step="selectAll", step_zh="全选", done="selectAll", done_zh="已全选。",
        place="anywhere", needs="text",
    ),
    Shortcut(
        "undo",
        sentence(r"undo(?: (?:that|it|this|the last change))?", r"撤销(?:上一步|刚才的)?"),
        ctrl_or_cmd("z"),
        step="undo", step_zh="撤销", done="undo", done_zh="已撤销。",
        may_mean_the_answer=True, place="anywhere",
    ),
    Shortcut(
        "redo",
        sentence(r"redo(?: (?:that|it|this|the last change))?", r"重做(?:上一步)?"),
        by_system("cmd+shift+z", "ctrl+y") | {"linux": "ctrl+shift+z"},
        step="redo", step_zh="重做", done="redo", done_zh="已重做。",
        may_mean_the_answer=True, place="anywhere",
    ),
    Shortcut(
        "save",
        sentence(r"save(?: (?:it|this|that|(?:the|this|my) (?:file|document|changes|work)))?", r"保存(?:(?:这个|当前)?(?:文件|文档)|更改|修改)?"),
        ctrl_or_cmd("s"),
        step="save", step_zh="保存此文件", done="save", done_zh="已保存此文件。",
        may_mean_the_answer=True, place="apps", asks=True,
    ),
    Shortcut(
        "new_line",
        sentence(r"(?:(?:start|begin|insert|add) )?(?:a )?new line|line break", r"换行|[另新]起一行"),
        everywhere("Return"),
        step="newLine", step_zh="换行", done="newLine", done_zh="已换行。",
        place="apps", begins_lines=True,
    ),
)
