// LogCut Studio - 一键切换 Premiere Pro 全局代理开关提示 & 检查未挂代理素材
(function () {
    if (!app.project) {
        alert("请先打开 Premiere Pro 项目。");
        return;
    }
    var withProxy = 0;
    var withoutProxy = 0;
    function walk(bin) {
        for (var i = 0; i < bin.children.numItems; i++) {
            var it = bin.children[i];
            if (it.type === ProjectItemType.BIN) walk(it);
            else if (it.type === ProjectItemType.CLIP) {
                if (it.hasProxy && it.hasProxy()) withProxy++;
                else withoutProxy++;
            }
        }
    }
    walk(app.project.rootItem);
    alert("当前工程代理统计：\n已挂载代理: " + withProxy + " 条\n未挂载代理: " + withoutProxy + " 条\n\n提示：在 PR 节目监视器下方点击“切换代理”按钮即可在流畅代理与原片10-bit灰片之间瞬间切换。");
})();
