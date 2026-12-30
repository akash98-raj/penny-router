"""Benchmark tasks with answers known by construction: each truth is computed from the data."""

import contextlib
import hashlib
import io
import itertools
import json
import math
import os
import random
import re
import secrets
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FENCE = re.compile(r"```(?:json)?[ \t]*\n(.*?)\n?```", re.DOTALL)
CODE = re.compile(r"```(?:python|py)?[ \t]*\n(.*?)```", re.DOTALL)
CODE_SECONDS = 10

NAMES = [
    "Ana", "Bruno", "Chen", "Dalia", "Emeka", "Farah", "Goran", "Hana", "Ivo", "Jun",
    "Kofi", "Lena", "Marek", "Nadia", "Omar", "Priya", "Quinn", "Rosa", "Sven", "Tara",
]  # fmt: skip
SITES = ["Harbor", "Riverside", "Hillcrest", "Station Road", "Northgate", "Orchard", "Quarry"]
GOODS = ["valve", "relay", "fuse", "gasket", "sensor", "bracket", "hose", "switch", "bearing"]
WORDS = [
    "amber", "birch", "coral", "delta", "ember", "flint", "grove", "heron", "iris", "jade",
    "kelp", "lotus", "maple", "nickel", "onyx", "pearl", "quartz", "reed", "slate", "topaz",
]  # fmt: skip


@dataclass(frozen=True)
class BenchTask:
    id: str
    family: str
    kind: str
    hard: bool
    prompt: str
    check: dict
    truth: Callable[[str], bool]
    reference: str


Made = tuple[str, dict, Callable[[str], bool], str]  # prompt, check, truth, reference


def _same(got: Any, want: Any) -> bool:
    """Equal JSON values: 30 matches 30.0, but not "30" or true."""
    if isinstance(want, bool) or isinstance(got, bool):
        return type(got) is type(want) and got == want
    if isinstance(want, int | float):
        return isinstance(got, int | float) and math.isclose(got, want, rel_tol=0, abs_tol=1e-9)
    if isinstance(want, list):
        return isinstance(got, list) and len(got) == len(want) and all(map(_same, got, want))
    if isinstance(want, dict):
        return (
            isinstance(got, dict)
            and got.keys() == want.keys()
            and all(_same(got[k], v) for k, v in want.items())
        )
    return type(got) is type(want) and got == want


def _unfence(text: str) -> str:
    text = text.strip()
    match = FENCE.fullmatch(text)
    return match[1].strip() if match else text


def _json_task(prompt: str, answer: dict) -> Made:
    def truth(text: str) -> bool:
        try:
            return _same(json.loads(_unfence(text)), answer)
        except ValueError:
            return False

    check = {"type": "json", "keys": list(answer)}
    return prompt, check, truth, json.dumps(answer)


def _money(cents: int) -> str:
    return f"{cents / 100:.2f}"


# 1 invoice_extract


def _invoice(rng: random.Random, hard: bool) -> Made:
    who = rng.choice(NAMES)
    site, other_site = rng.sample(SITES, 2)
    first = rng.randrange(1000, 9000)
    order, other, old = (f"{rng.choice('ABKM')}-{first + n}" for n in (0, 13, -27))
    goods = rng.sample(GOODS, 4 if hard else rng.randint(2, 3))
    lines = {g: [rng.randint(2, 9), 5 * rng.randint(30, 900)] for g in goods}

    def listing(items: dict[str, list[int]]) -> str:
        return "\n".join(f"- {q} x {g} at {_money(p)} each" for g, (q, p) in items.items())

    shipping = 5 * rng.randint(100, 500)
    percent, credit = 0, 0
    opening = f"Hi, {who} here. New order {order}, for our {site} site:\n{listing(lines)}"
    mails = [opening + f"\nShipping is quoted at {_money(shipping)}."]
    if not hard:
        if rng.random() < 0.5:
            percent = rng.choice([5, 10, 15, 20])
            mails.append(f"Supplier: we give {percent}% off the goods on {order}.")
        else:
            credit = 5 * rng.randint(20, 80)
            mails.append(f"Supplier: a credit of {_money(credit)} is applied to {order}.")
        mails.append(f"{who}: thanks. My older order {old} arrived fine.")
    else:
        a, b, c, d = goods
        extra = {g: [rng.randint(2, 9), 5 * rng.randint(30, 900)] for g in (a, b)}
        mails.append(f"{who}: also a separate order {other} for the {other_site} site:\n"
                     + listing(extra))  # fmt: skip
        new_a = lines[a][0] + rng.randint(1, 4)
        mails.append(f"{who}: change on {order}: make the {a} quantity {new_a}, not {lines[a][0]}.")
        lines[a][0] = new_a
        first_percent = rng.choice([15, 20])
        mails.append(f"Supplier: we can offer {first_percent}% off the goods on {order}.")
        tried = lines[b][0] + rng.randint(2, 5)
        mails.append(f"{who}: on {order}, raise the {b} quantity to {tried}.")
        lines[c][1] += 5 * rng.randint(5, 40)
        mails.append(f"Supplier: price correction for {order}: {c} is {_money(lines[c][1])} each.")
        mails.append(f"{who}: please cancel the {d} line on {order} completely.")
        del lines[d]
        mails.append(f"{who}: on {other}, change the {a} quantity to {rng.randint(10, 15)}.")
        percent = rng.choice([5, 10])
        mails.append(
            f"Supplier: apologies, the discount on {order} is {percent}%, not {first_percent}%."
        )
        mails.append(
            f"{who}: scrap my {b} quantity change on {order}; the original quantity stands."
        )
        mails.append(f"{who}: I might add 6 more {a} to {order}, but I have not decided. "
                     "Do not add them unless I confirm.")  # fmt: skip
        credit = 5 * rng.randint(20, 80)
        mails.append(
            f"Supplier: a credit of {_money(credit)} is applied to {order} for a late delivery. "
            f"A credit of {_money(credit + 250)} goes to your older order {old}."
        )

    subtotal = sum(q * p for q, p in lines.values())
    total = (subtotal * (100 - percent) + 50) // 100 - credit
    answer = {
        "order_id": order,
        "item_count": sum(q for q, _ in lines.values()),
        "total": total / 100,
    }
    thread = "\n\n".join(f"[Message {n}] {m}" for n, m in enumerate(mails, 1))
    prompt = (
        f"Read this email thread and extract the order for the {site} site.\n\n{thread}\n\n"
        "Rules:\n"
        "- Later messages override earlier ones. Only confirmed changes count.\n"
        "- item_count is the total number of units (sum of quantities) on the final order.\n"
        "- total: add quantity x unit price over the final order lines; then take off the "
        "percentage discount, if any, and round to 2 decimals (half up); then subtract any "
        "credit given to this order. Never include shipping. Credits do not change item_count.\n\n"
        'Return only JSON with exactly these keys: "order_id" (string), "item_count" (integer), '
        '"total" (number).'
    )
    return _json_task(prompt, answer)


# 2 log_find


def _log(rng: random.Random, hard: bool) -> Made:
    codes = ["E_TIMEOUT", "E_CONN", "E_AUTH", "E_DISK"]
    target = rng.choice(codes)
    service = rng.choice(["billing", "search", "upload", "export", "auth-proxy"])
    ids = [f"r-{n}" for n in rng.sample(range(1000, 9999), 14 if hard else 16)]
    start = rng.randrange(8, 20) * 3600

    def stamp(tick: int) -> str:
        t = start + tick
        return f"{t // 3600:02}:{t // 60 % 60:02}:{t % 60:02}"

    def other() -> str:
        return rng.choice([c for c in codes if c != target])

    if not hard:
        while True:
            results = [rng.choice([None, None, target, other()]) for _ in ids]
            if results.count(target) >= 2 and any(results):
                break
        rows, tick = [], 0
        for rid, code in zip(ids, results, strict=True):
            tick += rng.randint(1, 20)
            if rng.random() < 0.25:
                rows.append(f"{stamp(tick)} WARN  {service} {target} rate is above normal")
            status = f"ERROR {service} req={rid} failed code={code}"
            rows.append(f"{stamp(tick)} {status if code else f'INFO  {service} req={rid} ok'}")
        failed = [(rid, c) for rid, c in zip(ids, results, strict=True) if c]
        answer = {"first_failed": failed[0][0], "count": results.count(target)}
        ask = (
            "A request failed if it has an ERROR line. Report:\n"
            '- "first_failed": the request id on the first ERROR line in the log.\n'
            f'- "count": the number of ERROR lines with code={target}. WARN lines never count.'
        )
    else:
        while True:
            plans = {}
            for rid in ids:
                tries = [rng.choice([target, target, other()]) for _ in range(rng.randint(0, 2))]
                last = rng.choice([None, None, target, other()])
                if last and rng.random() < 0.5:
                    tries = [*tries, other()][-2:]
                plans[rid] = [*tries, last]
            queue = [rid for rid in ids for _ in plans[rid]]
            rng.shuffle(queue)
            done = dict.fromkeys(ids, 0)
            events = []
            for rid in queue:
                done[rid] += 1
                events.append((rid, done[rid], plans[rid][done[rid] - 1]))
            final = [(r, c) for r, n, c in events if c and n == len(plans[r])]
            hits = sum(c == target for _, c in final)
            early = [r for r, _, c in events if c]
            lines_with = sum(c == target for _, _, c in events)
            if final and hits >= 2 and early[0] != final[0][0] and lines_with > hits:
                break
        rows, tick = [], 0
        for rid, n, code in events:
            tick += rng.randint(1, 9)
            level, result = ("ERROR", f"fail code={code}") if code else ("INFO ", "ok")
            rows.append(f"{stamp(tick)} {level} {service} req={rid} attempt={n} result={result}")
        answer = {"first_failed": final[0][0], "count": hits}
        ask = (
            "Requests are retried, and their lines are interleaved. The log is complete: no "
            "further attempts happen. A request finally failed only if its highest-numbered "
            "attempt has result=fail; a failure followed by a later successful attempt does not "
            "count. Report:\n"
            '- "first_failed": among finally failed requests, the id of the one whose final '
            "failing line appears earliest in the log.\n"
            f'- "count": the number of finally failed requests whose final attempt has '
            f"code={target} (codes of earlier attempts are ignored)."
        )
    prompt = (
        "Here is a service log in time order.\n\n```\n" + "\n".join(rows) + "\n```\n\n" + ask
        + '\n\nReturn only JSON with exactly these keys: "first_failed" (string), '
        '"count" (integer).'
    )  # fmt: skip
    return _json_task(prompt, answer)


# 3 ticket_classify


def _ticket(rng: random.Random, hard: bool) -> Made:
    who, number = rng.choice(NAMES), rng.randrange(10000, 99999)
    tone = rng.choice(["This is URGENT!!", "No rush at all.", "Hope you are well.", "Help, ASAP!"])
    if not hard:
        down, charge, feature = (rng.random() < p for p in (0.3, 0.4, 0.4))
        labels = ["urgent", "billing", "feedback", "general"]
        label = "urgent" if down else "billing" if charge else "feedback" if feature else "general"
        facts = []
        if down:
            facts.append("The service is completely down for me right now.")
        if charge:
            facts.append("I have a question about a charge on my last invoice.")
        if feature:
            facts.append("I would also like to request a new feature: a dark theme.")
        if not facts:
            facts.append("How do I change the language of my profile?")
        rng.shuffle(facts)
        policy = (
            "1. The ticket reports the service is down: urgent\n"
            "2. It is about a charge or refund: billing\n"
            "3. It requests a new feature: feedback\n"
            "4. Anything else: general"
        )
    else:
        labels = ["security", "hold", "maintenance", "p1", "account_manager", "finance", "p2", "p3"]
        limit, money = rng.choice([10, 25, 50]), rng.choice([200, 500, 1000])
        plan = rng.choice(["Free", "Team", "Enterprise", "Enterprise"])
        security = rng.random() < 0.15
        suspended = rng.random() < 0.3
        users = rng.choice([0, 0, 1, limit - 1, limit, limit + 3])
        planned = users > 0 and rng.random() < 0.35
        amount = rng.choice([0, 0, money - 1, money, money + 1, money * 2])
        big = users >= limit or (users >= 1 and plan == "Enterprise")
        if security:
            label = "security"
        elif suspended and not (plan == "Enterprise" and users >= limit):
            label = "hold"
        elif big:
            label = "maintenance" if planned else "p1"
        elif amount > money:
            label = "account_manager" if plan == "Enterprise" else "finance"
        else:
            label = "p2" if users else "p3"
        facts = [
            f"We are on the {plan} plan.",
            "Our account is currently suspended for non-payment."
            if suspended
            else "Our account is active and fully paid up.",
        ]
        if security:
            facts.append("Someone we do not know logged in with one of our API keys.")
        if users:
            facts.append(f"The service is down for exactly {users} of our users.")
            facts.append(
                "This is happening inside the maintenance window you announced."
                if planned
                else "You had not announced any maintenance for this time."
            )
        else:
            facts.append("Nobody is experiencing an outage.")
        if amount:
            facts.append(f"We dispute a charge of ${amount} on our invoice.")
        rng.shuffle(facts)
        policy = (
            "1. The ticket reports a security problem (leaked password or key, or access by an "
            "unauthorised person): security\n"
            "2. The account is suspended for non-payment: hold. Exception: skip this rule if the "
            f"plan is Enterprise AND the outage affects at least {limit} users.\n"
            f'3. There is a "major outage" (at least {limit} users affected, or at least 1 user '
            "on the Enterprise plan): maintenance if it is inside an announced maintenance "
            "window, otherwise p1\n"
            f"4. A disputed charge of strictly more than ${money}: account_manager on the "
            "Enterprise plan, otherwise finance\n"
            "5. Any outage affecting at least 1 user: p2\n"
            "6. Anything else: p3"
        )
    prompt = (
        "Classify the support ticket using this policy. Check the rules in order; the first rule "
        "that applies decides. Tone and words like 'urgent' never matter.\n\n"
        f'{policy}\n\nTicket #{number} from {who}:\n"{tone} {" ".join(facts)}"\n\n'
        f"Answer with only the label, one of: {', '.join(labels)}"
    )

    def truth(text: str) -> bool:
        return _unfence(text).casefold() == label

    return prompt, {"type": "one_of", "texts": labels}, truth, label


# 4 schedule_reason

Clue = tuple[str, Callable[[dict[str, int]], bool]]


def _clues(who: list[str], slots: list[str], hard: bool) -> list[Clue]:
    out: list[Clue] = []
    for a, b in itertools.permutations(who, 2):
        out.append((f"{a} presents earlier than {b}.", lambda p, a=a, b=b: p[a] < p[b]))
        out.append((
            f"{a} presents in the slot immediately before {b}.",
            lambda p, a=a, b=b: p[b] - p[a] == 1,
        ))  # fmt: skip
    for a, b in itertools.combinations(who, 2):
        out.append((
            f"{a} and {b} are not in back-to-back slots.",
            lambda p, a=a, b=b: abs(p[a] - p[b]) != 1,
        ))  # fmt: skip
    for a, (i, s) in itertools.product(who, enumerate(slots)):
        out.append((f"{a} does not present at {s}.", lambda p, a=a, i=i: p[a] != i))
    if not hard:
        return out
    for a, b in itertools.combinations(who, 2):
        for k in (1, 2, 3):
            out.append((
                f"The number of presentations between {a} and {b} is exactly {k}.",
                lambda p, a=a, b=b, k=k: abs(p[a] - p[b]) == k + 1,
            ))  # fmt: skip
        for i, s in list(enumerate(slots))[1:]:
            out.append((
                f"Exactly one of {a} and {b} presents before {s}.",
                lambda p, a=a, b=b, i=i: (p[a] < i) != (p[b] < i),
            ))  # fmt: skip
    for a, b, c in itertools.permutations(who, 3):
        for i, s in enumerate(slots):
            out.append((
                f"If {a} presents earlier than {b}, then {c} presents at {s}.",
                lambda p, a=a, b=b, c=c, i=i: not p[a] < p[b] or p[c] == i,
            ))  # fmt: skip
    return out


def _schedule(rng: random.Random, hard: bool) -> Made:
    size = 6 if hard else 4
    who = rng.sample(NAMES, size)
    first = rng.choice([8, 9, 13])
    slots = [f"{first + n:02}:00" for n in range(size)]
    perms = [dict(zip(who, p, strict=True)) for p in itertools.permutations(range(size))]
    solution = rng.choice(perms)
    true = [c for c in _clues(who, slots, hard) if c[1](solution)]
    # draw the sentence pattern first, so the numerous conditional clues do not dominate
    shapes: dict[str, list[Clue]] = {}
    for clue in true:
        shape = re.sub(r"\b(?:" + "|".join(who) + r")\b|\d\d:00|\d", "_", clue[0])
        shapes.setdefault(shape, []).append(clue)
    chosen: list[Clue] = []
    left = perms
    while len(left) > 1:
        clue = rng.choice(shapes[rng.choice(list(shapes))])
        fewer = [p for p in left if clue[1](p)]
        if len(fewer) < len(left):
            chosen.append(clue)
            left = fewer
    for clue in list(chosen):  # drop clues that are not needed
        rest = [c for c in chosen if c is not clue]
        if sum(all(f(p) for _, f in rest) for p in perms) == 1:
            chosen = rest
    rng.shuffle(chosen)
    answer = {name: slots[solution[name]] for name in who}
    prompt = (
        f"{size} people ({', '.join(who)}) each give one presentation. The slots are "
        f"{', '.join(slots)}, one person per slot. Find the schedule.\n\n"
        + "\n".join(f"{n}. {text}" for n, (text, _) in enumerate(chosen, 1))
        + '\n\n"Earlier" and "before" mean a strictly earlier time. A statement "If X, then Y" '
        "is broken only when X is true and Y is false.\n\n"
        "Return only JSON mapping each name to its slot, written exactly as above, with exactly "
        f"these keys: {', '.join(who)}."
    )
    return _json_task(prompt, answer)


# 5 state_track


def _state(rng: random.Random, hard: bool) -> Made:
    boxes = ["A", "B", "C", "D"][: 4 if hard else 3]
    items = rng.sample(WORDS, 10 if hard else 7)
    state: dict[str, list[str]] = {b: [] for b in boxes}
    for n, item in enumerate(items):
        state[boxes[n % len(boxes)]].append(item)
    start = "\n".join(f"{b}: {', '.join(v)}" for b, v in state.items())

    def move(x: str, y: str) -> None:
        if state[x]:
            state[y].append(state[x].pop())

    def simple(kind: str) -> tuple[str, Callable[[], None]]:
        x, y = rng.sample(boxes, 2)

        def swap_tops() -> None:
            if state[x] and state[y]:
                state[x][-1], state[y][-1] = state[y][-1], state[x][-1]

        def swap_all() -> None:
            state[x], state[y] = state[y], state[x]

        def bottom() -> None:
            if state[x]:
                state[y].append(state[x].pop(0))

        def two() -> None:
            move(x, y)
            move(x, y)

        return {
            "move": (f"move the top item of {x} onto {y}", lambda: move(x, y)),
            "swap": (f"swap the top items of {x} and {y}", swap_tops),
            "reverse": (f"reverse the order of the items in {x}", lambda: state[x].reverse()),
            "all": (f"swap the entire contents of {x} and {y}", swap_all),
            "bottom": (f"take the bottom item of {x} and put it on top of {y}", bottom),
            "two": (f"move the top item of {x} onto {y}, then do that same move once more", two),
        }[kind]

    kinds = ["move", "move", "swap", "reverse"]
    if hard:
        kinds += ["all", "bottom", "two"]
    steps = []
    for n in range(16 if hard else 6):
        if hard and n % 4 == 2:
            x, y = rng.sample(boxes, 2)
            if rng.random() < 0.5:
                test = f"{x} currently holds more items than {y}"
                holds = len(state[x]) > len(state[y])
            else:
                # half the time ask about the item really on top
                item = state[x][-1] if state[x] and rng.random() < 0.5 else rng.choice(items)
                test = f"the top item of {x} is {item}"
                holds = bool(state[x]) and state[x][-1] == item
            yes, no = simple(rng.choice(kinds)), simple(rng.choice(kinds))
            steps.append(f"If {test}: {yes[0]}. Otherwise: {no[0]}.")
            (yes if holds else no)[1]()
        else:
            text, act = simple(rng.choice(kinds))
            steps.append(text[0].upper() + text[1:] + ".")
            act()
    prompt = (
        "Boxes hold stacks of items. Each list is written from bottom to top (the last item is "
        f"the top one).\n\n{start}\n\nCarry out these steps in order:\n"
        + "\n".join(f"{n}. {s}" for n, s in enumerate(steps, 1))
        + "\n\nAn action that needs an item from an empty box does nothing (a swap of top items "
        "does nothing if either box is empty). An empty box has no top item.\n\n"
        f"Return only JSON with exactly the keys {', '.join(boxes)}, each a list of item names "
        "from bottom to top ([] if empty)."
    )
    return _json_task(prompt, state)


# 6 table_query


def _leader(totals: dict[str, int], counts: dict[str, int]) -> str:
    return min(totals, key=lambda g: (-totals[g], -counts.get(g, 0), g))


def _table(rng: random.Random, hard: bool) -> Made:
    if not hard:
        groups = rng.sample(["North", "South", "East", "West"], 3)
        floor = 10 * rng.randint(10, 30)
        rows = []
        for n in range(12):
            status = rng.choice(["shipped", "shipped", "shipped", "cancelled", "pending"])
            amount = floor if n % 5 == 0 else 10 * rng.randint(5, 60)
            rows.append((groups[n % 3], status, amount))
        rows[0] = (groups[0], "shipped", floor)
        totals: dict[str, int] = {}
        for region, status, amount in rows:
            if status == "shipped" and amount >= floor:
                totals[region] = totals.get(region, 0) + amount
        best = _leader(totals, {})
        answer: dict[str, Any] = {"region": best, "total": totals[best]}
        table = "order,region,status,amount\n" + "\n".join(
            f"{100 + n},{r},{s},{a}" for n, (r, s, a) in enumerate(rows)
        )
        ask = (
            f"Take only rows with status shipped and amount of at least {floor} ({floor} itself "
            "counts). Add up amount per region and report the region with the highest total. If "
            "totals tie, take the alphabetically first region.\n\nReturn only JSON with exactly "
            'these keys: "region" (string), "total" (integer).'
        )
    else:
        groups = rng.sample(["Leeds", "Porto", "Turin", "Gdansk"], 3)
        grams_per = {"kg": 1000, "g": 1, "lb": 450}

        def shipment() -> tuple[str, str, str, str]:
            unit = rng.choice(["kg", "g", "lb"])
            weight = {
                "kg": f"{rng.randint(5, 90) / 10}",
                "g": f"{50 * rng.randint(4, 120)}",
                "lb": f"{rng.randint(2, 15)}",
            }[unit]
            if rng.random() < 0.15:
                weight = ""
            status = rng.choice(["ok", "ok", "ok", "ok", "void"])
            return rng.choice(groups), status, weight, unit

        def tally(rows: list[tuple[str, str, str, str]]) -> tuple[dict, dict]:
            totals: dict[str, int] = {}
            counts: dict[str, int] = {}
            for place, status, weight, unit in rows:
                if status == "ok" and weight:
                    totals[place] = totals.get(place, 0) + round(float(weight) * grams_per[unit])
                    counts[place] = counts.get(place, 0) + 1
            return totals, counts

        while True:
            rows = [shipment() for _ in range(18)]
            totals, counts = tally(rows)
            if len(totals) == 3 and len(set(totals.values())) == 3:
                break
        # one extra row makes the runner-up tie with the leader
        high, low = sorted(totals, key=lambda g: -totals[g])[:2]
        rows.insert(rng.randrange(len(rows)), (low, "ok", str(totals[high] - totals[low]), "g"))
        totals, counts = tally(rows)
        best = _leader(totals, counts)
        answer = {"warehouse": best, "total_kg": totals[best] / 1000, "rows": counts[best]}
        table = "shipment,warehouse,status,weight,unit\n" + "\n".join(
            f"{500 + n},{','.join(r)}" for n, r in enumerate(rows)
        )
        ask = (
            "Ignore rows with status void and rows whose weight is empty. Convert weights using "
            "1 kg = 1000 g and, for this task, 1 lb = 0.45 kg exactly. Add up the weight per "
            "warehouse and report the warehouse with the highest total. If totals are exactly "
            "equal, take the one with more counted rows; if still equal, the alphabetically "
            'first.\n\nReturn only JSON with exactly these keys: "warehouse" (string), '
            '"total_kg" (number, in kg, not rounded), "rows" (integer, that warehouse\'s number '
            "of counted rows)."
        )
    return _json_task(f"Here is a CSV table.\n\n```\n{table}\n```\n\n{ask}", answer)


# 7 code_write

# name, spec, reference source, argument tuples for the hidden tests, indexes of shown examples
Spec = tuple[str, str, str, list[tuple], list[int]]


def _shipping(rng: random.Random) -> Spec:
    low = 100 * rng.randint(3, 9)
    high = low + 100 * rng.randint(5, 30)
    a, per, extra = rng.randint(3, 6), rng.randint(2, 5), rng.randint(4, 9)
    b = a + rng.randint(2, 6)
    spec = (
        "shipping_cost(weight_g: int, express: bool) -> int\n"
        f"- If weight_g <= 0, raise ValueError.\n- Base price: {a} if weight_g <= {low}; {b} if "
        f"{low} < weight_g <= {high}.\n- Above {high}: {b}, plus {per} for every started block "
        f"of 500 g beyond {high} (so {high + 1} g has one block, {high + 500} g one block, "
        f"{high + 501} g two).\n- If express is true, double the price and then add {extra}."
    )
    code = f"""def shipping_cost(weight_g, express):
    if weight_g <= 0:
        raise ValueError("weight")
    if weight_g <= {low}:
        price = {a}
    elif weight_g <= {high}:
        price = {b}
    else:
        price = {b} + {per} * ((weight_g - {high} + 499) // 500)
    return price * 2 + {extra} if express else price
"""
    weights = [-5, 0, 1, low - 1, low, low + 1, high - 1, high, high + 1, high + 499]
    weights += [high + 500, high + 501, high + 1000, high + 1001, high + 7777]
    args = [(w, e) for w in weights for e in (False, True)]
    return "shipping_cost", spec, code, args, [8, 11, 20]


def _grade(rng: random.Random) -> Spec:
    passing = rng.randint(40, 55)
    merit = passing + rng.randint(10, 20)
    top = merit + rng.randint(10, 20)
    bonus = rng.randint(2, 6)
    spec = (
        "grade(score: int, attended: bool) -> str\n"
        "- If score is below 0 or above 100, raise ValueError (check the score as given).\n"
        f"- If attended is true, add {bonus} to the score, capped at 100.\n"
        f'- Then return "A" if the result is at least {top}, else "B" if at least {merit}, else '
        f'"C" if at least {passing}, else "F".'
    )
    code = f"""def grade(score, attended):
    if score < 0 or score > 100:
        raise ValueError("score")
    if attended:
        score = min(score + {bonus}, 100)
    if score >= {top}:
        return "A"
    if score >= {merit}:
        return "B"
    if score >= {passing}:
        return "C"
    return "F"
"""
    scores = [-1, 0, 100, 101]
    for t in (passing, merit, top):
        scores += [t - bonus - 1, t - bonus, t - 1, t, t + 1]
    args = [(s, f) for s in scores for f in (False, True)]
    return "grade", spec, code, args, [2, 14, 27]


def _runs(rng: random.Random) -> Spec:
    cap = rng.randint(3, 7)
    sep = rng.choice(["|", ";", "/", "."])
    spec = (
        "encode_runs(text: str) -> str\n"
        "- Split text into runs of the same consecutive character (case matters; spaces are "
        f"ordinary characters).\n- A run longer than {cap} is split into pieces of {cap} from "
        "the left, with the remainder last.\n- Write each piece as its length followed by the "
        f'character, including length 1, and join the pieces with "{sep}".\n'
        "- The empty string gives the empty string."
    )
    code = f"""def encode_runs(text):
    pieces = []
    i = 0
    while i < len(text):
        n = 1
        while n < {cap} and i + n < len(text) and text[i + n] == text[i]:
            n += 1
        pieces.append(f"{{n}}{{text[i]}}")
        i += n
    return "{sep}".join(pieces)
"""
    texts = ["", "a", "ab", "aA", "  x", "1112", "abab"]
    texts += ["z" * n for n in (cap - 1, cap, cap + 1, 2 * cap, 2 * cap + 1, 31)]
    texts += ["q" * (cap + 2) + "r" + "q" * 2]
    return "encode_runs", spec, code, [(t,) for t in texts], [2, 3, 9]


def _merge(rng: random.Random) -> Spec:
    gap = rng.randint(1, 4)
    spec = (
        "merge_spans(spans: list[tuple[int, int]]) -> list[tuple[int, int]]\n"
        "- Each span is (start, end). If any span has start > end, raise ValueError.\n"
        "- Spans with start == end are empty: discard them first.\n"
        f"- Two spans are merged when the later start minus the earlier end is at most {gap} "
        "(this includes overlapping, touching and nested spans); merging repeats as long as it "
        "applies, and a merged span runs from the smallest start to the largest end.\n"
        "- Return a list of tuples sorted by start. The input may be unsorted and must not be "
        "modified."
    )
    code = f"""def merge_spans(spans):
    if any(a > b for a, b in spans):
        raise ValueError("span")
    out = []
    for a, b in sorted(s for s in spans if s[0] != s[1]):
        if out and a - out[-1][1] <= {gap}:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out
"""
    args = [
        ([],),
        ([(1, 1)],),
        ([(5, 2)],),
        ([(0, 4), (9, 3)],),
        ([(0, 5), (5 + gap, 20)],),
        ([(0, 5), (6 + gap, 20)],),
        ([(30, 40), (0, 2)],),
        ([(0, 50), (3, 4), (20, 22)],),
        ([(-9, -5), (-5 + gap, 0)],),
        ([(0, 2), (10, 10), (20, 25)],),
        ([(0, 2), (2 + gap, 2 + gap), (3 + 2 * gap, 30)],),
        ([(8, 9), (0, 3), (3 + gap, 8 - gap)] if 8 - 2 * gap > 3 else [(8, 9), (0, 3)],),
    ]
    for _ in range(25):
        spans = []
        for _ in range(rng.randint(2, 6)):
            a = rng.randint(-20, 60)
            spans.append((a, a + rng.randint(0, 8)))
        args.append((spans,))
    return "merge_spans", spec, code, args, [4, 5, 6]


def _ledger(rng: random.Random) -> Spec:
    limit, fee = 10 * rng.randint(2, 9), rng.randint(2, 9)
    spec = (
        "run_account(ops: list[tuple[str, int]]) -> tuple[int, list[int]]\n"
        '- The balance starts at 0. Each op is (kind, amount); kind is "in" or "out".\n'
        "- If any amount is <= 0 or any kind is something else, raise ValueError, even if the "
        "bad op comes late in the list.\n"
        '- "in" adds the amount.\n- "out" subtracts the amount. If that leaves the balance '
        f"below 0, a fee of {fee} is also subtracted. If the balance after amount and fee would "
        f"be below -{limit}, the op is rejected and the balance does not change at all "
        f"(exactly -{limit} is allowed).\n"
        "- The fee applies to every accepted out op that ends below 0.\n"
        "- Return (final balance, list of 0-based indexes of rejected ops)."
    )
    code = f"""def run_account(ops):
    if any(k not in ("in", "out") or n <= 0 for k, n in ops):
        raise ValueError("op")
    balance, rejected = 0, []
    for i, (kind, amount) in enumerate(ops):
        if kind == "in":
            balance += amount
            continue
        after = balance - amount
        if after < 0:
            after -= {fee}
        if after < -{limit}:
            rejected.append(i)
        else:
            balance = after
    return balance, rejected
"""
    args: list[tuple] = [
        ([],),
        ([("in", 5), ("out", 5)],),
        ([("out", limit - fee)],),
        ([("out", limit - fee + 1)],),
        ([("in", 10), ("out", 11), ("out", 1)],),
        ([("out", limit * 2), ("in", 1), ("out", 1)],),
        ([("in", 0)],),
        ([("out", -3)],),
        ([("in", 4), ("move", 2)],),
    ]
    for _ in range(25):
        ops = [
            (rng.choice(["in", "out", "out"]), rng.randint(1, limit))
            for _ in range(rng.randint(2, 8))
        ]
        args.append((ops,))
    return "run_account", spec, code, args, [1, 2, 3]


def _ranking(rng: random.Random) -> Spec:
    minimum = rng.randint(3, 4)
    stop = sorted(rng.sample(["the", "and", "for", "with", "that", "from"], 3))
    listed = ", ".join(f'"{w}"' for w in stop)
    spec = (
        "top_words(text: str, k: int) -> list[tuple[str, int]]\n"
        "- If k < 0, raise ValueError.\n- A word is a maximal run of the letters a-z or A-Z; "
        "every other character (digits, apostrophes, hyphens, underscores) separates words.\n"
        f"- Lowercase all words, then drop words shorter than {minimum} letters and the words "
        f"{listed}.\n- Return the k most frequent remaining words as (word, count) tuples, "
        "highest count first, equal counts in alphabetical order. If there are fewer than k, "
        "return all of them."
    )
    code = f"""import re

def top_words(text, k):
    if k < 0:
        raise ValueError("k")
    counts = {{}}
    for word in re.findall("[a-zA-Z]+", text):
        word = word.lower()
        if len(word) >= {minimum} and word not in {tuple(stop)!r}:
            counts[word] = counts.get(word, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:k]
"""
    pool = [*rng.sample(WORDS, 5), *stop, "an", "ox", "cat", "Cat", "CAT"]
    args: list[tuple] = [
        ("", 3),
        ("zeta beta zeta beta alpha", 2),
        ("Echo echo ECHO", 0),
        ("Echo echo ECHO", 9),
        ("x", -1),
        (f"{stop[0]} {stop[1].title()} {stop[2].upper()} kite", 5),
        ("don't re-use snake_case abc123def", 10),
        ("ab abc abcd abcde", 10),
    ]
    for _ in range(20):
        words = [rng.choice(pool) for _ in range(rng.randint(4, 20))]
        args.append((rng.choice([" ", ", ", " - ", "1"]).join(words), rng.randint(1, 5)))
    return "top_words", spec, code, args, [1, 2, 3]


EASY_SPECS = [_shipping, _grade, _runs]
HARD_SPECS = [_merge, _ledger, _ranking]

HARNESS = """
import copy as _copy

def _outcome(args):
    given = _copy.deepcopy(args)
    try:
        result = {name}(*given)
    except ValueError:
        return ("error", "ValueError")
    assert given == args, "the input was modified"
    return ("ok", result)

for _args, _want in {cases}:
    _got = _outcome(_args)
    assert _got == _want, (_args, _got, _want)
"""


def _run_code(code: str, tests: str) -> bool:
    """Run in a separate process. This limits accidents; it is not a sandbox."""
    done = secrets.token_hex(8)
    env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "TEMP", "TMP")}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        script = Path(folder, "answer.py")
        script.write_text(f"{code}\n\n{tests}\n\nprint('{done}')\n", encoding="utf-8")
        try:
            result = subprocess.run(
                [sys.executable, "-I", str(script)], cwd=folder, env=env,
                stdin=subprocess.DEVNULL, capture_output=True, timeout=CODE_SECONDS,
            )  # fmt: skip
        except subprocess.TimeoutExpired:
            return False
    return result.returncode == 0 and done in result.stdout.decode(errors="replace")


def _code(rng: random.Random, hard: bool, index: int) -> Made:
    specs = HARD_SPECS if hard else EASY_SPECS
    name, spec, source, args, shown = specs[index // 2 % len(specs)](rng)
    space: dict[str, Any] = {}
    exec(source, space)
    cases = []
    for given in args:
        try:
            cases.append((given, ("ok", space[name](*given))))
        except ValueError:
            cases.append((given, ("error", "ValueError")))
    examples = "\n".join(
        f"assert {name}({', '.join(map(repr, cases[n][0]))}) == {cases[n][1][1]!r}"
        for n in shown
        if cases[n][1][0] == "ok"
    )
    hidden = HARNESS.format(name=name, cases=repr(cases))
    prompt = (
        f"Write this Python function, using only the standard library.\n\n{spec}\n\n"
        f"Arguments always have the stated types. Examples:\n{examples}\n\n"
        "Answer with exactly one ```python code block."
    )

    def truth(text: str) -> bool:
        blocks = CODE.findall(text)
        return len(blocks) == 1 and _run_code(blocks[0], hidden)

    return prompt, {"type": "python", "tests": examples}, truth, f"```python\n{source}```"


# 8 code_trace


def _trace_easy(rng: random.Random, index: int) -> str:
    a, b, c = rng.randint(2, 9), rng.randint(20, 40), rng.randint(2, 4)
    word = "".join(rng.sample(WORDS, 2))
    nums = rng.sample(range(10, 99), 6)
    return [
        f"total = 0\nfor n in range({a}, {b}, {c}):\n    if n % 2 == 0:\n        total += n\n"
        "    else:\n        total -= 1\nprint(total)",
        f'word = "{word}"\nprint(word[1:{a}] + word[-{c}:] + word[::{c}])',
        f"values = {nums}\nvalues.sort()\nvalues.append({a})\nvalues.reverse()\n"
        f"print(values[:{c}], sum(values[{c}:]))",
    ][index // 2 % 3]


def _trace_hard(rng: random.Random) -> str:
    def alias() -> str:
        x, y, z = rng.sample(range(2, 30), 3)
        return (
            f"a = [{x}, {y}]\nb = a\nc = a[:]\nb.append({z})\nc[0] += {y}\n"
            "a = a + [c[0]]\nb[1] -= 1"
        ), "a, b, c"

    def nested() -> str:
        x, y = rng.sample(range(2, 30), 2)
        return (
            f"grid = [[{x}]] * 3\ncopy = list(grid)\ngrid[0].append({y})\n"
            f"grid[1] = [{y}]\ncopy[2] += [{x + y}]"
        ), "grid, copy"

    def closure() -> str:
        k, step = rng.randint(2, 9), rng.randint(2, 5)
        return (
            f"funcs = [lambda v: v * i + {k} for i in range({step})]\n"
            f"fixed = [lambda v, i=i: v * i + {k} for i in range({step})]\n"
            f"late = funcs[0]({k})\nearly = fixed[1]({step})"
        ), "late, early"

    def division() -> str:
        x, d = rng.randint(20, 90), rng.choice([3, 4, 6, 7])
        x += x % d == 0
        return (
            f"q = -{x} // {d}\nr = -{x} % {d}\ns = {x} // -{d}\nt = int(-{x} / {d})",
            "q, r, s, t",
        )

    def slicing() -> str:
        nums = rng.sample(range(1, 60), 8)
        i = rng.randint(1, 3)
        return (
            f"data = {nums}\ndata[{i}:{i + 3}] = data[-2:]\npart = data[-2:{i - 1}:-2]"
        ), "data, part"

    def default() -> str:
        x, y, z = rng.sample(range(2, 30), 3)
        return (
            "def add(v, seen=[]):\n    seen.append(v)\n    return seen\n\n"
            f"first = add({x})\nother = add({y}, [])\nsecond = add({z})"
        ), "first, other, second"

    parts = [p() for p in rng.sample([alias, nested, closure, division, slicing, default], 3)]
    names = ", ".join(n for _, n in parts)
    return "\n".join(code for code, _ in parts) + f"\nprint({names})"


def _trace(rng: random.Random, hard: bool, index: int) -> Made:
    program = _trace_hard(rng) if hard else _trace_easy(rng, index)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        exec(program, {})
    prompt = (
        f"What does this Python 3.12 program print?\n\n```python\n{program}\n```\n\n"
        'Return only JSON with exactly the key "output": a string holding the printed line '
        "exactly as Python shows it (same spaces, commas and brackets), without the newline."
    )
    return _json_task(prompt, {"output": out.getvalue().rstrip("\n")})


Maker = Callable[[random.Random, bool, int], Made]


def _plain(make: Callable[[random.Random, bool], Made]) -> Maker:
    return lambda rng, hard, _: make(rng, hard)


FAMILIES: dict[str, tuple[str, Maker]] = {
    "invoice_extract": ("extract", _plain(_invoice)),
    "log_find": ("find", _plain(_log)),
    "ticket_classify": ("classify", _plain(_ticket)),
    "schedule_reason": ("reason", _plain(_schedule)),
    "state_track": ("reason", _plain(_state)),
    "table_query": ("extract", _plain(_table)),
    "code_write": ("write_code", _code),
    "code_trace": ("review", _trace),
}


def version() -> str:
    """Fingerprint of the app and of the benchmark, stored with every result."""
    digest = hashlib.sha256()
    here = Path(__file__).parent
    bench = [here / f"{name}.py" for name in ("tasks", "hard", "jobs", "live", "longchat")]
    for f in [*sorted((here.parent / "src").rglob("*.py")), *bench]:
        digest.update(f.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:12]


# Tuning, development checks, two earlier full runs, and the run of the released version.
SPLITS = ("dev", "test", "final", "confirm", "release")


def generate(split: str, per_family: int) -> list[BenchTask]:
    """The same split and size always give the same tasks; odd indexes are the hard variants."""
    if split not in SPLITS:
        raise ValueError(f"split must be one of {SPLITS}, not {split!r}")
    tasks = []
    for family, (kind, make) in FAMILIES.items():
        for i in range(per_family):
            hard = i % 2 == 1
            made = make(random.Random(f"{split}:{family}:{i}"), hard, i)
            tasks.append(BenchTask(f"{split}-{family}-{i}", family, kind, hard, *made))
    return tasks
