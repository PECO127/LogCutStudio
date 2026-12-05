// LogCut Studio - Premiere Pro 批量一键挂载代理脚本
// 使用方法：在 Premiere Pro 中通过扩展脚本运行，或拖入 ExtendScript 工具执行。
// 选择 LogCut Studio 生成代理的根目录，脚本将自动递归匹配项目里所有 <文件名>_Proxy.mp4/.mov 并挂载！
(function () {
    if (!app.project) {
        alert("请先在 Premiere Pro 中打开一个项目。");
        return;
    }
    var proxyRoot = Folder.selectDialog("选择 LogCut Studio 生成的代理文件夹 (proxies)");
    if (!proxyRoot) return;

    var proxyMap = {};
    function indexFolder(folder) {
        var files = folder.getFiles();
        for (var i = 0; i < files.length; i++) {
            var f = files[i];
            if (f instanceof Folder) {
                indexFolder(f);
            } else if (f instanceof File) {
                var n = decodeURI(f.name);
                var m = n.match(/^(.*)_Proxy\.(mp4|mov)$/i);
                if (m) {
                    proxyMap[m[1].toLowerCase()] = f.fsName;
                }
            }
        }
    }
    indexFolder(proxyRoot);

    var attached = 0;
    var skipped = 0;
    function walkBin(binItem) {
        for (var i = 0; i < binItem.children.numItems; i++) {
            var item = binItem.children[i];
            if (item.type === ProjectItemType.BIN) {
                walkBin(item);
            } else if (item.type === ProjectItemType.CLIP) {
                if (item.hasProxy && item.hasProxy()) {
                    skipped++;
                    continue;
                }
                var stem = item.name.replace(/\.[^\.]+$/, "").toLowerCase();
                if (proxyMap[stem] && item.canProxy && item.canProxy()) {
                    if (item.attachProxy(proxyMap[stem], 0)) {
                        attached++;
                    }
                }
            }
        }
    }
    walkBin(app.project.rootItem);
    alert("LogCut Studio 代理挂载完成！\n成功挂载: " + attached + " 条\n已有代理跳过: " + skipped + " 条");
})();
