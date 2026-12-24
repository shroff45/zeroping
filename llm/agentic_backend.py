# llm/agentic_backend.py
# Answers the owner's questions with the local model and the ledger tools.
#
# HOW IT WORKS:
#   1. The question and the tool list go to the model.
#   2. While the model asks for tools, run them and give back the results,
#      for at most MAX_TOOL_ROUNDS rounds. The same call is never run twice.
#   3. The model writes the answer.
#   4. Every number must come from the engines or a tool result (is_grounded),
#      and no customer may be given another customer's amount (check_answer).
#
# If the model is offline or an answer fails a check, the owner gets fixed
# wording built from the engine numbers instead. ask() also returns the list of
# tool calls, which the Settings page shows.

from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any

import requests

from core.config import OLLAMA_TIMEOUT
from core.money import d_sum, format_inr
from core.schemas import AnalysisResult
from core.words import RISK
from llm.backend import OllamaBackend
from llm.grounding import build_allowlist, extract_numbers, is_grounded
from mcp.executor import MCPToolExecutor
from mcp.server import TOOL_DEFINITIONS

MAX_TOOL_ROUNDS = 4

_SYSTEM_AGENTIC = """\
You are LedgeAI, an AI financial copilot for Indian MSEs.
You have access to tools that retrieve pre-computed financial analysis.

RULES:
1. Use a tool when the user asks a factual question about their finances.
   Use more than one tool if the question needs it. Never repeat a call.
2. Copy all ₹ amounts and numbers EXACTLY from the tool result.
3. Do NOT compute, estimate, or invent any number.
4. Answer in plain English. No jargon. 2-4 sentences maximum.
5. If you cannot answer from the tool result, say so honestly.
"""

_NUDGE = "Yes. Do not ask me anything else. Use the tools now, then answer my first question."

# Too common in questions or business names to identify a customer on their own.
_COMMON_WORDS = frozenset("""
    a about account all am an and any are bank bill bills builders business buyer can cash client
    clients co company credit customer customers day days do does enterprise enterprises first for
    from get good has have how i in india industries interiors invoice invoices is it late limited
    llp loan ltd me money month more most much my new no not of on or our out overdue owe owes pay
    paid payment payments pvt private risk runway sales service services shop shri should sri store
    stores supplies the they this to today trader traders we week what when which who will with you
""".split())


def _words(text: str) -> list[str]:
    # Split on punctuation, not \W: Hindi vowel signs count as \W and would cut names up.
    return [w for w in re.split(r"[\s.,;:!?&/()\"'’‘“”-]+", text.casefold()) if w]


def find_clients(text: str, clients: list[str]) -> list[str]:
    """Customers named in the text, by full name or by a word only one customer has."""
    said = _words(text)
    names = {c: _words(c) for c in clients}

    def contains(outer: list[str], inner: list[str]) -> bool:
        return any(outer[i:i + len(inner)] == inner for i in range(len(outer) - len(inner) + 1))

    full = [c for c, w in names.items() if w and contains(said, w)]
    # "Apex Builders" also contains a customer called "Apex": keep the longer name.
    full = [c for c in full if not any(
        o != c and len(names[o]) > len(names[c]) and contains(names[o], names[c]) for o in full)]
    if full:
        return full
    spoken = {w for w in said if len(w) > 2 and w not in _COMMON_WORDS}
    unique = [w for w in spoken if sum(w in n for n in names.values()) == 1]
    return [c for c, n in names.items() if any(w in n for w in unique)]


class AgenticBackend:
    """
    The "Ask Gemma" question box.

    Args:
        llm:    OllamaBackend instance (shared with main app)
        result: Current AnalysisResult (set after each pipeline run)
    """

    def __init__(self, llm: OllamaBackend, result: AnalysisResult) -> None:
        self.llm      = llm
        self.result   = result
        self.executor = MCPToolExecutor(result)
        self._allowed = build_allowlist(result)
        snap = result.snapshot
        self._owing   = list(dict.fromkeys(r.client for r in snap.receivables))
        self._clients = list(dict.fromkeys(self._owing + [p.client for p in snap.payment_history]))

    def ask(self, query: str, bypass_tools: bool = False) -> tuple[str, list[dict]]:
        """
        Ask a question in plain words. Returns (answer, tool_call_log).

        tool_call_log: list of {"tool": str, "params": dict, "result": dict}.
        """
        log: list[dict] = []
        if not self.llm.health():
            return self._static_answer(query), log

        messages: list[dict] = [
            {"role": "system", "content": _SYSTEM_AGENTIC},
            {"role": "user",   "content": query},
        ]
        answer: str | None = None
        seen: set[str] = set()
        nudged = False

        # One extra turn without tools, so the model has to answer with what it has.
        for turn in range(MAX_TOOL_ROUNDS + 1):
            use_tools = turn < MAX_TOOL_ROUNDS and not bypass_tools
            reply = self._chat(messages, use_tools)
            if reply is None:
                break
            calls = self._parse_tool_calls(reply)
            if not calls:
                answer = (reply.get("content") or "").strip() or None
                if not answer or log or not use_tools or _numbers_in(answer):
                    break
                # No lookup and no figures: it is dodging the question. Push it once.
                if nudged:
                    answer = None
                    break
                nudged = True
                messages += [{"role": "assistant", "content": answer}, {"role": "user", "content": _NUDGE}]
                answer = None
                continue
            if not use_tools:
                break
            messages.append({
                "role": "assistant", "content": "",
                "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in calls],
            })
            for name, params in calls:
                key = json.dumps([name, params], sort_keys=True, default=str)
                if key in seen:
                    outcome = {"error": "You already made this call. Use the earlier result and answer."}
                else:
                    seen.add(key)
                    outcome = self._run_tool(name, params)
                    log.append({"tool": name, "params": params, "result": outcome})
                messages.append({
                    "role": "tool", "tool_name": name,
                    "content": json.dumps(outcome, ensure_ascii=False, default=str),
                })

        if answer and self._is_safe(answer, log):
            return answer, log
        return self._fallback(query, log), log

    # ── Talking to the model ──────────────────────────────────────────

    def _chat(self, messages: list[dict], use_tools: bool) -> dict | None:
        """One model turn. Returns the reply message, or None if there was no reply."""
        payload: dict[str, Any] = {
            "model":    self.llm.model,
            "messages": messages,
            "stream":   False,
            "think":    False,
            "options":  {"temperature": 0.1, "num_predict": 512},
        }
        if use_tools:
            payload["tools"] = TOOL_DEFINITIONS
        try:
            r = requests.post(f"{self.llm.host}/api/chat", json=payload,
                              timeout=getattr(self.llm, "timeout", OLLAMA_TIMEOUT))
            r.raise_for_status()
            message = r.json().get("message")
            return message if isinstance(message, dict) else None
        except requests.HTTPError:
            # Some models refuse the "tools" field. Ask again without it.
            content = self.llm.generate(messages) if use_tools else None
            return {"content": content} if content else None
        except Exception:
            return None

    @staticmethod
    def _parse_tool_calls(reply: dict) -> list[tuple[str, dict]]:
        """Tool calls in Ollama's format, or written as {"tool": ..., "params": ...} in the text."""
        found = [
            (fn.get("name"), fn.get("arguments"))
            for fn in ((c.get("function") or {}) for c in reply.get("tool_calls") or [])
        ]
        if not found:
            try:
                data = json.loads(reply.get("content") or "")
            except json.JSONDecodeError:
                return []
            if not isinstance(data, dict) or "tool" not in data:
                return []
            found = [(data["tool"], data.get("params"))]

        calls = []
        for name, args in found:
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            calls.append((str(name), args if isinstance(args, dict) else {}))
        return calls

    def _run_tool(self, name: str, params: dict) -> dict:
        """Run one tool. The tools need the exact ledger name, so "apex" is looked up first."""
        if "client_name" in params:
            asked = str(params["client_name"])
            match = find_clients(asked, self._owing)
            if len(match) != 1:
                return {"error": f"No single customer matches '{asked}'.", "customers_who_owe": self._owing}
            params = {**params, "client_name": match[0]}
        return self.executor.execute(name, params)

    # ── Checking the answer ───────────────────────────────────────────

    def _is_safe(self, answer: str, log: list[dict]) -> bool:
        allowed = set(self._allowed)
        for call in log:
            # Errors repeat what the model typed, so their numbers prove nothing.
            if "error" not in call["result"]:
                allowed |= _numbers_in(call["result"])
        if not is_grounded(answer, allowed)[0]:
            return False
        try:
            from llm.message_check import check_answer, wrong_days_late
            overdue = {a.days_overdue for a in self.result.anomalies.anomalies}
            return not (check_answer(answer, self._amounts_by_client()) or wrong_days_late(answer, overdue))
        except Exception:
            return False        # an answer that cannot be checked is not shown

    def _amounts_by_client(self) -> dict[str, set[float]]:
        amounts: dict[str, list[float]] = defaultdict(list)
        for r in self.result.snapshot.receivables:
            amounts[r.client].append(r.amount)
        # The total is theirs too: the what-if tool reports it.
        return {c: {*a, float(d_sum(a))} for c, a in amounts.items()}

    # ── Fixed wording ─────────────────────────────────────────────────

    def _fallback(self, query: str, log: list[dict]) -> str:
        named = find_clients(query, self._clients)
        parts = []
        for call in log:
            about = find_clients(str(call["params"].get("client_name", "")), self._owing)
            wrong_customer = named and about and not set(about) & set(named)
            if "error" not in call["result"] and not wrong_customer:
                parts.append(self._tool_result_to_prose(call["tool"], call["result"], named))
        if not parts:
            return self._static_answer(query)
        # The model may have looked up something else, so always cover who was asked about.
        parts += [self._client_answer(c) for c in named if not any(c in p for p in parts)]
        return " ".join(dict.fromkeys(parts))

    def _client_answer(self, client: str) -> str:
        """What one customer owes, straight from the ledger."""
        snap  = self.result.snapshot
        owing = [r for r in snap.receivables if r.client == client]
        if not owing:
            return f"{client} has no unpaid invoices."
        total  = format_inr(float(d_sum(r.amount for r in owing)))
        oldest = min(owing, key=lambda r: r.issue_date)
        age    = (snap.as_of - oldest.issue_date).days
        late   = max((snap.as_of - r.issue_date).days - r.terms_days for r in owing)
        when   = f"{late} days overdue" if late > 0 else "not overdue yet"
        if len(owing) == 1:
            return f"{client} has not paid {total} in {age} days. It is {when}."
        state = f"The latest payment is {when}" if late > 0 else "None are overdue yet"
        return f"{client} owes {total} on {len(owing)} invoices. The oldest is {age} days old. {state}."

    def _tool_result_to_prose(self, tool_name: str, result: dict, named: list[str] | None = None) -> str:
        """
        Synthesize a plain-English answer from a tool result.
        No LLM involved — engine numbers only.
        Called when a check fails or the model gave no answer.
        named: customers in the question, so the answer is about them.
        """
        if "error" in result:
            return f"Tool error: {result['error']}"

        if tool_name == "get_liquidity_score":
            return (
                f"Your cash will last about {result['runway_days']:.0f} days. "
                f"Your risk level is {RISK[result['risk_level']].lower()} ({result['risk_score']}/100, higher is safer). "
                f"Customers take about {result['dso_days']:.0f} days to pay you."
            )

        if tool_name == "get_anomalous_invoices":
            if named:
                return " ".join(self._client_answer(c) for c in named)
            invoices = result.get("invoices", [])
            anomalous = [i for i in invoices if i["severity"] == "ANOMALY"]
            if not anomalous:
                return "No customer is unusually late."
            top = anomalous[0]
            return (
                f"{top['client']} has not paid {top['amount_fmt']} "
                f"in {top['days_since_issue']} days: {top['why']}."
            )

        if tool_name == "get_cashflow_projection":
            co = result.get("crossover_day")
            if co:
                return (
                    f"If late customers do not pay, your cash runs out on day {co}. "
                    f"The lowest point is {result['min_balance_fmt']} on Day {result['min_balance_day']}."
                )
            return (
                f"Your cash is expected to last at least 90 days. "
                f"Day 30: {result['day30_fmt']}, Day 90: {result['day90_fmt']}."
            )

        if tool_name == "get_payment_plan":
            decisions = result.get("decisions", [])
            pay_now   = [d for d in decisions if d["action"] == "PAY_NOW"]
            scheduled = [d for d in decisions if d["action"] == "SCHEDULED"]
            return (
                f"You can safely spend {result['spendable_fmt']} now. "
                f"{len(pay_now)} bill(s) can be paid now. "
                f"{len(scheduled)} bill(s) must wait until customers pay."
            )

        if tool_name == "run_what_if":
            return (
                f"{result['scenario_label']}: your risk would go from "
                f"{RISK[result['old_risk_level']].lower()} to {RISK[result['new_risk_level']].lower()}. "
                f"Cash you would get: {result['delta_cash_fmt']}."
            )

        if tool_name == "get_bankability_report":
            return (
                f"Loan readiness grade: {result['grade']} ({result['score']}/100). "
                f"May fit: {', '.join(result['eligible_schemes']) or 'none of the loan types right now'}. "
                "This is a rough guide, so ask your bank."
            )

        if tool_name == "get_gst_calendar":
            nd = result.get("next_due")
            if nd:
                return (
                    f"Next GST obligation: {nd['description']} due in {nd['days_until']} days "
                    f"({nd['urgency']})."
                )
            return "No upcoming GST obligations in the next 90 days."

        if tool_name == "draft_collection_email" and result.get("body"):
            return f"Here is a draft for {result['client']}:\n\n{result['body']}"

        # Generic fallback
        return json.dumps(result, indent=2, default=str)[:300]

    def _static_answer(self, query: str) -> str:
        """
        Engine-only answer for when the model is offline or an answer fails a check.
        Answers common questions from AnalysisResult data.
        """
        q = query.lower()
        liq  = self.result.liquidity
        proj = self.result.projection
        bank = self.result.bankability

        named = find_clients(query, self._clients)
        if named:
            return " ".join(self._client_answer(c) for c in named)

        if any(w in q for w in ("runway", "days", "cash", "last")):
            return (
                f"Your cash will last about {liq.runway_days:.0f} days. "
                f"Your risk level is {RISK[liq.risk_level].lower()} ({liq.risk_score}/100, higher is safer)."
            )

        if any(w in q for w in ("invoice", "overdue", "client", "customer", "anomal", "who ", "late", "chase")):
            top = next(
                (a for a in self.result.anomalies.anomalies if a.severity == "ANOMALY"), None
            )
            if top:
                return (
                    f"{top.client} has not paid {format_inr(top.invoice_amount)} "
                    f"in {top.days_since_issue} days."
                )
            return "No customer is unusually late."

        if any(w in q for w in ("crossover", "negative", "out of cash", "project")):
            if proj.crossover_day:
                return f"If late customers do not pay, your cash runs out on day {proj.crossover_day}."
            return f"Your cash is expected to last at least 90 days. Day 90 balance: {format_inr(proj.day90)}."

        if any(w in q for w in ("loan", "mudra", "cgtmse", "bank", "credit")):
            return (
                f"Loan readiness grade {bank.grade} ({bank.score}/100). "
                f"May fit: {', '.join(bank.eligible_schemes) or 'none of the loan types right now'}. "
                "This is a rough guide, so ask your bank."
            )

        # Default: risk summary
        return (
            f"Your risk level is {RISK[liq.risk_level].lower()} ({liq.risk_score}/100, higher is safer). "
            f"Your cash will last about {liq.runway_days:.0f} days."
        )


def _numbers_in(value: Any) -> set[float]:
    """Every number in a tool result, including those written inside text."""
    if isinstance(value, bool) or value is None:
        return set()
    if isinstance(value, (int, float)):
        return {float(value)}
    if isinstance(value, str):
        return set(extract_numbers(value))
    items = value.values() if isinstance(value, dict) else value
    return {n for item in items for n in _numbers_in(item)}
