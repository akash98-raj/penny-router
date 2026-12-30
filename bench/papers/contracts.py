"""Synthetic supplier contracts whose key facts are known by construction."""

import random
from datetime import date, timedelta

BUYER = "Halvorsen Foods"
# ruff: noqa: SIM905
MONTHS = (
    "January February March April May June July August September October November December"
).split()
ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen"
).split()
TENS = "- - twenty thirty forty fifty sixty seventy eighty ninety".split()

# Sentences carrying the facts.
OPENINGS = (
    "This agreement, filed under number {no}, is made between {sup} (the Supplier) and {buyer} "
    "(the Buyer) and concerns {svc}.",
    "{buyer} (the Buyer) engages {sup} (the Supplier) to provide {svc} on the terms below; the "
    "parties quote reference {no} in all correspondence.",
    "Contract {no}. The parties are {sup}, called the Supplier, and {buyer}, called the Buyer, "
    "and their subject is the supply of {svc}.",
    "The undersigned, {sup} (the Supplier) and {buyer} (the Buyer), have agreed the following "
    "arrangement for {svc}, registered as {no}.",
    "Under document number {no}, {buyer}, as Buyer, appoints {sup}, as Supplier, to perform "
    "{svc} for its business.",
    "Our ref. {no}: these are the conditions on which {sup} (the Supplier) will deliver {svc} "
    "to {buyer} (the Buyer).",
)
TERMS = (
    "The agreement takes effect on {start} and is concluded for a fixed term that runs up to "
    "and including {end}.",
    "The Supplier's duties begin on {start}; the last day of the fixed term is {end}.",
    "The parties are bound for a fixed term from {start} until the close of {end}.",
    "The first day of the fixed term is {start}, and {end} is its final day.",
    "Performance is owed from {start} onwards, and the fixed term expires at the end of {end}.",
    "For the fixed term, which opens on {start} and closes on {end} (both days included), the "
    "Supplier shall keep the necessary capacity available.",
)
RENEWING = (
    "Unless either party informs the other in writing, at least {d} before the fixed term ends, "
    "that it does not want to continue, the agreement carries on automatically for a further "
    "year, and the same applies at the end of every further year.",
    "After the fixed term the agreement renews itself for one year at a time. A party that "
    "wants it to stop at the end of the current term must say so in writing no later than {d} "
    "before that term ends.",
    "Silence means continuation: the agreement is extended by another year each time a term "
    "runs out, except where one side has written to the other not less than {d} beforehand to "
    "say that it wishes the relationship to end with that term.",
    "Either party may prevent an extension by written declaration reaching the other {d} or "
    "more before the end of the running term. If neither does so, a further year follows "
    "without any new signature.",
    "No new signature is needed to go on. The arrangement rolls over for an additional year "
    "whenever the deadline for objecting, which falls {d} before the end of the term then "
    "running, passes without a written objection from either side.",
    "Should the Buyer or the Supplier not wish to be bound beyond the current term, it has to "
    "announce this in writing at least {d} before that term is over; failing such an "
    "announcement, the agreement is prolonged automatically by one further year.",
)
ENDING = (
    "The agreement ends when the fixed term ends, without any notice. It can be continued only "
    "by a new written agreement. A party that does not wish to negotiate such a continuation "
    "must nevertheless tell the other in writing at least {d} before the term ends.",
    "There is no automatic extension: the arrangement simply lapses at the close of the fixed "
    "term unless a fresh contract is signed. Whoever has no intention of discussing a fresh "
    "contract shall give written word of this no later than {d} before that close.",
    "Nothing in this document renews it. Continuing after the fixed term requires a new signed "
    "agreement, and a side that wants matters to finish with the term, with no talks about a "
    "successor, is to say so in writing {d} or more before the final day.",
    "Silence does not extend this agreement; it expires of its own accord with the fixed term. "
    "So that both can plan, a party unwilling to enter into discussions on a follow-on contract "
    "must write to the other not less than {d} before expiry.",
    "The term is not renewable by conduct or by silence and ends without further step. Any "
    "continuation has to be agreed anew in writing. Written notice that a party will not take "
    "part in talks on continuation is due at the latest {d} before the term ends.",
    "When the fixed term is over, the contract is over, whether or not anyone has written. A "
    "later arrangement needs a new written agreement; a party that already knows it wants none "
    "shall inform the other at least {d} ahead of the end of the term.",
)
FEES = (
    "For the services the Buyer pays {amt} {per}.",
    "The Supplier's remuneration is {amt} {per}.",
    "In return for the work described here, {amt} is owed {per}.",
    "The parties have settled on a charge of {amt}, due {per}.",
    "The Supplier will bill the Buyer {amt} {per} for the agreed scope.",
    "What the Buyer owes for the standing service comes to {amt} {per}.",
    "A flat sum of {amt} {per} covers the agreed scope.",
)
PERIODS = {
    1: ("per year", "each year", "a year", "per annum", "annually",
        "for every twelve months of service"),
    12: ("per month", "each month", "a month", "monthly", "for every calendar month",
         "on a monthly basis"),
    4: ("per quarter", "each quarter", "a quarter", "quarterly", "for every three months",
        "for each period of three months"),
}  # fmt: skip
ONLY_CHARGE = (
    "Apart from this and the one-time set-up charge dealt with in this agreement, no other "
    "fixed charges apply.",
    "No further fixed charges of any kind are payable, the single set-up charge mentioned in "
    "this document excepted.",
    "There are no other fixed charges besides the one-off set-up charge recorded in this "
    "agreement.",
    "The Supplier may not add any other fixed charge; the only exception is the set-up charge "
    "that is paid once.",
    "Other than the non-recurring set-up charge referred to in this contract, the Buyer bears "
    "no additional fixed charges.",
    "No standing, base or administration charges come on top, and the sole other fixed item is "
    "the set-up charge payable once.",
)
CAPPED = (
    "The Supplier's total liability for all claims arising in any one contract year shall not "
    "exceed {amt}.",
    "However many incidents occur, the Buyer can recover from the Supplier no more than {amt} "
    "altogether in respect of a single contract year.",
    "A ceiling of {amt} applies to everything the Supplier may have to pay by way of liability "
    "within one contract year.",
    "For each contract year, the Supplier answers for loss up to a combined maximum of {amt} "
    "and not beyond it.",
    "Claims against the Supplier are met only until they add up to {amt} in the contract year "
    "concerned; any excess is borne by the Buyer.",
    "{amt} is the most that the Supplier can be required to pay in total for liability "
    "incurred during any contract year.",
)
UNCAPPED = (
    "The Supplier is liable for loss it causes in breach of this agreement according to the "
    "applicable law, and the parties have not agreed any maximum amount for that liability.",
    "This agreement places no ceiling on what the Supplier may have to pay for damage caused "
    "by its fault or that of its staff.",
    "The Supplier shall make good all loss caused by its culpable breach. No upper limit in "
    "money is set, either for one incident or for a contract year.",
    "Liability of the Supplier follows the general rules of law; nothing here restricts it to "
    "a particular sum.",
    "The Buyer may claim compensation from the Supplier for the full extent of the proven "
    "loss, however high, since no monetary limit has been stipulated.",
    "The parties discussed a limit on the Supplier's liability and decided not to include one, "
    "so that no highest amount applies.",
)

# Distractors: look similar to the facts but are clearly something else.
SIGNED = (
    "This document was signed by both parties on {x}.",
    "The signatures of both parties were added on {x}.",
    "Authorised representatives executed this text on {x}.",
)
PRICE_TALKS = (
    "A party wishing to discuss prices for any period after the fixed term must invite the "
    "other to price talks at least {d} before the term ends. Such an invitation concerns "
    "price only and neither ends nor extends this agreement.",
    "Talks about the price level of a possible later period are to be requested no later than "
    "{d} before expiry of the fixed term. The request is not a statement about whether the "
    "relationship will go on.",
    "Requests to renegotiate prices for the time after the fixed term need {d} of notice "
    "counted back from its end; they do not affect the duration of this agreement.",
)
PAYMENT = (
    "Each invoice is to be paid within {d} of its receipt.",
    "The Buyer settles correct invoices no later than {d} after they arrive.",
    "Payment falls due {d} from the date on which a proper invoice is received.",
)
REMEDY = (
    "Where a party is in material breach, it has {d} from a written complaint to put matters "
    "right, failing which the other may terminate for that breach.",
    "A serious breach entitles the innocent party to terminate only if it has not been "
    "remedied within {d} after written warning.",
    "Before ending the agreement for breach, a party must allow the other {d} to cure it.",
)
AUDIT = (
    "The Buyer may audit the Supplier's premises and records after giving {d} of notice.",
    "Inspections by the Buyer are announced {d} in advance and take place in working hours.",
    "An audit requires written notice of {d} stating the matters to be examined.",
)
SETUP = (
    "A one-time set-up charge of {amt} for preparing the service has already been paid and "
    "will not be billed again.",
    "The Buyer has previously paid, once only, {amt} to cover the initial set-up.",
    "Initial onboarding was charged at {amt} as a single set-up payment, which is settled.",
)
PENALTY = (
    "For every delivery that arrives late the Supplier pays a contractual penalty of {amt}.",
    "A penalty of {amt} is incurred by the Supplier for each late delivery.",
    "Each delayed delivery costs the Supplier {amt} by way of agreed penalty.",
)
INSURANCE = (
    "The Supplier must hold liability insurance with cover of at least {amt} and show the "
    "certificate on request. The amount of cover neither limits nor extends its liability.",
    "The Supplier shall maintain an insurance policy with a sum insured of no less than {amt}; "
    "this figure is a duty to insure and says nothing about the extent of liability.",
    "Proof of insurance for a sum of not less than {amt} is to be supplied by the Supplier, "
    "without this having any bearing on how far it is liable.",
)

# Clause key -> (headings, filler sentences).
CLAUSES = {
    "parties": (
        ("Parties and subject", "Introduction", "Who is agreeing what", "Subject matter",
         "Preliminary", "Basis of the agreement"),
        ("The Buyer produces and distributes food and depends on reliable {svc}.",
         "The Supplier states that it has the staff, equipment and experience needed.",
         "This text replaces earlier drafts, offers and oral understandings on the subject.",
         "General terms printed on orders or invoices of either side do not apply.",
         "Headings are for convenience only and do not affect interpretation.",
         "The Supplier confirms that it has examined the Buyer's requirements and regards them as "
         "achievable.",
         "The persons signing confirm that they are authorised to bind the party they represent.",
         "Nothing in the recitals creates an obligation beyond those set out in the clauses that "
         "follow.",
        ),
    ),
    "scope": (
        ("Scope of services", "What the Supplier does", "Services", "Performance",
         "Duties of the Supplier", "Operational scope"),
        ("The Supplier provides {svc} as set out in the operating instructions agreed between "
         "the two operations teams.",
         "Volumes may vary with the season, and the Supplier shall plan its resources "
         "accordingly.",
         "The Supplier follows the Buyer's reasonable instructions on priorities and timing.",
         "Work is carried out with the care expected of a competent provider in the trade.",
         "Subcontractors may be used only with the Buyer's prior written consent.",
         "The Supplier remains responsible for the acts of any approved subcontractor.",
         "Where instructions are unclear, the Supplier asks for clarification before acting on "
         "them.",
         "The Supplier shall tell the Buyer early about any circumstance likely to disturb the "
         "work.",
         "Exclusivity is not granted, and the Buyer remains free to use other providers as it "
         "sees fit.",
         "The Supplier obtains and keeps every licence and permit required for its own "
         "operations.",
        ),
    ),
    "term": (
        ("Duration", "Term", "Period of the agreement", "Commencement", "Validity",
         "Timing"),
        ("The parties intend a stable working relationship and will cooperate in good faith "
         "from the first day.",
         "Preparatory meetings held before the start do not create any duty to pay.",
         "Rights and duties that have arisen are not lost when the agreement comes to an end.",
         "Confidentiality duties survive the end of the agreement.",
         "On expiry each side returns property belonging to the other.",
         "The parties will prepare an orderly handover well before the relationship comes to a "
         "close.",
         "Orders accepted while the agreement is in force are completed according to its "
         "conditions.",
         "Each side keeps the other informed of organisational changes that could affect "
         "cooperation.",
        ),
    ),
    "continuation": (
        ("Continuation", "What happens afterwards", "Notices on the future of the agreement",
         "Looking beyond the term", "Expiry and follow-up", "Further dealings"),
        ("Any notice of this kind is to be sent by letter or by e-mail to the contract "
         "manager of the other side.",
         "The recipient should confirm receipt, although the notice is effective without "
         "such confirmation.",
         "Spoken remarks at meetings do not count as written notice.",
         "Each party bears its own costs of any discussions about the future.",
         "During any handover the Supplier shall cooperate with whoever takes over the work.",
         "Neither side is obliged to give reasons for its position on the future of the "
         "relationship.",
         "Oral assurances by employees of either party do not bind it in this respect.",
         "The parties are encouraged to raise their intentions openly at the regular review "
         "meetings.",
        ),
    ),
    "price": (
        ("Price", "Remuneration", "Commercial terms", "Money matters", "Consideration",
         "Charges"),
        ("Value added tax is added at the statutory rate where it applies.",
         "The price is exclusive of value added tax.",
         "The agreed price includes the Supplier's labour, equipment and ordinary overheads.",
         "Extra work is carried out only against a separate written order, priced "
         "individually.",
         "The price stays unchanged throughout the fixed term.",
         "Currency risk, if any, rests with the Supplier.",
         "Ordinary consumables used by the Supplier are not invoiced separately.",
         "The Buyer is not obliged to order any minimum volume of additional work.",
         "Travel by the Supplier's staff to the Buyer's sites is not charged separately.",
        ),
    ),
    "invoicing": (
        ("Invoicing and payment", "Billing", "Accounts", "Settlement of invoices", "Payment",
         "Administration of payments"),
        ("Invoices must show the purchase order reference and a clear description of the "
         "work.",
         "Invoices that lack these details may be returned for correction.",
         "A disputed item does not entitle the Buyer to hold back the undisputed remainder.",
         "Payment is made by bank transfer to the account named on the Supplier's "
         "letterhead.",
         "A change of bank details is accepted only after it has been verified by telephone.",
         "Invoices are addressed to the Buyer's accounts department in electronic form.",
         "Payment of an invoice is not an acknowledgement that the work was free of defects.",
         "The Buyer may set off only claims that are undisputed or have been finally decided.",
        ),
    ),
    "quality": (
        ("Quality and breach", "Standards", "Service levels and remedies",
         "Non-performance", "Quality assurance", "When things go wrong"),
        ("The Supplier keeps records that allow each consignment to be traced.",
         "Hygiene rules applying to food businesses must be observed at all times.",
         "Any incident affecting product safety is reported to the Buyer without delay.",
         "The Supplier takes part in regular review meetings on performance.",
         "Corrective measures are documented and followed up until closed.",
         "The Supplier trains its personnel regularly and documents the training given.",
         "Complaints are acknowledged promptly and investigated with appropriate thoroughness.",
         "Penalties are recorded in a joint log that both contract managers can consult.",
        ),
    ),
    "audit": (
        ("Audit", "Inspection rights", "Access and verification", "Checks by the Buyer",
         "Records", "Transparency"),
        ("The Supplier gives auditors access to the relevant areas and documents.",
         "Auditors comply with the site's safety and hygiene rules.",
         "Findings are shared in writing and discussed jointly.",
         "Information obtained in an audit is treated as confidential.",
         "Each side bears its own costs of an audit.",
         "Audits are conducted so as to disturb ongoing operations as little as possible.",
         "The Buyer may be accompanied by an independent expert who is bound to secrecy.",
         "Records relevant to the work are kept in legible and complete form.",
        ),
    ),
    "liability": (
        ("Liability", "Responsibility for loss", "Damages", "Risk allocation",
         "Answerability", "Claims"),
        ("Contract year means each successive period of twelve months counted from the first "
         "day of the fixed term.",
         "The injured party shall take reasonable steps to keep its loss small.",
         "Claims should be notified in writing with a description of the facts.",
         "Neither side is responsible for delay caused by events beyond its reasonable "
         "control.",
         "The Supplier answers for its employees as for itself.",
         "Each party informs the other without delay of any event that may give rise to a claim.",
         "The parties cooperate in establishing the cause of any damage and preserve evidence.",
         "Acceptance of a delivery does not release the Supplier from responsibility for hidden "
         "defects.",
        ),
    ),
    "insurance": (
        ("Insurance", "Cover to be maintained", "Policies", "Security", "Protection",
         "Duty to insure"),
        ("The policy is taken out with a reputable insurer.",
         "The Supplier tells the Buyer promptly if the policy is cancelled or materially "
         "changed.",
         "Premiums and deductibles are for the Supplier's account.",
         "Goods of the Buyer in the Supplier's custody are handled as the property of "
         "another.",
         "Taking out insurance does not reduce the care that the Supplier owes.",
         "Insured events are reported to the insurer in accordance with the policy conditions.",
         "The Supplier ensures that approved subcontractors are suitably insured as well.",
        ),
    ),
    "onboarding": (
        ("Set-up", "Getting started", "Implementation", "Onboarding", "Mobilisation",
         "Transition in"),
        ("Each party names a contract manager who has authority to take day-to-day "
         "decisions.",
         "The operations teams agree interfaces, contacts and reporting formats together.",
         "The Buyer provides the information reasonably needed to begin the work.",
         "Staff who enter the other side's site receive a safety briefing.",
         "Test runs are recorded so that open points can be closed quickly.",
         "A written plan for the start-up phase is agreed and reviewed as work progresses.",
         "Access rights and passes are issued only to persons who have been named in advance.",
         "Equipment supplied by the Buyer remains its property and is used solely for this work.",
        ),
    ),
    "general": (
        ("General provisions", "Miscellaneous", "Final clauses", "Other matters",
         "Boilerplate", "Closing provisions"),
        ("Changes to this agreement must be made in writing and signed by both parties.",
         "If one provision is invalid, the others remain in force.",
         "Neither party may assign its rights without the consent of the other.",
         "The courts at the Buyer's registered seat have jurisdiction.",
         "Failure to enforce a right on one occasion does not waive it.",
         "The parties will first try to resolve disagreements through their managers.",
         "Nothing here creates a partnership or agency between the parties.",
         "This agreement is drawn up in English, and that version governs any translation.",
         "Each party keeps the contents of this agreement confidential towards third parties.",
         "The law of the country in which the Buyer has its registered seat applies.",
         "Notices concerning legal matters are addressed to the management of the recipient.",
        ),
    ),
}  # fmt: skip


def _words(n: int) -> str:
    """Spell out a whole number below 1000."""
    if n >= 100:
        rest = f" and {_words(n % 100)}" if n % 100 else ""
        return f"{ONES[n // 100]} hundred{rest}"
    if n >= 20:
        return TENS[n // 10] + (f"-{ONES[n % 10]}" if n % 10 else "")
    return ONES[n]


def _days(rng: random.Random, n: int) -> str:
    """Format a number of days in digits, words or both."""
    return f"{rng.choice((str(n), _words(n), f'{_words(n)} ({n})'))} days"


def _date(rng: random.Random, d: date) -> str:
    """Format a date in one of several unambiguous ways."""
    month, day, year = MONTHS[d.month - 1], d.day, d.year
    suffix = "th" if 10 < day < 14 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    long = f"{day} {month} {year}"
    return rng.choice(
        (
            long,
            f"{month} {day}, {year}",
            f"the {day}{suffix} day of {month} {year}",
            f"{day}{suffix} {month} {year}",
            f"{long} ({d.isoformat()})",
            d.isoformat(),
        )
    )


def _money(rng: random.Random, n: int) -> str:
    """Format a whole euro amount."""
    return rng.choice((f"EUR {n:,}", f"{n:,} euros", f"\u20ac{n:,}"))


def render(rng: random.Random, c: dict) -> str:
    """Render a supplier contract stating the facts in ``c``, varied by ``rng``."""
    fee, notice, cap = c["fee"], c["notice_days"], c["cap"]
    taken = {fee, fee // 4, fee // 12, cap}

    def other_days(*options: int) -> str:
        return _days(rng, rng.choice([n for n in options if n != notice]))

    def other_money(*options: int) -> str:
        return _money(rng, rng.choice([n for n in options if n not in taken]))

    def pick(options: tuple[str, ...], **values: str) -> str:
        text = rng.choice(options).format(**values)
        return text[0].upper() + text[1:]

    parts = rng.choice((1, 4, 12))
    signed = c["start"] - timedelta(days=rng.randint(12, 75))
    facts = {
        "parties": [
            pick(OPENINGS, no=c["contract_no"], sup=c["supplier"], svc=c["service"], buyer=BUYER),
            pick(SIGNED, x=_date(rng, signed)),
        ],
        "term": [pick(TERMS, start=_date(rng, c["start"]), end=_date(rng, c["end"]))],
        "continuation": [pick(RENEWING if c["renews"] else ENDING, d=_days(rng, notice))],
        "price": [
            pick(FEES, amt=_money(rng, fee // parts), per=rng.choice(PERIODS[parts]))
            + " "
            + pick(ONLY_CHARGE),
            pick(PRICE_TALKS, d=other_days(30, 45, 60, 75, 90, 100, 120, 150, 180)),
        ],
        "invoicing": [pick(PAYMENT, d=other_days(14, 21, 30, 45, 60))],
        "quality": [
            pick(PENALTY, amt=other_money(100, 150, 200, 250, 350, 400, 500, 650)),
            pick(REMEDY, d=other_days(10, 14, 15, 20, 21, 30)),
        ],
        "audit": [pick(AUDIT, d=other_days(5, 7, 10, 14, 20, 30))],
        "liability": [
            pick(UNCAPPED) if cap is None else pick(CAPPED, amt=_money(rng, cap)),
        ],
        "insurance": [
            pick(INSURANCE, amt=other_money(750_000, 1_000_000, 1_500_000, 2_000_000, 5_000_000))
        ],
        "onboarding": [pick(SETUP, amt=other_money(1_250, 1_800, 2_400, 3_200, 4_750, 6_800))],
    }

    body: dict[str, list[str]] = {}
    spare: list[tuple[str, str]] = []
    for key, (_, filler) in CLAUSES.items():
        lines = [s.format(svc=c["service"]) for s in rng.sample(filler, len(filler))]
        # The definition of "contract year" must never be left out.
        fixed = [s for s in lines if s.startswith("Contract year")]
        lines = [s for s in lines if s not in fixed]
        body[key] = facts.get(key, []) + fixed
        for sentence in lines[:2]:
            body[key].insert(rng.randint(key == "parties", len(body[key])), sentence)
        spare += [(key, sentence) for sentence in lines[2:]]

    target = rng.randint(7_800, 9_800)
    size = sum(len(s) + 1 for lines in body.values() for s in lines) + 500
    rng.shuffle(spare)
    while spare and size < target:
        key, sentence = spare.pop()
        body[key].insert(rng.randint(key == "parties", len(body[key])), sentence)
        size += len(sentence) + 1

    # The opening clause stays first so that number and supplier are near the top.
    order = [key for key in CLAUSES if key != "parties"]
    rng.shuffle(order)
    number = rng.choice(("{}.", "Clause {}.", "\u00a7 {}", "Article {}:", "{})", "Section {}."))
    title = rng.choice(
        ("SUPPLY AGREEMENT", "SERVICE CONTRACT", "FRAMEWORK AGREEMENT", "AGREEMENT FOR SERVICES")
    )
    blocks = [title]
    for i, key in enumerate(["parties", *order], 1):
        heading = rng.choice(CLAUSES[key][0])
        sentences = body[key]
        cut = len(sentences) // 2 if len(sentences) > 4 else len(sentences)
        text = "\n".join(" ".join(p) for p in (sentences[:cut], sentences[cut:]) if p)
        blocks.append(f"{number.format(i)} {heading}\n{text}")
    return "\n\n".join(blocks) + "\n"
