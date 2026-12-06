import { ArrowUpRight, BarChart3 } from "lucide-react";
import { useState } from "react";
import {
  Badge,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

const REPORT_URL =
  "https://github.com/DeltaRAG-Studio/DeltaRAG/blob/main/benchmarks/BENCHMARK_REPORT.md";

const BENCHMARKS = [
  {
    id: "scifact",
    label: "BEIR SciFact",
    value: "78.41%",
    metric: "nDCG@10",
    corpus: "5,183",
    queries: "300",
    pages: false,
    typeZh: "科学事实核查 · 全量文本检索",
    typeEn: "Scientific claim verification · Full text retrieval",
    descZh:
      "在 BEIR SciFact 全量 5,183 篇科学论文摘要与 300 条声明查询上，使用 DeltaRAG 混合检索（Dense + BM25）、PoTAS 分数校准与跨编码器精排测得。",
    descEn:
      "Evaluated on the full BEIR SciFact corpus (5,183 abstracts, 300 claim queries) using DeltaRAG hybrid retrieval (Dense + BM25), PoTAS score calibration, and cross-encoder reranking.",
  },
  {
    id: "nfcorpus",
    label: "BEIR NFCorpus",
    value: "39.94%",
    metric: "nDCG@10",
    corpus: "3,633",
    queries: "323",
    pages: false,
    typeZh: "生物医学营养学 · 专业长尾检索",
    typeEn: "Biomedical & nutrition · Domain-specific retrieval",
    descZh:
      "在 BEIR NFCorpus 全量 3,633 篇生物医学文献与 323 条专业查询上评测，覆盖大量非专业口语查询与专业医学术语之间的语义鸿沟。",
    descEn:
      "Evaluated on the full BEIR NFCorpus medical retrieval set (3,633 documents, 323 queries), testing semantic bridging between lay queries and specialized biomedical terminology.",
  },
  {
    id: "tatdqa",
    label: "ViDoRe TAT-DQA",
    value: "72.55%",
    metric: "nDCG@5",
    corpus: "277",
    queries: "1,663",
    pages: true,
    typeZh: "零 OCR 多模态 · 财报图表视觉检索",
    typeEn: "Zero-OCR multimodal · Visual financial document retrieval",
    descZh:
      "在 ViDoRe TAT-DQA 全量 277 页真实财报页面与 1,663 条表格/图表问答查询上，无需 OCR 直接通过多模态视觉嵌入与视觉精排测得。",
    descEn:
      "Evaluated on the full ViDoRe TAT-DQA visual benchmark (277 financial report pages, 1,663 table & chart queries) with direct zero-OCR multimodal embeddings and visual reranking.",
  },
] as const;

type BenchmarkId = (typeof BENCHMARKS)[number]["id"];

export function LandingBenchmarkStats() {
  const { t, locale } = useI18n();
  const zh = locale === "zh";
  const [selectedId, setSelectedId] = useState<BenchmarkId | null>(null);

  const selected = BENCHMARKS.find((item) => item.id === selectedId) ?? null;

  return (
    <>
      <div className="mx-auto grid w-full max-w-[460px] grid-cols-3 gap-2.5">
        {BENCHMARKS.map((item) => (
          <button
            key={item.id}
            type="button"
            onClick={() => setSelectedId(item.id)}
            title={zh ? `点击查看 ${item.label} 测评详情` : `View ${item.label} benchmark details`}
            className="cursor-pointer rounded-xl border border-hairline bg-card/75 px-3 py-2.5 text-center shadow-2xs backdrop-blur-xs transition-colors hover:border-hairline-strong hover:bg-card dark:border-white/[0.08] dark:bg-white/[0.025] dark:shadow-none dark:hover:border-white/[0.18] dark:hover:bg-white/[0.05]"
          >
            <div className="font-mono text-sm font-semibold text-fg tabular-nums dark:text-white">
              {item.value}
            </div>
            <div className="mt-0.5 truncate text-[10.5px] text-fg-muted dark:text-neutral-400">
              {item.label}
            </div>
          </button>
        ))}
      </div>

      <Dialog open={selected !== null} onOpenChange={(open) => { if (!open) setSelectedId(null); }}>
        <DialogContent className="max-w-lg rounded-2xl">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <BarChart3 className="h-4 w-4 text-fg-muted" />
              <span>{zh ? "公开基准测评详情" : "Public Benchmark Details"}</span>
            </DialogTitle>
            <DialogDescription>{t("landing.benchmarkProtocol")}</DialogDescription>
          </DialogHeader>

          {selected && (
            <div className="space-y-4">
              {/* Dataset switcher */}
              <div className="grid grid-cols-3 gap-2">
                {BENCHMARKS.map((item) => {
                  const active = item.id === selected.id;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => setSelectedId(item.id)}
                      className={cn(
                        "cursor-pointer rounded-xl border px-2.5 py-2 text-center transition-colors",
                        active
                          ? "border-hairline-strong bg-muted/80 text-fg shadow-2xs"
                          : "border-hairline bg-sidebar/40 text-fg-muted hover:border-hairline-strong hover:text-fg",
                      )}
                    >
                      <div className="font-mono text-sm font-semibold tabular-nums text-fg">
                        {item.value}
                      </div>
                      <div className="mt-0.5 truncate text-[10.5px]">{item.label}</div>
                    </button>
                  );
                })}
              </div>

              {/* Detail panel */}
              <div className="space-y-3 rounded-xl border border-hairline bg-sidebar/40 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="text-sm font-semibold text-fg">{selected.label}</div>
                    <div className="mt-0.5 text-[11.5px] text-fg-muted">
                      {zh ? selected.typeZh : selected.typeEn}
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <Badge className="font-mono text-[11px]">{selected.metric}</Badge>
                    <Badge className="border-hairline-strong bg-card font-mono text-[11px] font-semibold text-fg">
                      {selected.value}
                    </Badge>
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-2.5 text-xs">
                  <div className="rounded-lg border border-hairline bg-card/80 px-3 py-2">
                    <div className="text-[10.5px] text-fg-muted">
                      {zh ? "评测规模" : "Evaluation Scale"}
                    </div>
                    <div className="mt-0.5 font-mono text-xs font-medium text-fg tabular-nums">
                      {t(selected.pages ? "landing.benchmarkPages" : "benchmark.docQueries", {
                        docs: selected.corpus,
                        queries: selected.queries,
                      })}
                    </div>
                  </div>
                  <div className="rounded-lg border border-hairline bg-card/80 px-3 py-2">
                    <div className="text-[10.5px] text-fg-muted">
                      {zh ? "评测配置" : "Pipeline"}
                    </div>
                    <div className="mt-0.5 text-xs font-medium text-fg">
                      {t("landing.benchmarkProtocol")}
                    </div>
                  </div>
                </div>

                <p className="text-xs leading-relaxed text-fg-secondary">
                  {zh ? selected.descZh : selected.descEn}
                </p>
              </div>

              <div className="flex items-center justify-between gap-3 pt-1">
                <span className="text-[11px] text-fg-muted">
                  {zh
                    ? "所有结果均在完整官方测试集上可复现"
                    : "All numbers reproduced on full official test splits"}
                </span>
                <a
                  href={REPORT_URL}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-fg underline decoration-hairline-strong underline-offset-4 transition-colors hover:decoration-fg"
                >
                  <span>{t("landing.benchmarkReport")}</span>
                  <ArrowUpRight className="h-3.5 w-3.5" />
                </a>
              </div>
            </div>
          )}
        </DialogContent>
      </Dialog>
    </>
  );
}
