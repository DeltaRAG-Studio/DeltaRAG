# Exp 10B 独立 AI 试标手册 v2

只使用本目录，独立读取 sources.json 的 path 对应 versions 数组，按 blob 加 .md 打开原件。复制 questions.json 的题干，输出单个 submission.json 数组。每题追加下列字段。

- change_type 为 added（原来无此周期）、modified（同周期 eol 改变）、removed（删除）或 unchanged。只比较 releases 内 releaseCycle 对应的 releaseDate 和 eol，不使用其他支持字段。
- before 和 after 分别填该周期在旧、新原件中的证据。没有此周期的一侧必须为 null。存在则填对象，键恰为 ref、section、lines、valid_from、valid_to、known_from、known_to。ref 用完整提交号。section 严格为 releases[releaseCycle="1.40"].eol 这种格式，等号后对实际周期字符串按 JSON 加双引号，保留尾零。lines 为 releaseCycle、releaseDate、eol 三行的行号数组，按上述顺序，原文件第一行是 1。
- 业务区间从 releaseDate 到 eol，按日左闭右开，日期为 YYYY-MM-DD。记录区间用 recorded 原字符串，旧版从旧快照到新快照左闭右开，新版从新快照开始，known_to 为 null。此时钟仅代表选定仓库记录。
- visible 为布尔值，表示 known_at 时可知的快照内，该周期在 valid_at 是否处于支持期。该周期当时缺失则填 null，不能推断为不支持。version 填当时快照完整 ref，即使缺失也填。
- reason 用简短文字说明具体证据、两侧差异及该时点判断。不讨论或读取其他目录。
