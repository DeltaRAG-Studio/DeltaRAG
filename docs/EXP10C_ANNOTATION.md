# Exp 10C 独立 AI 试标

只读本目录。按 questions.json 的旧版行号定位目标字段或章节，对比 sources.json 中对应 path 的两个版本。原件文件名为 blob 加 .raw。按原文件从 1 编号。写 submission.json 数组，保留题干，每题追加以下键。

- kind 仅选 withdrawn（提案状态转为 Withdrawn）、renamed（标题改名）、removed（该处章节删除）、moved（标题保留而层级或相对次序改变）、unchanged。只判断指定位置，注意同名章节。删除局部内容不代表撤回提案。
- before、after 为对象，键恰为 ref（完整提交号）、line（整数）、text（原始该行去首尾空白，标题或状态含字段名）。删除时 after 为 null。版本时间取 recorded 原字符串，分别填入 known_from、known_change。仅表示仓库快照。
- resolution 为撤回后 Resolution 字段明确标注的日历日，effective 仅在正文明确写明撤回自某日生效时填写。两者均用 YYYY-MM-DD，无证据或非撤回题填 null。resolution_line 和 effective_line 对应新版行号，缺失为 null。禁止将链接日期、提交日期当成生效日。
- reason 写明每题具体证据，迁移须指出相对次序或上级变化，删除须区分同名项。不读取其他目录。
