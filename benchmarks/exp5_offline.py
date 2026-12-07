"""Deterministic PageIndex protocol surrogate. It consumes only model-visible input."""

from __future__ import annotations

import json

from exp5_delta import overlap
from exp5_meter import active_operation


class OfflineCompletion:
    async def __call__(self, task: str, instruction: str, data: dict, max_tokens: int) -> str:
        if task == "summarize":
            result = {"summaries": {
                n["node_id"]: n["title"] + " " + n["excerpt"][:350] for n in data["nodes"]
            }}
        elif task == "root":
            result = {"summaries": {"root": " ".join(n["title"] for n in data["outline"])[:400]}}
        elif task == "route":
            docs = sorted(
                data["catalog"], key=lambda d: -overlap(data["query"], json.dumps(d)),
            )
            result = {"document_ids": [d["document_id"] for d in docs[:2]]}
        elif task == "retrieve":
            nodes = self._rank(data, [n for tree in data["trees"] for n in tree["nodes"]])
            result = {"nodes": [self._cite(node) for node in nodes[:5]]}
        elif task == "compare":
            result = {"changes": self._changes(data)}
        else:
            raise ValueError(f"Unknown offline task {task}")
        serialized = json.dumps(result)
        scope = active_operation.get()
        if scope:
            scope.simulated_prompt_tokens += (len(instruction) + len(json.dumps(data)) + 3) // 4
            scope.simulated_completion_tokens += (len(serialized) + 3) // 4
        return serialized

    @staticmethod
    def _rank(data: dict, nodes: list[dict]) -> list[dict]:
        return sorted(nodes, key=lambda n: (
            -overlap(data["query"], n["title"] + " " + n["summary"]),
            n["end_page"] - n["start_page"],
        ))

    @staticmethod
    def _cite(node: dict) -> dict:
        return {"node_id": node["node_id"], "page": node["start_page"]}

    def _changes(self, data: dict) -> list[dict]:
        old, new = ({n["title"]: n for n in t["nodes"]} for t in data["trees"])
        rows = []
        for title in sorted(old.keys() | new.keys()):
            left, right = old.get(title), new.get(title)
            if left and right and left["start_page"] == right["start_page"]:
                continue
            kind = "moved" if left and right else ("added" if right else "removed")
            rows.append((overlap(data["query"], title), {
                "kind": kind, "before": self._cite(left) if left else None,
                "after": self._cite(right) if right else None,
            }))
        return [value for rank, value in sorted(rows, key=lambda item: -item[0])[:1] if rank]
