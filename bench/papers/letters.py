"""Letters and e-mail threads that change a supplier contract, with the facts known in advance."""

import random
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

BUYER = "Halvorsen Foods"
_SLOT = "\x00"  # where the practical notes go
_ORDER = ("fee", "notice_days", "end", "renews", "cap")
_MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]
_ONES = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
_TENS = ["-", "-", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_BUYER_PEOPLE = ["Ingrid Solberg", "Marius Dahl", "Kari Nygaard", "Henrik Aas"]
_SUPPLIER_PEOPLE = ["Tomas Berg", "Elena Marin", "Peter Lindqvist", "Anna Kowalski"]
_SUBJECTS = [
    "Contract {no}: change of terms",
    "{no} - amendment",
    "Updated terms for contract {no}",
    "Agreement {no}, revised wording",
    "{supplier} / Halvorsen Foods: contract {no}",
    "Follow-up on contract {no}",
]
_NOTES = [
    "Please keep quoting the purchase order number on every invoice, as this lets our accounts "
    "team match documents without having to come back with questions.",
    "Day-to-day contact stays with the same people on both sides. Operational questions about "
    "orders, access to our sites or delivery windows should go to them as usual.",
    "Our receiving dock will be partly closed for floor repairs next month. Drivers should "
    "report at the gatehouse, where they will be directed to the temporary unloading bay.",
    "We would also like to thank your team for the quick help during the stock count. It made "
    "a real difference, and our warehouse staff asked us to pass this on.",
    "Separately, our quality group plans a routine site visit later in the season. A proposed "
    "agenda will be sent in good time so that the right people can attend.",
    "If any address or bank detail on either side has changed recently, please let the other "
    "side know through the usual verified channel and not by ordinary e-mail alone.",
    "The list of approved subcontractors is being tidied up. No action is needed today, but we "
    "may ask you to check the spelling of company names in our register.",
    "For the avoidance of confusion, please use the contract reference in the subject line of "
    "future correspondence, so that it reaches the correct file on our side.",
]


@dataclass
class _Doc:
    rng: random.Random
    no: str
    supplier: str
    day: date
    changes: dict[str, Any]
    old: dict[str, Any]
    agreed: bool
    subject: str
    ours: str
    theirs: str


def _words(n: int) -> str:
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + (f"-{_ONES[n % 10]}" if n % 10 else "")
    rest = f" and {_words(n % 100)}" if n % 100 else ""
    return f"{_ONES[n // 100]} hundred{rest}"


def _date(rng: random.Random, d: date) -> str:
    month = _MONTHS[d.month - 1]
    return rng.choice([f"{d.day} {month} {d.year}", f"{month} {d.day}, {d.year}", d.isoformat()])


def _money(rng: random.Random, n: int) -> str:
    return rng.choice([f"EUR {n:,}", f"{n:,} euros", f"EUR {n:,}"])


def _fee(rng: random.Random, n: int) -> str:
    part, periods = rng.choice(
        [
            (1, ["per year", "a year", "per annum"]),
            (12, ["per month", "a month", "for each calendar month"]),
            (4, ["per quarter", "a quarter", "for each calendar quarter"]),
        ]
    )
    return f"{_money(rng, n // part)} {rng.choice(periods)}"


def _days(rng: random.Random, n: int) -> str:
    forms = [f"{n} days", f"{n} calendar days"]
    if n < 1000:
        forms += [f"{_words(n)} days", f"{_words(n)} ({n}) days"]
    return rng.choice(forms)


def _sentence(doc: _Doc, key: str, value: Any, old: Any = None) -> str:
    """One change in words; the earlier value follows in brackets when given."""
    rng, sup = doc.rng, doc.supplier
    if key == "fee":
        v = _fee(rng, value)
        options = [
            f"The fee under the contract will be {v}",
            f"{BUYER} will pay {sup} {v} for the services",
            f"The price for the services changes to {v}",
            f"The remuneration of {sup} is set at {v}",
            f"{sup} will invoice {v} for the services",
        ]
        before = f"{_money(rng, old)} per year" if old is not None else ""
    elif key == "notice_days":
        v = _days(rng, value)
        options = [
            f"Any notice of termination must be given at least {v} before the term ends",
            f"The notice period becomes {v}, counted back from the last day of the term",
            f"Notice has to reach the other party no later than {v} before the end of the term",
            f"The period of notice before the end of the term will be {v}",
            f"A party giving notice must do so {v} or more ahead of the end of the term",
        ]
        before = _days(rng, old) if old is not None else ""
    elif key == "end":
        v = _date(rng, value)
        options = [
            f"The last day of the current term will be {v}",
            f"The current term will run up to and including {v}",
            f"The current term will expire at the close of {v}",
            f"The end of the current term is moved to {v}",
            f"{v} will be the final day of the current term",
        ]
        before = _date(rng, old) if old is not None else ""
    elif key == "renews":
        options = [
            "At the end of the term the contract will continue automatically for a further year",
            "Unless ended by notice, the contract will roll over for another twelve months "
            "when the term expires",
            "A further one-year period will follow the current term without any new signature",
            "The contract will extend itself by one year at the end of the term unless notice "
            "is given",
            "When the term runs out, an additional year will begin on its own",
        ]
        if not value:
            options = [
                "The contract will not continue automatically after the term; it simply expires",
                "There will be no automatic renewal for a further year",
                "When the term runs out, the contract ends, and any further year needs a new "
                "written agreement",
                "The automatic one-year extension will no longer apply",
                "No further year will follow by itself once the term has expired",
            ]
        before = ""
        if old is not None and old != value:
            before = "it renewed automatically" if old else "it did not renew automatically"
    else:
        v = _money(rng, value)
        options = [
            f"The total liability of {sup} per contract year will not exceed {v}",
            f"{sup} will be liable for at most {v} in total in any one contract year",
            f"The ceiling on the aggregate liability of {sup} per contract year will be {v}",
            f"For each contract year, all claims against {sup} are limited to a combined {v}",
            f"The maximum total liability of {sup} for a contract year is set at {v}",
        ]
        before = _money(rng, old) if old is not None else ""
    text = rng.choice(options)
    if before:
        text += rng.choice([" (until now: {})", " (the position up to now: {})"]).format(before)
    return text + "."


def _terms(doc: _Doc, style: str = "{}. ") -> str:
    lines = []
    for i, key in enumerate((k for k in _ORDER if k in doc.changes), 1):
        old = doc.old.get(key) if doc.rng.random() < 0.6 else None
        if old == doc.changes[key]:
            old = None
        lines.append(style.format(i) + _sentence(doc, key, doc.changes[key], old))
    return "\n".join(lines)


def _earlier(doc: _Doc) -> str:
    """A first suggestion, with different numbers from the final ones."""
    lines = []
    for key in (k for k in _ORDER if k in doc.changes and k != "renews"):
        new, old = doc.changes[key], doc.old.get(key)
        step = {"fee": 2400, "notice_days": 15, "end": timedelta(days=92), "cap": 50000}[key]
        alt = new + step
        while alt == old:
            alt += step
        lines.append("- " + _sentence(doc, key, alt))
    return "\n".join(lines) or "- We would like to look again at how the contract continues."


def _sign(doc: _Doc, party: str, person: str, signed: bool) -> str:
    if signed:
        return (
            f"For {party}:\nSigned: /s/ {person}\nName: {person}\nDate: {_date(doc.rng, doc.day)}"
        )
    return f"For {party}:\nSigned: ______________\nName: {person}\nDate: ______________"


def _sides(doc: _Doc) -> tuple[tuple[str, str], tuple[str, str]]:
    """(first mover, other side), each as (company, person), in random order."""
    pair = [(BUYER, doc.ours), (doc.supplier, doc.theirs)]
    doc.rng.shuffle(pair)
    return pair[0], pair[1]


def _amendment(doc: _Doc) -> str:
    rng = doc.rng
    (a, ap), (b, bp) = _sides(doc)
    draft = not doc.agreed and rng.random() < 0.35
    if doc.agreed:
        cover = rng.choice(
            [
                f"Cover note from {ap}: here is the completed copy for your records.",
                f"Cover note from {ap}: both signature blocks are filled in; please file this.",
                f"Cover note from {bp}: I have added our signature, which was the last one "
                "missing.",
            ]
        )
    elif draft:
        cover = (
            f"Cover note from {ap}: this is a draft for discussion. Neither side has signed it, "
            "and nothing changes unless both of us later do."
        )
    else:
        cover = rng.choice(
            [
                f"Cover note from {ap}: we have signed our part and now leave the decision to "
                f"{b}. Until your signature is added, the present wording applies.",
                f"Cover note from {ap}: attached with our signature only. Please tell us whether "
                f"{b} is willing to sign; we have received nothing from you so far.",
                f"Cover note from {bp} of {b}: the text reached us with your signature. We have "
                "not signed it and will come back to you after our internal review.",
            ]
        )
    return "\n\n".join(
        [
            cover,
            f"AMENDMENT TO CONTRACT {doc.no}\nbetween {BUYER} and {doc.supplier}\n"
            f"Subject: {doc.subject}\nDated: {_date(rng, doc.day)}",
            f"1. Background. The parties have a supply relationship under contract {doc.no}. "
            "This document sets out a change to it and takes effect on the date on which both "
            "parties have signed it.",
            "2. Changes.\n" + _terms(doc, "2.{} "),
            f"3. Other provisions. All other terms of contract {doc.no} remain unchanged.",
            "4. Practical matters (not part of the change).\n" + _SLOT,
            _sign(doc, a, ap, not draft),
            _sign(doc, b, bp, doc.agreed),
        ]
    )


def _side_letter(doc: _Doc) -> str:
    rng = doc.rng
    (a, ap), (b, bp) = _sides(doc)
    parts = [
        f"{a}\n{_date(rng, doc.day)}\n\nTo: {bp}, {b}\nSubject: {doc.subject}",
        f"Dear {bp.split()[0]},",
        f"This side letter concerns contract {doc.no} between {BUYER} and {doc.supplier}. "
        "Following our recent conversations, we set out the following wording:",
        _terms(doc),
        "All other terms of the contract stay as they are.",
        _SLOT,
        "If this is acceptable, please countersign below. The wording binds neither side before "
        "both signatures are on it.",
        f"Yours sincerely,\n\n{_sign(doc, a, ap, True)}",
        "ACCEPTANCE\nWe accept the wording above.\n" + _sign(doc, b, bp, doc.agreed),
    ]
    if not doc.agreed:
        parts.append(
            rng.choice(
                [
                    f"File note added by {ap}: the countersigned copy has not come back. {bp} "
                    "wrote only that the letter had arrived.",
                    f"Reply from {bp}, same day: thank you for the letter. We cannot accept this "
                    "and will not countersign it.",
                    f"Reply from {bp}, same day: we have read it, but we have not signed. We will "
                    "come back to you once our management has discussed it.",
                ]
            )
        )
    return "\n\n".join(parts)


def _quote(text: str, depth: int) -> str:
    return "\n".join((">" * depth + " " + line).rstrip() for line in text.split("\n"))


def _thread(doc: _Doc) -> str:
    rng = doc.rng
    (a, ap), (b, bp) = _sides(doc)
    d1, d2 = doc.day - timedelta(days=9), doc.day - timedelta(days=4)

    def head(who: str, company: str, when: date, re: str = "Re: ") -> str:
        return f"From: {who} ({company})\nDate: {_date(rng, when)}\nSubject: {re}{doc.subject}"

    first = (
        f"{head(ap, a, d1, '')}\n\nHello {bp.split()[0]},\nas a starting point for contract "
        f"{doc.no}, here is what we have in mind. It is only a suggestion for now.\n"
        f"{_earlier(doc)}\nEverything else would stay as it is."
    )
    second = (
        f"{head(bp, b, d2)}\n\nHello {ap.split()[0]},\nwe cannot go along with your suggestion "
        f"as it stands. Our counter-proposal, which replaces it in full, is this:\n{_terms(doc)}\n"
        "All other terms would remain unchanged."
    )
    if doc.agreed:
        third = f"{head(ap, a, doc.day)}\n\n" + rng.choice(
            [
                f"That works. On behalf of {a} I confirm your counter-proposal of "
                f"{_date(rng, d2)} in writing, exactly as worded.",
                f"{a} accepts your latest wording without any amendment. Please treat this "
                "e-mail as our written confirmation.",
                f"Good, let us do it your way. {a} hereby confirms the points in your last "
                "message.",
            ]
        )
        last = f"{head(bp, b, doc.day)}\n\n" + rng.choice(
            [
                f"Thank you. {b} likewise confirms the same points in writing, so this is "
                "settled between us as of today.",
                f"Received with pleasure. For {b}: confirmed, on the wording in my message of "
                f"{_date(rng, d2)}. All other terms stay unchanged.",
                f"Excellent. This is also the written confirmation of {b}; our first "
                "exchange is superseded and everything else stays as before.",
            ]
        )
    else:
        third = f"{head(ap, a, doc.day - timedelta(days=1))}\n\n" + rng.choice(
            [
                f"Thanks. Speaking for myself this looks workable, but {a} has not approved "
                "it, so please do not take this as a confirmation.",
                "Thank you for this. I have passed it to our management; we will come back to you.",
                "Noted with thanks. We need to study the figures before we can say yes or no.",
            ]
        )
        last = f"{head(bp, b, doc.day)}\n\n" + rng.choice(
            [
                "Understood. We will wait for your decision; until both sides have confirmed, "
                "the contract stays exactly as it is.",
                "All right. I will hold the file open. Nothing is changed for the time being.",
                "Fine, take the time you need. Meanwhile we both carry on under the present "
                "wording.",
            ]
        )
        if rng.random() < 0.4:
            third = ""
            last = f"{head(ap, a, doc.day)}\n\nWe have considered your counter-proposal. "
            last += rng.choice(
                [
                    "Unfortunately we cannot accept this.",
                    "Our management has turned it down, so we will not confirm it.",
                    "We are not able to agree to it and prefer to leave the contract as is.",
                ]
            )
    earlier = [m for m in (third, second, first) if m]
    quoted = "\n>\n".join(_quote(m, i) for i, m in enumerate(earlier, 1))
    return f"{last}\n\n{_SLOT}\n\nRegards\n\n--- Earlier messages ---\n{quoted}"


def _minutes(doc: _Doc) -> str:
    rng = doc.rng
    (a, ap), (b, bp) = _sides(doc)
    met = doc.day - timedelta(days=rng.randint(2, 6))
    today = _date(rng, doc.day)

    def confirm(company: str, person: str) -> str:
        return f'{company}: "I confirm this note in writing." {person}, {today}'

    if doc.agreed:
        status = confirm(a, ap) + "\n" + confirm(b, bp)
    else:
        status = (
            confirm(a, ap)
            + "\n"
            + f"{b}: "
            + rng.choice(
                [
                    f"(no reply from {bp} as of {today})",
                    f'"We will come back to you; I cannot confirm the note yet." {bp}, {today}',
                    f'"We cannot accept this. Item B is not agreed on our side." {bp}, {today}',
                ]
            )
        )
    return "\n\n".join(
        [
            f"MEETING NOTE - {doc.subject}\nCirculated: {today}\nMeeting held: {_date(rng, met)}\n"
            f"Present: {doc.ours} ({BUYER}), {doc.theirs} ({doc.supplier})",
            f"A. Purpose. The meeting reviewed the running of contract {doc.no}. The note was "
            f"written by {ap} and records what was discussed; it changes nothing unless both "
            "companies confirm it in writing.",
            "B. Wording discussed for the contract:\n" + _terms(doc),
            "All other terms of the contract stay unchanged.",
            "C. Other items.\n" + _SLOT,
            "D. Written confirmations\n" + status,
        ]
    )


def _exchange(doc: _Doc) -> str:
    rng = doc.rng
    (a, ap), (b, bp) = _sides(doc)
    sent = doc.day - timedelta(days=rng.randint(5, 14))
    first = (
        f"LETTER 1\nFrom: {ap}, {a}\nTo: {bp}, {b}\nDate: {_date(rng, sent)}\n"
        f"Subject: {doc.subject}\n\nDear {bp.split()[0]},\n{a} puts forward the following "
        f"change to contract {doc.no}:\n{_terms(doc)}\nAll other terms stay unchanged. This "
        "letter is our signed statement of that wording; it applies only if you also confirm "
        f"it in writing.\n\nSigned: /s/ {ap}"
    )
    if doc.agreed:
        reply = rng.choice(
            [
                "Thank you for your letter. We confirm the change it describes, with no "
                "reservations.",
                "We have gone through your letter with our management. The answer is yes: we "
                "accept the wording as it stands.",
                "Your letter is in order. Please regard this signed reply as our written consent "
                "to every point in it.",
            ]
        )
    else:
        reply = rng.choice(
            [
                "Thank you for your letter. We have gone through it with our management and, "
                "with regret, we cannot accept this.",
                "Thank you for your letter. We confirm that it has arrived. This is not an "
                "acceptance; we will come back to you.",
                "Thank you for your letter. We are prepared to talk about it, but we are not "
                "prepared to confirm it at present.",
            ]
        )
    second = (
        f"LETTER 2\nFrom: {bp}, {b}\nTo: {ap}, {a}\nDate: {_date(rng, doc.day)}\n"
        f"Subject: Re: {doc.subject}\n\nDear {ap.split()[0]},\n{reply}\n\n{_SLOT}\n\n"
        f"Kind regards\nSigned: /s/ {bp}"
    )
    return f"{first}\n\n----------\n\n{second}"


def render(rng: random.Random, x: dict) -> str:
    """Return a document about a contract change; only signed/confirmed ones are in force."""
    subject = rng.choice(_SUBJECTS).format(no=x["contract_no"], supplier=x["supplier"])
    doc = _Doc(
        rng=rng,
        no=x["contract_no"],
        supplier=x["supplier"],
        day=x["date"],
        changes=x["changes"],
        old=x["old"],
        agreed=x["agreed"],
        subject=subject,
        ours=rng.choice(_BUYER_PEOPLE),
        theirs=rng.choice(_SUPPLIER_PEOPLE),
    )
    form = rng.choice([_amendment, _side_letter, _thread, _minutes, _exchange])
    text = form(doc)
    notes: list[str] = []
    for note in rng.sample(_NOTES, len(_NOTES)):
        notes.append(note)
        if len(text) + len("\n".join(notes)) >= 1700:
            break
    return text.replace(_SLOT, "\n".join(notes))
