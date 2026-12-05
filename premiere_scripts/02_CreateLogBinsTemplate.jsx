// LogCut Studio - Premiere Pro 灰片剪辑标准分箱一键创建
(function () {
    if (!app.project) {
        alert("请先打开 Premiere Pro 项目。");
        return;
    }
    var root = app.project.rootItem;
    var bins = [
        "00_时间线_Sequences",
        "01_A级精选_Selects",
        "02_B级可用_Usable",
        "03_空镜_BRoll",
        "04_音频_音乐音效",
        "05_字幕与包装",
        "99_废片_Rejects"
    ];
    var created = 0;
    for (var i = 0; i < bins.length; i++) {
        var exists = false;
        for (var j = 0; j < root.children.numItems; j++) {
            if (root.children[j].name === bins[i]) { exists = true; break; }
        }
        if (!exists) {
            root.createBin(bins[i]);
            created++;
        }
    }
    alert("标准剪辑分箱创建完成，新建 " + created + " 个分箱。");
})();
