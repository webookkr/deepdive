"""Summarize one round's trace (qdive2 or qdive3) for comparison.
usage: python round_metrics.py <trace dir>"""
import json
import re
import statistics as st
import sys

d = sys.argv[1].rstrip("/\\") + "/"
rs = [json.loads(line) for line in open(d + "trace.jsonl", encoding="utf-8")]
t0, t1 = rs[0]["t"], rs[-1]["t"]
mins = (t1 - t0) / 60
mode = rs[0].get("mode", "qdive2")
acts = [r for r in rs if r["kind"] == "hand_act"]
out = {"mode": mode, "hand_model": rs[0].get("hand_model"), "minutes": round(mins, 1), "hand_acts": len(acts)}

# hand no-effect: each hand hist's last item carries the previous action's screen change
meas = nothing = 0
for r in acts:
    h = r.get("hist") or []
    if h and "screen changed" in h[-1]:
        meas += 1
        nothing += "NOTHING" in h[-1]
dones = sum(1 for r in acts if (r.get("action") or {}).get("action") == "done")
out["hand_no_effect"] = f"{nothing}/{meas} = {nothing / max(1, meas):.0%}"
out["hand_done_rate"] = f"{dones}/{len(acts)} = {dones / max(1, len(acts)):.0%}"
hms = [r["ms"] for r in acts if "ms" in r]
if hms:
    out["hand_ms_median"] = st.median(hms)

if mode == "qdive3":
    bc = [r for r in rs if r["kind"] == "brain_call"]
    goals = [r for r in rs if r["kind"] == "goal"]
    gates = [r for r in rs if r["kind"] == "gate"]
    end = next((r for r in rs if r["kind"] == "end"), {})
    out["brain_calls_per_min"] = round(len(bc) / max(mins, 0.1), 2)
    out["brain_ms_median"] = st.median([r["ms"] for r in bc]) if bc else None
    out["brain_out_tokens_median"] = st.median([r["out_tokens"] or 0 for r in bc]) if bc else None
    out["brain_prefilled_median"] = st.median([r["prefilled"] or 0 for r in bc]) if bc else None
    out["brain_prompt_tokens_last"] = bc[-1]["prompt_tokens"] if bc else None
    out["event_to_goal_ms_median"] = st.median([g["event_to_goal_ms"] for g in goals]) if goals else None
    out["call_to_goal_ms_median"] = st.median([g["call_to_goal_ms"] for g in goals]) if goals else None
    out["gate_calls"] = len(gates)
    out["gate_brain"] = sum(1 for g in gates if g["out"].lower().startswith("brain"))
    out["gate_ms_median"] = st.median([g["ms"] for g in gates]) if gates else None
    out["hand_fallback_acts"] = sum(1 for r in acts if r.get("fallback"))
    out["hand_idle_s"] = end.get("idle_s")
    sec = end.get("seconds") or (t1 - t0)
    out["hand_idle_pct"] = f"{(end.get('idle_s') or 0) / max(1, sec):.0%} (wait actions only; hand never blocks on brain)"
    states = [re.search(r"state:\s*(.+)", r.get("content") or "", re.I) for r in bc]
    texts = [m.group(1) for m in states if m]
else:
    bc = [r for r in rs if r["kind"] == "brain"]
    sd = [r for r in rs if r["kind"] == "step_done"]
    busy = sum(r.get("ms", 0) for r in sd) / 1000
    out["brain_calls_per_min"] = round(len(bc) / max(mins, 0.1), 2)
    out["brain_ms_median"] = st.median([r["ms"] for r in bc]) if bc else None
    out["brain_out_tokens_median"] = st.median([r.get("completion_tokens") or 0 for r in bc]) if bc else None
    pt = [r.get("prompt_tokens") for r in bc if r.get("prompt_tokens")]
    out["brain_prompt_tokens_median"] = st.median(pt) if pt else None
    out["hand_idle_pct"] = f"{1 - busy / max(1, t1 - t0):.0%} (time with no step executing = waiting for brain)"
    keys = [r for r in rs if r["kind"] == "hand_key"]
    kn = sum(1 for r in keys if r.get("change", 1) < 0.01)
    out["key_no_effect"] = f"{kn}/{len(keys)} = {kn / max(1, len(keys)):.0%}"
    fails = sum(1 for r in sd if not r.get("ok"))
    out["steps_failed"] = f"{fails}/{len(sd)}"
    texts = [r.get("situation") or "" for r in bc]

hp = [int(m.group(1)) for t in texts for m in [re.search(r"HP\s*(\d+)\s*/\s*\d+", t)] if m]
fl = [m.group(1) or m.group(2) for t in texts for m in [re.search(r"(?:Floor|층)\s*(\d)\s*/\s*5|(\d)\s*/\s*5", t)] if m]
go = sum(1 for t in texts if "GAME OVER" in t.upper())
out["floors_seen"] = sorted(set(fl))
out["floor_last"] = fl[-1] if fl else None
out["hp_trend"] = hp[:: max(1, len(hp) // 12)]
out["game_over_mentions"] = go
for k, v in out.items():
    print(f"{k}: {v}")
