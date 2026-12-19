"""Discovery: ask the client's people specific questions through the world's ask_person tool.

Round 1: a question plan (one topic per question, each naming the rule or decision it is
about) built from the request, the people's roles and suggested questions, and the policy
pages. Round 2: follow-ups on gaps, contradictions and vague answers. Every question and
answer is logged with an id; the mold cites these ids.
"""

from __future__ import annotations

import asyncio
import json
import re
import logging

from ..stages.router import call_stage
from ..store import now_ms, store
from ..world.mcp_http import McpStopped, retryable

log = logging.getLogger("discovery")

MAX_QUESTIONS = 52          # the world allows 60 per order; keep a margin for the change
ROUND1_TARGET = 34
HARD_CAP = 57               # all rounds together; the world refuses past 60

PLAN_SYSTEM = """You plan a requirements interview for software that a client will run on live customer traffic.
You are given the client's request, the people you can ask (id, name, role, suggested questions) and any policy text.
Write SHORT questions (under 15 words, like "How do we handle gift returns?"), ONE topic per question, each
addressed to the person whose role owns it. People answer by topic: a long question naming several topics gets the
answer for one of them, so never combine topics, and give every question a DIFFERENT topic word (gifts, final sale,
missing parts, kits, rounding, tax, store credit, exchanges, identification, statuses, replies, duplicates, outages...).
Name the rule or clause a question is about when you know it (e.g. "R7 incomplete returns: ...").
Start from each person's suggested questions (rephrase them to be specific). Then cover, for EVERY rule or business
decision the app must make: the exact numbers and thresholds, whether boundaries are inclusive (e.g. is day 30 inside?),
how amounts are rounded, the order in which deductions apply when several rules hit, what the customer is told,
the final ticket/record status for each outcome (ask IT or support to LIST every status value the help desk
accepts, spelled exactly), 2-3 WORKED EXAMPLES with exact amounts from each person who owns
money or decisions (ask "give us a worked example: inputs and the exact result"), what test data (ids) the practice copy
holds (ask IT), every SCHEDULED job or report the app must run (e.g. a weekly packing report: what it counts, which
dates, cut-off times, time zone, where it is sent, its exact format, ask with a worked example), every KIND of request
(each ticket prefix or queue, e.g. refunds vs deliveries vs subscriptions) and who owns it, what happens when an approval is rejected, what happens on duplicates,
ask EVERY person, separately, two questions: "Which requests need your approval before money moves or anything
changes, and above what amount?" and "Which customers or accounts are special (business, office, VIP) and who owns
them?", plus "Which channel do approvals go to?",
retries and outages, which identifiers count as a match, what goes to a person and how, what changes seasonally or is
planned to change, and anything the people know that the request does not say. Prefer questions whose answer changes
what the software does. Reply as JSON: {"questions": [{"persona_id": "...", "topic": "short-topic", "rule": "R1 or null",
"question": "..."}]}"""

FOLLOW_SYSTEM = """You review an interview log for building client software and write follow-up questions.
Find: rules with a missing number or boundary, contradictions between people, vague answers, outcomes with no stated
customer reply or final status, money paths with unclear order of deductions or caps, approval paths with no rejected
branch, and anything a person hinted at but did not explain. Do not repeat a question already answered clearly.
SHORT questions (under 15 words), ONE topic per question, a topic not asked before, addressed to the right person.
Reply as JSON:
{"questions": [{"persona_id": "...", "topic": "...", "rule": "R? or null", "question": "..."}]}"""


def _people(view: dict) -> list[dict]:
    data = view.get("data", view) if isinstance(view, dict) else {}
    people = data.get("personas") or data.get("people") or []
    return [{"id": p.get("id") or p.get("persona_id"), "name": p.get("display_name") or p.get("name"),
             "role": p.get("role"), "suggested_questions": p.get("suggested_questions") or []} for p in people]


async def interview(w, order: dict, *, policy_text: str = "", product_id: str) -> list[dict]:
    """Run both rounds. Returns the log rows: {qid, persona_id, topic, rule, question, answer}."""
    run_id, order_id = order["run_id"], order["order_id"]
    view = await w.view()
    people = _people(view)
    ctx = {"client": order.get("client_name"), "request": order.get("request_text"), "people": people,
           "policy_text": policy_text[:12000]}
    plan = await call_stage("discover", PLAN_SYSTEM, json.dumps(ctx, indent=1), run_id=run_id, product_id=product_id,
                            order_id=order_id, note="question plan")
    # each person's suggested questions word for word first: they are what the people are built to answer
    suggested = [{"persona_id": p["id"], "topic": "suggested", "rule": None, "question": q}
                 for p in people for q in (p.get("suggested_questions") or []) if p.get("id") and q]
    qs = suggested + _fresh(_clean(plan.result.data, people), [{**q, "answer": f"pending {i}"} for i, q in enumerate(suggested)])
    qs = qs[:ROUND1_TARGET]
    log_rows = await _ask_all(w, run_id, order_id, qs, start=1)
    left = MAX_QUESTIONS - len(log_rows)
    if left > 0:
        fctx = {**ctx, "log": [{k: r[k] for k in ("qid", "persona_id", "topic", "rule", "question", "answer")} for r in log_rows]}
        try:
            fu = await call_stage("discover", FOLLOW_SYSTEM, json.dumps(fctx, indent=1), run_id=run_id,
                                  product_id=product_id, order_id=order_id, note="follow-ups")
            fq = _fresh(_clean(fu.result.data, people), log_rows)[:min(left, 16)]
            log_rows += await _ask_all(w, run_id, order_id, fq, start=len(log_rows) + 1)
        except McpStopped:
            raise
        except Exception as e:
            if retryable(e):
                raise  # world outage: the order waits and starts again; no error stored as an answer
            log.warning("follow-up round failed: %s", e)
    try:
        log_rows += await _rule_gaps(w, run_id, order_id, people, log_rows, policy_text)
    except McpStopped:
        raise
    except Exception as e:
        if retryable(e):
            raise
        log.warning("rule-gap round failed: %s", e)
    return log_rows


RULE_RE = re.compile(r"\b([A-Z])(\d{1,2})\b")


def _rules_in(text: str) -> set[str]:
    return {f"{a}{n}" for a, n in RULE_RE.findall(text or "")}


TITLE_RE = re.compile(r"\b([A-Z]\d{1,2})\s+([A-Z][A-Za-z' -]{2,40}?)\.")
HINT_RE = re.compile(r"[Aa]sk me about ([^.?!]+)")


def _hint_topics(answer: str) -> list[str]:
    """Topics a person offers in a fallback answer: 'Ask me about approvals, limits, fees or repeat refunds'."""
    m = HINT_RE.search(answer or "")
    if not m:
        return []
    raw = re.split(r",|\bor\b|\band\b", re.sub(r"\band I'll.*$|\bI'll.*$", "", m.group(1)))
    out = []
    for t in raw:
        t = re.sub(r"^(our|the|your|a|an|any)\s+", "", t.strip(" .,"), flags=re.I)
        if 2 < len(t) < 40 and not re.search(r"specific|anything|one\b", t, re.I):
            out.append(t)
    return out


async def _rule_gaps(w, run_id, order_id, people, log_rows, policy_text) -> list[dict]:
    """People answer by TOPIC WORDS. Two general follow-ups: (1) each rule TITLE from the policy page whose rule no
    answer has stated yet ("How do we handle identification?"), asked to the person who states rules; (2) each topic
    a person offers in a fallback answer ("Ask me about approvals, limits, fees or repeat refunds"), asked to that
    person. Then each person once for anything not covered."""
    said = set()
    for r in log_rows:
        said |= _rules_in(r.get("answer", ""))
    ids = [p["id"] for p in people if p.get("id")]
    if not ids:
        return []
    owner_count = {pid: 0 for pid in ids}
    for r in log_rows:
        if r.get("persona_id") in owner_count:
            owner_count[r["persona_id"]] += len(_rules_in(r.get("answer", "")))
    owners = sorted(ids, key=lambda p: -owner_count[p])
    asked_q = {(r.get("persona_id"), (r.get("question") or "").lower()) for r in log_rows}
    qs = []
    titles = {}
    for rid, title in TITLE_RE.findall(policy_text or ""):
        titles.setdefault(rid, title.strip())
    for i, (rid, title) in enumerate(sorted(titles.items(), key=lambda kv: int(kv[0][1:]))):
        if rid in said:
            continue
        for pid in owners[:2]:
            qs.append({"persona_id": pid, "topic": title.lower(), "rule": rid,
                       "question": f"How do we handle {title.lower()}?"})
    for r in log_rows:
        for t in _hint_topics(r.get("answer", "")):
            q = {"persona_id": r["persona_id"], "topic": t.lower(), "rule": None, "question": f"How do {t.lower()} work here?"}
            if (q["persona_id"], q["question"].lower()) not in asked_q:
                asked_q.add((q["persona_id"], q["question"].lower()))
                qs.append(q)
    qs = _fresh(qs, log_rows)
    room = HARD_CAP - len(log_rows) - len(ids)
    rows: list[dict] = []
    start = len(log_rows) + 1
    if room > 0 and qs:
        rows += await _ask_all(w, run_id, order_id, qs[:room], start=start)
    for r in rows:
        said |= _rules_in(r.get("answer", ""))
    closing = [{"persona_id": pid, "topic": "anything else", "rule": None,
                "question": "Is there any rule, exception or edge case we have not covered yet?"} for pid in ids]
    if HARD_CAP - len(log_rows) - len(rows) >= len(closing):
        rows += await _ask_all(w, run_id, order_id, closing, start=start + len(rows))
    log.info("topic follow-ups: asked %d; rule titles still unstated %s", len(rows),
             sorted(r for r in titles if r not in said))
    return rows


def _clean(data, people) -> list[dict]:
    ids = {p["id"] for p in people}
    out = []
    for q in (data or {}).get("questions", []) if isinstance(data, dict) else []:
        pid = q.get("persona_id")
        text = (q.get("question") or "").strip()
        if pid in ids and text:
            out.append({"persona_id": pid, "topic": (q.get("topic") or "")[:60], "rule": q.get("rule"),
                        "question": text[:500]})
    return out


def _words(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9$]+", (t or "").lower()) if len(w) > 2}


def _fresh(qs: list[dict], log_rows: list[dict]) -> list[dict]:
    """Drop follow-ups that repeat an earlier question (word overlap), and anyone who keeps giving one stock answer."""
    by_person: dict[str, list[str]] = {}
    for r in log_rows:
        by_person.setdefault(r.get("persona_id"), []).append((r.get("answer") or "").strip().lower())
    stock = {p for p, ans in by_person.items() if len(ans) >= 3 and len(set(ans)) <= max(1, len(ans) // 4)}
    seen = [_words(r.get("question", "")) for r in log_rows]
    out = []
    for q in qs:
        if q.get("persona_id") in stock:
            continue
        w = _words(q["question"])
        if any(w and len(w & s) / max(1, len(w | s)) > 0.5 for s in seen):
            continue
        seen.append(w)
        out.append(q)
    return out


async def _ask_all(w, run_id: str, order_id: str, qs: list[dict], start: int) -> list[dict]:
    sem = asyncio.Semaphore(3)
    rows: list[dict | None] = [None] * len(qs)

    answers: dict[str, list[str]] = {}
    outage: list[Exception] = []

    async def one(i: int, q: dict) -> None:
        async with sem:
            if outage:
                return  # the world stopped answering: ask nothing more this pass
            got = answers.get(q["persona_id"], [])
            if len(got) >= 3 and len(set(got[-3:])) == 1:
                return  # this person keeps giving one stock answer: more questions add nothing
            qid = f"Q{start + i:02d}"
            try:
                ans = await w.factory.call_retry("ask_person", {"persona_id": q["persona_id"], "question": q["question"]})
            except McpStopped:
                raise
            except Exception as e:
                if retryable(e):
                    # A timeout or 5xx after every retry is an outage, not the person's answer. Record nothing:
                    # the order's outage loop waits and asks again, so the mold never reads an error as a rule.
                    outage.append(e)
                    return
                ans = {"error": str(e)}
            text = _answer_text(ans)
            store.execute("INSERT INTO conversations(run_id, order_id, persona_id, topic, question, answer, asked_ms)"
                          " VALUES (?,?,?,?,?,?,?)",
                          (run_id, order_id, q["persona_id"], f"{qid} {q['topic']} [{q.get('rule') or '-'}]",
                           q["question"], text, now_ms()))
            rows[i] = {"qid": qid, **q, "answer": text}
            answers.setdefault(q["persona_id"], []).append(text.strip().lower())

    await asyncio.gather(*(one(i, q) for i, q in enumerate(qs)))
    if outage:
        log.warning("interview: world not answering (%s); %d of %d asked before it stopped",
                    outage[0], sum(1 for r in rows if r), len(qs))
        raise outage[0]
    return [r for r in rows if r]


def _answer_text(ans) -> str:
    if isinstance(ans, dict):
        d = ans.get("data", ans)
        if isinstance(d, dict):
            for k in ("answer", "reply", "text", "message"):
                if isinstance(d.get(k), str):
                    return d[k]
        return json.dumps(d)[:3000]
    return str(ans)[:3000]
