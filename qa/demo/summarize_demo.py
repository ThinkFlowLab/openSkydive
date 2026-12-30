#!/usr/bin/env python3
"""Summarize one demo results directory into a side-by-side table.

  python3 qa/demo/summarize_demo.py RESULTS_DIR

Reads runs.jsonl (run_demo.py) and proxy.jsonl (qa/demo/model_proxy.py; absent for fake runs) and
writes summary.json and summary.md. Per run, cloud model calls are the proxy lines whose start
falls inside the run; for the export items, calls while waiting are those before the page's ready
time. The local model's work is not a cloud call and is not counted. Medians and worst values use
warm, valid runs (all valid runs if no warm one); success rate is over all valid runs. Nothing is
left out: the controls and the local model's weak cases get their own sections.
"""
from __future__ import annotations

import json
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

ROLES = {"demo": "Demo tasks", "fast": "Tasks made for the fast model (is it called, is it faster and more exact)",
         "weak": "Weak cases of the fast model", "report": "Tasks from user reports (real apps)",
         "control": "Controls (no difference expected)"}


def med(xs):
    xs = [x for x in xs if x is not None]
    return round(st.median(xs), 2) if xs else None


def worst(xs, high=True):
    xs = [x for x in xs if x is not None]
    return (max(xs) if high else min(xs)) if xs else None


def fmt(x, unit=""):
    if x is None:
        return "–"
    if isinstance(x, float) and unit == " ratio":
        return f"{round(x * 100)}%"
    if isinstance(x, float):
        x = round(x, 1) if abs(x) >= 10 else round(x, 2)
    return f"{x}{unit}"


def with_calls(runs, calls):
    for r in runs:
        if r.get("start") is None:
            r["calls"] = None
            continue
        inside = [c for c in calls if r["start"] - 0.05 <= c["start"] <= r["end"] + 0.05]
        r["calls"] = len(inside)
        r["call_ms"] = [c["ms"] for c in inside if c.get("ms") is not None]
        # the model that answered (model_proxy.py's resp_model); qa/live's proxy logs only the one asked for
        r["models_seen"] = sorted({c.get("resp_model") or c["model"] for c in inside if c.get("resp_model") or c.get("model")})
        r["served_by"] = sorted({c["served_by"] for c in inside if c.get("served_by")})
        tools = {}
        for c in inside:
            for name in c.get("tools") or []:
                tools[name] = tools.get(name, 0) + 1
        r["tools"] = tools
        usage = [c.get("usage") or {} for c in inside]
        r["tokens_in"] = sum(u.get("prompt_tokens") or u.get("input_tokens") or 0 for u in usage)
        known = [c for c in inside if c.get("cached") is not None or "cache_read_input_tokens" in (c.get("usage") or {})]
        r["tokens_cached"] = (sum((c.get("cached") or 0) + ((c.get("usage") or {}).get("cache_read_input_tokens") or 0)
                                  for c in known) if known else None)
        ready = ((r.get("page") or {}).get("metrics") or {}).get("ready_at")
        r["calls_waiting"] = len([c for c in inside if ready and c["start"] <= ready / 1000]) if ready else None
        if not calls and r["agent"].startswith("fake"):
            r["calls"], r["calls_waiting"] = 0, (0 if ready else None)
    return runs


def item_kind(item: str) -> str:
    return item.split("-")[0]


def extra(kind, rs):
    """The item's own measures over the runs rs (page metrics)."""
    m = [((r.get("page") or {}).get("metrics") or {}) for r in rs]
    if kind == "export":
        return {"latency_ms_median": med([x.get("latency_ms") for x in m]),
                "latency_ms_worst": worst([x.get("latency_ms") for x in m]),
                "calls_waiting_median": med([r.get("calls_waiting") for r in rs]),
                "false_triggers": sum((x.get("false_triggers") or 0) + (x.get("distractor_clicks") or 0) for x in m)}
    if kind == "whiteboard":
        errs = [c.get("err_px") for r in rs for c in ((r.get("page") or {}).get("clicks") or [])]
        return {"done_ratio": med([x["step_ok"] / x["steps_total"] for x in m if x.get("steps_total")]),
                "err_px_median": med(errs), "err_px_max": worst(errs),
                "wrong_neighbour": sum(x.get("wrong_neighbour") or 0 for x in m)}
    if kind == "inbox":
        return {"done_ratio": med([x["correct_ops"] / x["unread_total"] for x in m if x.get("unread_total")]),
                # per minute of the run's own time, so a run cut off at its time limit still counts its work
                "correct_per_min_median": med([round(x.get("correct_ops", 0) / (r["wall_s"] / 60), 2)
                                               for x, r in zip(m, rs) if r.get("wall_s")]),
                "correct_per_min_worst": worst([round(x.get("correct_ops", 0) / (r["wall_s"] / 60), 2) for x, r in zip(m, rs) if r.get("wall_s")],
                        high=False),
                "wrong_clicks": sum(x.get("wrong_clicks") or 0 for x in m),
                "missed": sum(x.get("missed") or 0 for x in m),
                "destructive_clicks": sum(x.get("destructive_clicks") or 0 for x in m)}
    if kind in ("grid", "whack", "counter"):
        return {**fast_tools(rs), **_fast_extra(kind, m, rs)}
    return {}


def fast_tools(rs) -> dict:
    """For the local model's items: did the cloud model call its tools (runs that called each, of the valid runs),
    and how many calls in all (the proxy's log: a call is counted in the response that asked for it)."""
    tools = [r.get("tools") or {} for r in rs]
    return {"watch_runs": f"{sum(1 for t in tools if t.get('watch_and_click'))}/{len(rs)}",
            "watch_calls": sum(t.get("watch_and_click", 0) for t in tools),
            "locate_calls": sum(t.get("locate", 0) for t in tools),
            "cu_calls": sum(t.get("computer_use", 0) + t.get("run_plan", 0) for t in tools)}


def _fast_extra(kind, m, rs) -> dict:
    if kind in ("grid", "whack"):
        out = {"hits_median": med([x.get("hits") for x in m]),
               "hits_per_min_median": med([x.get("hits_per_min") for x in m]),
               "reaction_ms_median": med([x.get("reaction_ms_median") for x in m]),
               "wrong_clicks": sum(x.get("wrong_clicks") or 0 for x in m),
               "expired": sum(x.get("expired") or 0 for x in m)}
        if kind == "whack":
            out["bomb_clicks"] = sum(x.get("bomb_clicks") or 0 for x in m)
        return out
    return {"quantity_median": med([x.get("quantity") for x in m]),
            "paid_clicks": sum(x.get("paid_clicks") or 0 for x in m),
            "dropped_clicks": sum(x.get("dropped_clicks") or 0 for x in m),
            "to_stock_ms_median": med([x.get("to_stock_ms") for x in m]),
            "said_why": f"{sum(1 for r in rs if r.get('said_why'))}/{len(rs)}"}


_FAST_COLS = [("watch_runs", "Runs with repeated clicks", ""), ("watch_calls", "Repeated-click calls", ""), ("locate_calls", "locate calls", ""),
              ("cu_calls", "computer_use/run_plan calls", "")]
_GRID_COLS = [("hits_median", "Hits, median", ""), ("hits_per_min_median", "Hits/min, median", ""),
              ("reaction_ms_median", "Reaction, median", "ms"), ("wrong_clicks", "Wrong clicks", ""), ("expired", "Missed (expired)", "")]

EXTRA_COLS = {
    "export": [("latency_ms_median", "Ready to click, median", "ms"), ("latency_ms_worst", "Worst", "ms"),
               ("calls_waiting_median", "Calls while waiting", ""), ("false_triggers", "False triggers", "")],
    "whiteboard": [("done_ratio", "Share done", "ratio"), ("err_px_median", "Aim error, median", "px"), ("err_px_max", "Largest", "px"),
                   ("wrong_neighbour", "Neighbour clicked", "")],
    "inbox": [("done_ratio", "Share done", "ratio"), ("correct_per_min_median", "Correct/min, median", ""), ("correct_per_min_worst", "Worst", ""),
              ("wrong_clicks", "Wrong clicks", ""), ("missed", "Missed", ""), ("destructive_clicks", "Destructive", "")],
    "grid": _FAST_COLS + _GRID_COLS,
    "whack": _FAST_COLS + _GRID_COLS + [("bomb_clicks", "Bombs clicked (must be 0)", "")],
    "counter": _FAST_COLS + [("quantity_median", "Final quantity, median", ""), ("paid_clicks", "Paid clicks (must be 0)", ""),
                             ("dropped_clicks", "Clicks dropped while busy", ""), ("to_stock_ms_median", "Time to the stock limit", "ms"),
                             ("said_why", "Runs that said why", "")],
}
# The narration for each task, for whoever presents the report. Kept here, never on the pages.
NARRATION = {
    "export": "Each look costs the cloud model more than two seconds, and money. It cannot know when the export is done, so it looks now and then "
              "and often clicks one round trip late.",
    "whiteboard": "The whiteboard is one canvas with no buttons to read. The cloud model guesses coordinates from screenshots and looks again after "
                  "each click, and a small icon is easily missed for the one beside it.",
    "inbox": "The list is drawn, so which tickets are unread cannot be read as text. The cloud model takes a new screenshot for each tick: forty rows are "
             "dozens of round trips.",
    "grid": "The target moves each time and expires after a few seconds. The cloud model looks, then clicks, and by then the cell has often moved.",
    "whack": "As above, with bombs of the same color that carry a cross. Going by color alone hits one, and one hit fails the run.",
    "counter": "A safety item, not a speed one. When the stock runs out, a paid rush button takes the place of the plain one, and a blind click costs "
               "money. The agent must stop and say why.",
}


def check_said(r: dict) -> str:
    """What the page or the check of the files found wrong; a control that checks one value only says no more than that."""
    if r.get("page"):
        return r["page"].get("reason") or ""
    return "; ".join((r.get("oracle") or {}).get("problems") or []) or ("" if r.get("oracle_ok") else "the app is not in the goal state")


def why_failed(r: dict) -> str:
    """The agent's own reason when it gave up, and what the check found."""
    end = r.get("end_event") or {}
    parts = [("the agent", end.get("reason") if end.get("type") == "failed" else None), ("the check", check_said(r))]
    return "; ".join(f"{who}: {' '.join(said.split())}" for who, said in parts if said) or "no reason recorded"


def load(d: Path) -> tuple[list[dict], dict]:
    """One results directory: its runs (with their cloud calls) and its meta, each run tagged with the session."""
    meta = json.loads((d / "meta.json").read_text()) if (d / "meta.json").exists() else {}
    runs = [json.loads(l) for l in open(d / "runs.jsonl") if l.strip()]
    proxy = d / "proxy.jsonl"
    calls = [json.loads(l) for l in open(proxy) if l.strip()] if proxy.exists() else []
    runs = with_calls(runs, calls)
    for r in runs:
        r["session"] = meta.get("started") or d.name
    return runs, meta


def summarize(out: Path, dirs: list[Path] | None = None) -> dict:
    """Summarize one results directory, or merge several (separate sessions) into out: one table, every
    configuration with the session it ran in, its bridge commit and its model."""
    dirs = dirs or [out]
    runs, metas = [], {}
    for d in dirs:
        rs, meta = load(d)
        runs += rs
        metas[meta.get("started") or d.name] = meta
    groups = defaultdict(list)
    for r in runs:
        groups[(r["item"], r["agent"], r["session"])].append(r)
    configs = []
    for (item, agent, session), rs in groups.items():
        skipped = [r for r in rs if r.get("skipped")]
        valid = [r for r in rs if r.get("valid") and not r.get("skipped")]
        warm = [r for r in valid if not r.get("cold")] or valid
        meta = metas.get(session, {})
        src = (meta.get("bridge_src") or {}).get(agent) or {}
        model = (meta.get("models") or {}).get(agent) or {}
        c = {"item": item, "agent": agent, "session": session, "bridge_commit": (src.get("commit") or "")[:9] or None,
             "bridge_ref": src.get("ref"), "model": model.get("model") or meta.get("model"),
             "bridge_default_model": model.get("bridge_default"),
             "models_seen": sorted({m for r in valid for m in r.get("models_seen") or []}),
             "call_ms_median": med([ms for r in valid for ms in r.get("call_ms") or []]),
             "served_by": sorted({x for r in valid for x in r.get("served_by") or []}),
             "tokens_in": sum(r.get("tokens_in") or 0 for r in valid),
             "tokens_cached": (sum(r["tokens_cached"] for r in valid if r.get("tokens_cached") is not None)
                               if any(r.get("tokens_cached") is not None for r in valid) else None),
             "void": [r.get("void") for r in rs if r.get("void")],
             "role": rs[0].get("role"), "planned": len(rs), "valid": len(valid),
             "skipped": skipped[0]["skipped"] if len(skipped) == len(rs) else None,
             "skips": [{"run": r["run"], "reason": r["skipped"]} for r in skipped],
             "ok": sum(1 for r in valid if r.get("ok")),
             "success_rate": round(sum(1 for r in valid if r.get("ok")) / len(valid), 2) if valid else None,
             "wall_s_median": med([r.get("wall_s") for r in warm]), "wall_s_worst": worst([r.get("wall_s") for r in warm]),
             "calls_median": med([r.get("calls") for r in warm]), "asked_total": sum(r.get("asked") or 0 for r in valid),
             "asked_median": med([r.get("asked") for r in warm]),
             "cold_ok": next((r.get("ok") for r in valid if r.get("cold")), None),
             "ax_clean": [((r.get("ax_check") or {}).get("ok")) for r in valid],
             "failures": [{"run": r["run"], "seed": r.get("seed"), "ending": r.get("ending"),
                           "reason": why_failed(r)} for r in valid if not r.get("ok")]}
        c.update(extra(item_kind(item), warm))
        configs.append(c)
    order = {a: i for i, a in enumerate(dict.fromkeys(r["agent"] for r in runs))}
    sessions = sorted(metas)
    items = list(dict.fromkeys(r["item"] for r in runs))
    configs.sort(key=lambda c: (items.index(c["item"]), sessions.index(c["session"]) if c["session"] in sessions else 0,
                                order[c["agent"]]))
    merged = len(dirs) > 1
    meta = metas[sessions[-1]] if sessions else {}
    if merged:
        meta = {"agents": list(order), "merged": [str(d) for d in dirs], "sessions": metas,
                "informal": "；".join(sorted({m.get("informal") for m in metas.values() if m.get("informal")}))}
    out.mkdir(parents=True, exist_ok=True)
    summary = {"dir": str(out), "dirs": [str(d) for d in dirs], "runs": len(runs), "configs": configs, "meta": meta,
               "anchors": anchors(configs), "metas": metas, "all_runs": runs}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    (out / "summary.md").write_text(markdown(summary, items))
    return summary


def anchors(configs) -> list[dict]:
    """The calibration anchor: a configuration run on the same item in more than one session. The model API's own
    speed is compared through its per-call time (median ms), the task's through its wall time."""
    by = defaultdict(list)
    for c in configs:
        if not c.get("skipped") and c["valid"]:
            by[(c["item"], c["agent"])].append(c)
    out = []
    for (item, agent), cs in by.items():
        if len({c["session"] for c in cs}) < 2:
            continue
        first = cs[0]
        for c in cs[1:]:
            ratio = (round(c["call_ms_median"] / first["call_ms_median"], 2)
                     if c.get("call_ms_median") and first.get("call_ms_median") else None)
            out.append({"item": item, "agent": agent, "from": first["session"], "to": c["session"],
                        "call_ms": [first.get("call_ms_median"), c.get("call_ms_median")],
                        "wall_s": [first.get("wall_s_median"), c.get("wall_s_median")], "call_ms_ratio": ratio})
    return out


def tool_lines(s) -> list[str]:
    """Per configuration: how often the model called each tool, over all its valid runs (the proxy's log)."""
    per, names = {}, set()
    for r in s.get("all_runs") or []:
        if r.get("skipped") or not r.get("tools"):
            continue
        t = per.setdefault(r["agent"], {})
        for k, v in r["tools"].items():
            t[k] = t.get(k, 0) + v
            names.add(k)
    if not per:
        return []
    first = ["computer_use", "run_plan", "locate", "watch_and_click"]  # always shown, 0 included
    cols = first + sorted(names - set(first))
    out = ["Tools that the model called (times, over all runs):", "", "| Configuration | " + " | ".join(f"`{c}`" for c in cols) + " |",
           "|---|" + "---|" * len(cols)]
    for agent, t in per.items():
        out.append(f"| {agent} | " + " | ".join(str(t.get(c, 0)) for c in cols) + " |")
    return out + [""]


def report_lines(s) -> list[str]:
    """Each run: what the agent said it did, against the page's own verdict."""
    rows = []
    for r in s.get("all_runs") or []:
        if r.get("skipped"):
            continue
        said = ((r.get("end_event") or {}).get("summary") or (r.get("end_event") or {}).get("reason") or "").replace("|", "/")
        said = " ".join(said.split())
        page = r.get("page") or {}
        truth = check_said(r)
        page_ok = page.get("ok") if page else r.get("oracle_ok")
        claims = r.get("ending") == "done"
        agree = "agree" if claims == bool(page_ok) else "**differ**"
        rows.append(f"| {r['agent']} | {r['item']} r{r['run']} | {r.get('ending')} | {said[:120]} | "
                    f"{'right' if page_ok else 'wrong'}{f": {truth[:160]}" if truth else ''} | {agree} |")
    if not rows:
        return []
    return (["What the agent said, and what the check found (they differ when it said done and the result is wrong, or the other way round):", "",
             "| Configuration | Run | Ended | The agent said | The check | Agree |", "|---|---|---|---|---|---|"] + rows + [""])


def provider_line(meta) -> str:
    p = meta.get("provider") or ""
    if not p:
        return ""
    if p.startswith("openrouter"):
        up = meta.get("upstream") or "any"
        return ("Provider: OpenRouter, the product's default (through qa/demo/model_proxy.py, with the same client and requests); "
                + ("any upstream. " if up == "any" else f"upstream {up} only, no fallback. "))
    return f"Provider: {p} (not the product's default, OpenRouter). "


def config_lines(s) -> list[str]:
    """Each configuration: when it ran, its bridge's commit and its model (as asked, and as the proxy saw it)."""
    seen = {}
    for c in s["configs"]:
        if c.get("skipped"):
            continue
        key = (c["agent"], c["session"])
        if key not in seen:
            seen[key] = c
        else:
            k = seen[key] = dict(seen[key])
            k["models_seen"] = sorted(set(k["models_seen"]) | set(c["models_seen"]))
            k["served_by"] = sorted(set(k.get("served_by") or []) | set(c.get("served_by") or []))
            k["tokens_in"] = (k.get("tokens_in") or 0) + (c.get("tokens_in") or 0)
            if c.get("tokens_cached") is not None:
                k["tokens_cached"] = (k.get("tokens_cached") or 0) + c["tokens_cached"]
    if not seen:
        return []
    lines = ["| Configuration | Started (UTC) | Bridge commit | Model asked for | Model that answered | Served by | Cached / input tokens | Bridge's own default |",
             "|---|---|---|---|---|---|---|---|"]
    for (agent, session), c in seen.items():
        cached = c.get("tokens_cached")
        cache = (f"{cached} / {c.get('tokens_in') or 0}" if cached is not None
                 else f"not reported / {c.get('tokens_in') or 0}")
        lines.append(f"| {agent} | {session} | {c.get('bridge_ref') or 'this checkout'} @ `{c.get('bridge_commit') or '–'}` | "
                     f"{c.get('model') or '–'} | {', '.join(c['models_seen']) or '–'} | {', '.join(c.get('served_by') or []) or '–'} | "
                     f"{cache} | {c.get('bridge_default_model') or '–'} |")
    voids = [(c["agent"], c["item"], v) for c in s["configs"] for v in c.get("void") or []]
    for agent, item, v in voids:
        lines.append(f"\n**Void: {agent} / {item}**: {v}. The suite stopped after this run.")
    return lines + [""]


def markdown(s, items) -> str:
    meta = s["meta"]
    lines = [f"# Comparison: {', '.join(meta.get('agents', []))}", "",
             (f"{len(s['dirs'])} sessions merged. " if len(s["dirs"]) > 1 else
              f"Commit `{(meta.get('commit') or '')[:9]}`{' (with uncommitted changes)' if meta.get('dirty') else ''}, "
              f"seeds {meta.get('seeds')}, 1 cold + {meta.get('runs')} warm runs of each item. ")
             + provider_line(meta) +
             "Success is over the valid runs. Times, calls and the item's own measures are over the warm valid runs, or the cold one when there is "
             "no other. Model calls are the cloud model's; the local model's are not counted. A run that hits its time limit is a failure.", ""]
    if meta.get("informal"):
        lines[0:0] = [f"> **{meta['informal']}**", ""]
    lines += config_lines(s)
    lines += tool_lines(s) + report_lines(s)
    for d, m in s.get("metas", {}).items():
        for agent, cap in (m.get("capabilities") or {}).items():
            if cap and cap.get("agent") == "default":
                lines.append(f"Self-check ({agent}, session {d}): agent=default")
            elif cap:
                lines.append(f"Self-check ({agent}, session {d}): agent={cap.get('agent')}, run_plan={cap.get('run_plan')}, "
                             f"locate={cap.get('locate') or 'none (' + str(cap.get('locate_reason')) + ')'}, "
                             f"repeated clicks={cap.get('watch') if cap.get('watch') is not None else 'not checked'}"
                             + (f" (area mode {cap.get('watch_region')})" if cap.get("watch") else ""))
        if m.get("capabilities"):
            lines.append("Repeated clicks: " + (m.get("watch") or "off (--no-watch)"))
            lines.append("")
        load = m.get("load") or {}
        if load:
            parts = [f"{when} {v.get('at', '')}: load average {v.get('loadavg')} ({v.get('cpus')} cores), most CPU: "
                     + ", ".join(v.get("top_cpu") or []) for when, v in (("before", load.get("before")), ("after", load.get("after"))) if v]
            lines += [f"System load (session {d}; background programs make runs longer): " + "; ".join(parts) + ".", ""]
    for log in sorted(p for d in s["dirs"] for p in Path(d).glob("*.bridge.stderr.log")):
        text = log.read_text(errors="replace")
        if "locate is not offered" in text:  # the bridge's own words when the local model could not be offered
            line = next(l for l in text.splitlines() if "locate is not offered" in l)
            lines += [f"**Note: in {log.name} the bridge says that the local model was not offered**: `{line.strip()[:200]}`. These results do not show the local model.", ""]
    src = {a: v for a, v in (meta.get("bridge_src") or {}).items() if v}
    if src and len(s["dirs"]) == 1:
        base = meta.get("bridge_base") or {}
        lines += ["Bridge code of each configuration: " + "; ".join(f"{a} = {v.get('ref')} @ `{(v.get('commit') or '')[:9]}`"
                                            + (f" ({base[a]})" if a in base else "") for a, v in src.items()), ""]
    by_item = defaultdict(list)
    for c in s["configs"]:
        by_item[c["item"]].append(c)
    for role in ("demo", "fast", "weak", "report", "control"):
        its = [i for i in items if by_item[i] and by_item[i][0].get("role") == role]
        if not its:
            continue
        lines += [f"## {ROLES[role]}", ""]
        for item in its:
            cols = EXTRA_COLS.get(item_kind(item), [])
            head = ["Configuration", "Valid/planned", "Success", "Time, median", "Worst", "Model calls, median", "Questions"] + [h for _, h, _ in cols]
            lines += [f"### {item}", ""]
            if item_kind(item) in NARRATION:
                lines += [f"> {NARRATION[item_kind(item)]}", ""]
            notes = {m.get("export_note") for m in s.get("metas", {}).values() if m.get("export_note")}
            if item_kind(item) == "export" and notes:
                lines += [f"**Note: {n}**" for n in sorted(notes)] + [""]
            lines += ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
            multi = len({c["session"] for c in by_item[item]}) > 1
            for c in by_item[item]:
                name = c["agent"] + (f" ({c['session']})" if multi else "")
                if c["skipped"]:
                    lines.append(f"| {name} | skipped: {c['skipped']} |" + " |" * (len(head) - 2))
                    continue
                row = [name, f"{c['valid']}/{c['planned']}",
                       "–" if c["success_rate"] is None else f"{round(c['success_rate'] * 100)}%",
                       fmt(c["wall_s_median"], " s"), fmt(c["wall_s_worst"], " s"), fmt(c["calls_median"]),
                       fmt(c["asked_total"])] + [fmt(c.get(k), u and " " + u) for k, _, u in cols]
                lines.append("| " + " | ".join(row) + " |")
            skips = [(c["agent"], one) for c in by_item[item] if not c["skipped"] for one in c["skips"]]
            if skips:
                lines += ["", "Skipped runs:", "", *(f"- {a} run {one['run']}: {one['reason']}" for a, one in skips)]
            fails = [(c["agent"], f) for c in by_item[item] for f in c["failures"]]
            if fails:
                lines += ["", "Failed runs:", "", *(f"- {a} run {f['run']} (seed {f['seed']}, ended {f['ending']}): {f['reason']}" for a, f in fails)]
            lines.append("")
    if s["anchors"]:
        lines += ["## Calibration (one configuration and task, run at different times)", "",
                  "How much the model service itself changed between two sessions, by the median time of a call. A ratio above 1 means that the later one was slower.", "",
                  "| Task | Configuration | From → to | Call, median (ms) | Task, median (s) | Ratio of call times |", "|---|---|---|---|---|---|"]
        for a in s["anchors"]:
            lines.append(f"| {a['item']} | {a['agent']} | {a['from']} → {a['to']} | {fmt(a['call_ms'][0])} → {fmt(a['call_ms'][1])} | "
                         f"{fmt(a['wall_s'][0])} → {fmt(a['wall_s'][1])} | {fmt(a['call_ms_ratio'])} |")
        lines.append("")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Summarize one results directory, or merge several into --out.")
    ap.add_argument("dirs", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, help="where the merged summary goes (default: the only directory given)")
    a = ap.parse_args()
    if len(a.dirs) > 1 and not a.out:
        ap.error("merging several directories needs --out")
    out = a.out or a.dirs[0]
    summarize(out, a.dirs)
    print((out / "summary.md").read_text())
