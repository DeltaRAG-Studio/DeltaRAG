# Exp 10 软件与设备支持周期独立标注

仅使用本包。复制 blank.jsonl 为 submission.jsonl，保留题号和题干，独立完成，提交前不讨论。每题回答「按 known_at 当时的记录，指定产品周期在 valid_at 当天是否仍处于文档 eol 所界定的支持期？依据哪版哪行？」

sources.json 按 path 列出两个快照，原件为 blob 值加 .md。ref 为版本号。recorded 是 GitHub 返回的提交记录时间，按 UTC 秒比较，仅作本次双快照的记录时钟。第一版从选取的快照开始，到第二版记录时刻之前，第二版从该时刻起至观察结束。不要推断厂商公告时间。业务日期按日历日，实验约定 releaseDate 当日计入，eol 当日不计入，不推断实际服务停止时分。只看指定周期的 eol，不用 eoas、扩展支持或当前网站替换。

- visible 填布尔值，表示该日是否在支持区间内。version 填当时可知的 ref，即使已过期也要引用。
- before 和 after 各填对象，含 ref、valid_from、valid_to、known_from、known_to（末版开放端用 null）、section（字段路径）、lines（周期、发布日期、结束日期的原始行号数组，从 1 开始）、value（结束日期原文）。日期写 YYYY-MM-DD，记录时刻沿用来源格式。原件无物理页。
- change_type 选 added、removed、modified、moved、renamed 或 unclear。forbidden 填当时不可引用的版本及其结束日期组成的对象，键为 ref 和 value。reason 写明证据和判断理由。遇到歧义记录在 reason，相关字段留空并提请复核，不猜测。
- 单独交回 submission.jsonl 和标注员代号。不得改写原件和空表。
