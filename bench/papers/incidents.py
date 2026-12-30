"""Synthetic Halvorsen Foods incident reports whose facts are known by construction."""

import random
import re
from datetime import date, datetime, timedelta

# Placeholders: {sup} = supplier name, {svc} = service name, {site} = site name.
STORIES: dict[str, list[str]] = {
    "supplier": [
        "The planner at {sup} had entered the crew for our site under the following week. Nobody "
        "was rostered to run {svc}, so it simply stopped when the previous people left. {sup} "
        "has since sent us the roster showing the slip.",
        "An accounts clerk at {sup} had booked another customer's unpaid invoice against our "
        "name and put us on hold, which halted {svc}. Our own payments were all up to date, and "
        "{sup} has apologised for the mix-up.",
        "A fitter from the firm that {sup} hires for its maintenance isolated the wrong unit in "
        "{sup}'s own plant room. Everything that {svc} runs on went dead until the mistake was "
        "noticed. We had not asked for any work to be done.",
        "A worn part in {sup}'s own equipment gave way. Their service sheet shows that its "
        "replacement had been due for months and had been postponed twice by their workshop.",
        "{sup} had let the operating certificate for their team lapse. Their own quality lead "
        "found this during a spot check and had to stand the team down, so {svc} stopped until "
        "cover with valid papers was in place. Renewing it was entirely their job.",
        "Someone in {sup}'s office changed the settings in their job planning system without "
        "testing them first. The change wiped the standing instructions for our site, and their "
        "people stopped work because they had nothing to work from.",
        "{sup} had run out of the consumables that the contract requires them to keep in stock "
        "for us. Their storekeeper had ticked the reorder as sent although it never left his "
        "desk, and {svc} could not continue without them.",
        "The shift lead from {sup} went off duty with the only key to their equipment cabinet "
        "still in his jacket. His relief could not start anything until the key was brought "
        "back, and {svc} stood still in the meantime.",
        "A new employee of {sup} mixed up two customers' work orders and set up {svc} to the "
        "other company's specification. It had to be halted and set up again from the start. "
        "The order we had sent them was correct.",
    ],
    "halvorsen": [
        "Our purchasing desk had let the order covering {svc} run out without renewing it, "
        "despite two reminders from {sup}. Under the contract their system blocks further work "
        "when that happens, and it did exactly that.",
        "Correct invoices from {sup} had sat unapproved in our finance inbox for weeks. After "
        "the written warnings the contract provides for, {sup} suspended {svc}. The oversight "
        "was on our desk, not theirs.",
        "One of our own forklift drivers reversed into the connection cabinet at our loading "
        "bay that {svc} depends on. The truck, the driver and the cabinet all belong to "
        "Halvorsen.",
        "Our reception had not renewed the gate passes for the {sup} crew, although the list "
        "had been on our desk for a fortnight. The turnstile refused them, and {svc} stopped "
        "because nobody was allowed in to carry it on.",
        "A colleague in our planning office meant to cancel a different booking and cancelled "
        "{svc} instead. {sup} stood down as instructed; the cancellation carries our user name.",
        "Our IT team tightened a firewall rule without telling anyone, and it cut off the "
        "messages that carry our work orders to {sup}. With no orders arriving, {svc} came to a "
        "halt. Undoing the rule cured it.",
        "A water pipe from our own boiler room burst and flooded the area where {svc} is carried "
        "out. Our maintenance list shows that we had put off replacing that pipe since spring.",
        "We changed the door code to the service area and nobody on our side passed the new one "
        "to {sup}. Their people waited outside a locked door and {svc} could not go on.",
        "The product list that we ourselves sent to {sup} was an old version with wrong codes. "
        "{svc} had to be stopped as soon as the mismatch showed, and could only restart once we "
        "had issued the right list.",
    ],
    "outside": [
        "A storm brought a large tree down across the only public road to the site. The {sup} "
        "crew who keep {svc} going could not get through from either side until the council had "
        "cleared it.",
        "The public electricity network failed across the whole district, taking out our "
        "street, the neighbouring firms and the town centre. The grid operator has confirmed a "
        "fault at its substation; {svc} stopped with everything else.",
        "Two lorries belonging to other companies collided at the motorway exit, and the police "
        "closed every approach. The relief team from {sup} sat behind the cordon, so {svc} "
        "could not be kept running.",
        "Dock workers at the public port walked out with almost no notice. The materials "
        "needed for {svc} that day were sealed inside the port area, and there is no other "
        "source for them.",
        "A gas leak at the chemical works next door led the fire brigade to clear every building "
        "on the estate, ours included. {svc} could not carry on until they let people back.",
        "The river came over its banks and the civil protection authority ordered the whole "
        "industrial estate to be vacated. {svc} stopped under that order.",
        "A digger working for the town council on its own drainage scheme cut the public "
        "telecom trunk cable in the street. Phones and data failed for the whole area, and "
        "{svc} cannot run without them. Neither we nor {sup} had any part in those works.",
        "Builders on a plot across the road, unconnected with either company, uncovered an "
        "old wartime bomb. The police evacuated everyone within 500 metres and {svc} stopped.",
        "Freezing rain led the highway authority to ban all goods vehicles and vans from the "
        "region's roads. The {sup} people due to take over {svc} were not permitted to travel.",
    ],
}

# First suspicions, keyed by whom they point at: (suspicion, what disproved it).
SUSPICIONS: dict[str, list[tuple[str, str]]] = {
    "supplier": [
        (
            "At first most of us took it for granted that {sup} had simply let us down.",
            "That was unfair to them: {sup} had done on their side what had been agreed.",
        ),
        (
            "The early talk in the canteen was that {sup} had bungled something.",
            "The records do not bear that out, and I have withdrawn the remark I sent them.",
        ),
    ],
    "halvorsen": [
        (
            "My first thought was that somebody on our own staff had caused it.",
            "I was mistaken: our logs show nothing done, or left undone, by us that led to it.",
        ),
        (
            "To begin with we suspected our own weekly maintenance round had upset something.",
            "The work sheets clear our people: they had touched nothing connected with it.",
        ),
    ],
    "outside": [
        (
            "At first we put it down to the windy weather we had been having.",
            "That idea did not survive the check; the weather played no part.",
        ),
        (
            "The first explanation going round was a dip in the public power supply.",
            "The grid operator had recorded no disturbance, so that was not it.",
        ),
    ],
}

FILLER = [
    "Nobody was hurt and no food safety limit was breached as far as we have been able to tell.",
    "The people on the line used the gap to clean down, sort empty pallets and catch up on "
    "training records that had been waiting for some time.",
    "Two customer deliveries had to be rearranged. Our sales colleagues rang both customers, who "
    "were understanding but asked to be kept informed.",
    "I kept the team briefed at the tea point so that rumours did not run ahead of what we knew.",
    "The quality department asked for the affected batches to be labelled and held until they had "
    "looked through the paperwork, and this was done.",
    "Some overtime will be needed to work off the backlog. I will put the hours on the usual "
    "sheet so they can be traced to this report.",
    "Our list of emergency telephone numbers turned out to be out of date in two places. It has "
    "nothing to do with why this happened, but I have corrected it.",
    "Staff handled the situation calmly. A special word for the newer colleagues, who asked "
    "sensible questions and did not try to improvise.",
    "I suggest we go through the fallback plan for this kind of stoppage at the next team "
    "meeting, since not everyone knew where the folder is kept.",
    "The cost of the lost time has not been worked out yet. Finance have asked for the figures "
    "from each department by the end of the month.",
    "A copy of my handwritten notes is in the site office for anyone who wants to check details.",
]


def _clock(rng: random.Random, t: datetime) -> str:
    forms = [f"{t:%H:%M}", f"{t:%H.%M}", f"{t:%H:%M} hours"]
    if t.hour not in (0, 12):  # "12 pm" and "12 am" are too easy to misread
        hour, half = t.hour % 12, "am" if t.hour < 12 else "pm"
        forms += [f"{hour}.{t:%M} {half}", f"{hour}:{t:%M} {half}"] * 2
    return rng.choice(forms)


def _day(rng: random.Random, d: date) -> str:
    return rng.choice([f"{d:%A} {d.day} {d:%B}", f"{d.day} {d:%B %Y}", f"{d:%A}, {d.day} {d:%B}"])


def _when(rng: random.Random, t: datetime) -> str:
    clock, day = _clock(rng, t), _day(rng, t.date())
    return rng.choice([f"{clock} on {day}", f"{clock} ({day})"])


def render(rng: random.Random, i: dict) -> str:
    """Write one incident report for the facts in `i` (keys as in the benchmark spec)."""
    start, end, sup, site = i["start"], i["end"], i["supplier"], i["site"]
    service = i["service"]
    svc = service if service.endswith(("service", "services")) else f"{service} service"
    words = {"sup": sup, "svc": f"the {svc}", "site": site}

    def fill(text: str) -> str:
        out = text.format(**words)
        return re.sub(r"(^|[.?!] )([a-z])", lambda m: m[1] + m[2].upper(), out)

    def at(fraction: float) -> str:
        return _when(
            rng, start + (end - start) * fraction // timedelta(minutes=1) * timedelta(0, 60)
        )

    began = fill(
        rng.choice(
            [
                "The {svc} from {sup} stopped completely at @.",
                "At @ we lost the {svc} that {sup} provides.",
                "Work under the {svc} from {sup} ceased at @; that is when it went down.",
                "From @ onwards we had no {svc} from {sup} at all.",
            ]
        ).replace("{svc}", svc)
    ).replace("@", _when(rng, start))
    ended = fill(
        rng.choice(
            [
                "Only at @ was the {svc} fully back to normal.",
                "Complete service, with nothing still missing, returned at @.",
                "The {svc} was running in full again from @.",
                "We signed it off as wholly restored at @, the moment full running resumed.",
            ]
        ).replace("{svc}", svc)
    ).replace("@", _when(rng, end))
    call = rng.choice(
        [
            "I rang the {sup} service desk at @, by which time the stop was already under way.",
            "Our shift supervisor telephoned {sup} at @ to make sure they knew.",
            "The site manager was told by phone at @.",
        ]
    )
    call = fill(call).replace("@", at(0.15))
    visit = rng.choice(
        [
            "A contact at {sup} phoned back at @ to say the matter was being looked at.",
            "Our duty technician, contacted at home, came on the line at @ to take details.",
            "At @ the {sup} account manager sent a short holding message.",
        ]
    )
    visit = fill(visit).replace("@", at(0.4))
    partial = rng.choice(
        [
            "At @ a makeshift arrangement began to cover a small part of the work, but this was "
            "far from the full service.",
            "Some limited running was possible from @. Most of it was still out, so please do "
            "not count that as the recovery.",
            "By @ we had roughly a third of normal output again; the rest stayed down for now.",
        ]
    ).replace("@", at(0.7))
    ticket = fill(
        rng.choice(
            [
                "{sup} logged the matter under their ticket @.",
                "Please quote @, the {sup} ticket number, in any correspondence.",
                "Their reference for this (ticket @) is noted on the whiteboard and in the file.",
                "The confirmation e-mail from {sup} carried the subject line 'Ticket @'.",
            ]
        )
    ).replace("@", i["ticket"])

    check_day = end.date() + timedelta(days=1)
    written_at = datetime.combine(end.date(), datetime.min.time()) + timedelta(
        days=rng.randint(2, 3), minutes=rng.randint(8 * 60, 17 * 60)
    )
    written = _when(rng, written_at)
    # Two sites that report the same ticket must tell the same story.
    finding = fill(random.Random(i["ticket"]).choice(STORIES[i["cause"]]))
    check = rng.choice(
        [
            "The check on @ showed what had really gone on.",
            "We went through the records on @ and the picture became clear.",
            "On @ I sat down with the logs and with those involved. This is what we established.",
        ]
    ).replace("@", _day(rng, check_day))
    suspicion = ""
    if rng.random() < 0.5:
        wrong = rng.choice([c for c in STORIES if c != i["cause"]])
        guess, disproof = rng.choice(SUSPICIONS[wrong])
        suspicion = fill(guess)
        finding = f"{fill(disproof)} {finding}"
    finding = f"{check} {finding}"

    pad = rng.sample(FILLER, len(FILLER))
    target = rng.randint(2200, 2900)
    style = rng.choice(["log", "letter", "form", "handover", "minutes"])

    def build(extra: list[str]) -> str:
        a, b = " ".join(extra[::2]), " ".join(extra[1::2])
        head = f"Halvorsen Foods, {site}. Incident report {i['report_no']}."
        if style == "log":
            parts = [
                head,
                f"Account of the interruption to the {svc} ({sup}), set down in order of events.",
                f"{began} {suspicion}",
                f"{call} {ticket}",
                f"{visit} {a}",
                partial,
                ended,
                f"Afterwards. {finding}",
                b,
                f"Log written up at {written}.",
            ]
        elif style == "letter":
            parts = [
                head,
                "Dear manager,",
                f"You asked me to explain what happened to the {svc} we get from {sup}, so here "
                "it is in my own words.",
                f"{began} {ended}",
                f"In between, this is how it went. {call} {visit} {partial}",
                f"{suspicion} {a}",
                finding,
                f"{ticket} {b}",
                f"Kind regards from the {site} team. I finished this letter at {written}.",
            ]
        elif style == "form":
            parts = [
                head,
                f"Which service and supplier?\nThe {svc}, provided to us by {sup}.",
                f"When did it stop?\n{began}",
                f"When was it fully restored?\n{ended}",
                f"Who was contacted, and when?\n{call} {visit}",
                f"Was anything restored earlier?\n{partial}",
                f"What was the first impression?\n{suspicion or 'No firm view was formed.'} {a}",
                f"What did the follow-up find?\n{finding}",
                f"Reference numbers?\n{ticket}",
                f"Anything else?\n{b}",
                f"Form completed at {written}.",
            ]
        elif style == "handover":
            parts = [
                head,
                f"Shift handover note, kept for the file: {svc}, {sup}.",
                f"Hello all. {began} {suspicion}",
                f"{call} {ticket} {a}",
                f"{visit} {partial}",
                ended,
                f"Added later, once we knew more. {finding}",
                b,
                f"Filed at {written}. Ask me if anything is unclear.",
            ]
        else:
            parts = [
                head,
                f"Minutes of the review meeting on the loss of the {svc} supplied by {sup}. "
                "Present: site manager, shift supervisor, quality lead and the writer.",
                f"1. What happened. {began} {call} {visit}",
                f"2. Recovery. {partial} {ended}",
                f"3. First reactions. {suspicion or 'No firm view was formed.'} {a}",
                f"4. Findings. {finding} The meeting accepted this account.",
                f"5. Other points. {ticket} {b}",
                f"Minutes typed at {written}.",
            ]
        return "\n\n".join(p.strip() for p in parts if p.strip())

    count = 2
    text = build(pad[:count])
    while len(text) < target and count < len(pad):
        count += 1
        text = build(pad[:count])
    return text
