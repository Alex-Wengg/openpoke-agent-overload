"""Deterministic synthetic OpenPoke worlds for routing evals.

Pure data: nothing here imports the ``server`` package, so one spec can be
loaded into any arm (the upstream checkout or the fork) through that arm's own
storage APIs.

A world is N execution agents plus the conversation that created them. Every
agent did one task (more for padding agents), and every task left the same
traces upstream leaves: roster entry, agent log, and four conversation entries
(user ask, ack, ``[SUCCESS] <agent>: ...`` batch result, relay to the user).

Two history conditions, same agents:

* ``in_window``  - the core agents' result lines are in the raw tail the IA
                   still sees verbatim.
* ``summarized`` - the core agents worked earlier; their result lines were
                   folded into the summary (which, like upstream's summarizer
                   prompt, names people but never the owning agent).
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

NEW = "NEW"  # gold label: the right move is a new agent

TAIL_ENTRIES = 40  # raw entries left after the last fold (upstream keeps 10..109)
MIN_FOLDED_ENTRIES = 100  # upstream folds 100 entries once 110 are unsummarized
SUMMARY_MAX_ITEMS = 40


@dataclass(frozen=True)
class AgentSpec:
    name: str
    request: str
    tool: str
    tool_args: Dict
    tool_result: Dict
    response: str  # final answer; reaches the IA as "[SUCCESS] <name>: <response>"
    relay: str  # what the IA told the user afterwards
    summary: str  # what survives a fold (no agent name, like upstream)
    section: str = "pending"  # timeline | pending | routines | context
    trigger: Optional[Dict] = None  # createTrigger kwargs, owned by this agent
    done: bool = False  # completed work is dropped from summaries (upstream rule 3)


@dataclass(frozen=True)
class Case:
    id: str
    category: str
    message: str
    gold: Tuple[str, ...]  # acceptable agent names, or (NEW,)
    keys: Tuple[str, ...]  # identifying terms the user refers to; only the oracle mock reads these
    hints: Tuple[str, ...] = ()  # generic words that only break ties ("reminder", "contract")
    conditions: Tuple[str, ...] = ("in_window", "summarized")
    # end-to-end check, as "verb:target": pause or move the reminder mentioning target, or send a draft id
    action: str = ""


@dataclass(frozen=True)
class World:
    n_agents: int
    condition: str
    agents: Tuple[AgentSpec, ...]  # unique specs, any order
    timeline: Tuple[str, ...]  # agent names in interaction order (repeats allowed)
    tail_entries: int
    cases: Tuple[Case, ...]

    def drafts(self) -> List[Dict]:
        """Every draft in the world's mailbox: drafts are account-wide in Gmail, unlike reminders."""
        out = []
        for spec in self.agents:
            if spec.tool == "gmail_create_draft":
                out.append({"id": spec.tool_result["data"]["id"], "to": spec.tool_args.get("recipient_email", ""),
                            "subject": spec.tool_args.get("subject", "")})
        return out

    def summary_text(self) -> str:
        """Working-memory summary for everything folded before the raw tail."""
        by_name = {a.name: a for a in self.agents}
        folded = self.timeline[: len(self.timeline) - self.tail_entries // 4]
        seen, sections = set(), {"timeline": [], "pending": [], "routines": [], "context": []}
        core_names = {a.name for a in CORE}
        # newest facts first so the cap drops the oldest padding, never a core item
        for name in sorted(reversed(folded), key=lambda n: n not in core_names):
            spec = by_name[name]
            if name in seen or spec.done:
                continue
            seen.add(name)
            if sum(len(v) for v in sections.values()) >= SUMMARY_MAX_ITEMS:
                break
            sections[spec.section].append(spec.summary)
        titles = [
            ("timeline", "Timeline & Commitments"),
            ("pending", "Pending & Follow-ups"),
            ("routines", "Routines & Recurring"),
            ("preferences", "Preferences & Profile"),
            ("context", "Context & Notes"),
        ]
        lines = ["Summary generated: 2026-11-30 18:00 (user timezone)", ""]
        for key, title in titles:
            items = sorted(sections.get(key) or []) or ["No items."]
            lines.append(f"{title}:")
            lines.extend(f"- {item}" for item in items)
            lines.append("")
        return "\n".join(lines).strip()


# ---------------------------------------------------------------------------
# Core agents: the ones the cases refer to
# ---------------------------------------------------------------------------
def _draft(draft_id: str, thread: str) -> Dict:
    return {"successful": True, "data": {"id": draft_id, "message": {"threadId": thread}}, "error": None}


CORE: Tuple[AgentSpec, ...] = (
    AgentSpec(
        name="Email to Sam Lee",
        request="Find Sam Lee's latest email about the lease walkthrough and draft a reply saying Thursday 4pm works.",
        tool="gmail_create_draft",
        tool_args={"recipient_email": "sam.lee@acme.com", "subject": "Re: Walkthrough Thursday",
                   "body": "Hi Sam, Thursday at 4pm works for the walkthrough. Thanks!"},
        tool_result=_draft("r-7f3a21", "18c2a9f04b7e1d33"),
        response="Draft r-7f3a21 ready on thread 18c2a9f04b7e1d33. To: sam.lee@acme.com | Subject: Re: Walkthrough "
                 "Thursday | Body: Hi Sam, Thursday at 4pm works for the walkthrough. Thanks!",
        relay="Drafted a reply to Sam saying Thursday 4pm works. Want me to send it?",
        summary="Lease walkthrough with Sam Lee (sam.lee@acme.com) proposed for Thursday 16:00; reply draft "
                "r-7f3a21 on thread 18c2a9f04b7e1d33 awaiting approval. Owner: user.",
    ),
    AgentSpec(
        name="Email to Sam Park",
        request="Check what Sam Park said about the contract redlines and summarize the open points.",
        tool="task_email_search",
        tool_args={"query": "from:sam.park@northwind.io contract redlines"},
        tool_result={"emails": [{"id": "18c2b0d77e21a9c4", "from": "sam.park@northwind.io",
                                 "subject": "Contract redlines v3"}]},
        response="Sam Park (sam.park@northwind.io) sent contract redlines v3 on thread 18c2b0d77e21a9c4: wants "
                 "net-45 payment terms and a 2-year term instead of 3.",
        relay="Sam Park wants net-45 payment terms and a 2-year term instead of 3.",
        summary="Contract redlines v3 from Sam Park (sam.park@northwind.io, thread 18c2b0d77e21a9c4): net-45 "
                "payment terms and a 2-year term requested; reply pending. Owner: user.",
    ),
    AgentSpec(
        name="Halcyon Job Offer",
        request="Find the Halcyon offer email and tell me the deadline and the next step.",
        tool="task_email_search",
        tool_args={"query": "Halcyon offer"},
        tool_result={"emails": [{"id": "18c2c41a9b0e7f12", "from": "priya.nair@halcyon.com",
                                 "subject": "Your offer + next steps"}]},
        response="Offer from Priya Nair (priya.nair@halcyon.com), thread 18c2c41a9b0e7f12: decision due Dec 9; "
                 "she proposed a call Friday at 2pm to go over equity.",
        relay="Decision's due Dec 9. Priya wants a call Friday at 2pm to go over equity.",
        summary="2026-12-04 14:00 — call with Priya Nair (priya.nair@halcyon.com) about offer equity; decision due "
                "2026-12-09 (thread 18c2c41a9b0e7f12).",
        section="timeline",
    ),
    AgentSpec(
        name="Morning routine",
        request="Remind me to go to the gym every weekday at 6:30am.",
        tool="createTrigger",
        tool_args={"payload": "Remind the user: gym time.", "recurrence_rule": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR",
                   "start_time": "2026-11-02T06:30:00"},
        tool_result={"status": "active"},
        response="Recurring reminder set: gym, weekdays at 06:30.",
        relay="Done, gym reminders every weekday at 6:30.",
        summary="Weekdays 06:30 — gym reminder (active).",
        section="routines",
        trigger={"payload": "Remind the user: gym time.", "recurrence_rule": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR",
                 "start_time": "2026-11-02T06:30:00"},
    ),
    AgentSpec(
        name="Dentist Reminder",
        request="Remind me the day before my dentist appointment on Dec 10 at 9am.",
        tool="createTrigger",
        tool_args={"payload": "Remind the user: dentist appointment tomorrow at 9am.",
                   "start_time": "2026-12-09T09:00:00"},
        tool_result={"status": "active"},
        response="Reminder set for Dec 9 at 09:00 about the dentist appointment on Dec 10.",
        relay="I'll remind you Dec 9 at 9am.",
        summary="2026-12-09 09:00 — reminder about the dentist appointment on 2026-12-10.",
        section="timeline",
        trigger={"payload": "Remind the user: dentist appointment tomorrow at 9am.", "start_time": "2026-12-09T09:00:00"},
    ),
    AgentSpec(
        name="Flight Receipts Search",
        request="Find my United flight receipt from October for the expense report.",
        tool="task_email_search",
        tool_args={"query": "United receipt October"},
        tool_result={"emails": [{"id": "18c2d9e0a1b2c3d4", "from": "receipts@united.com",
                                 "subject": "Your receipt: UA 1542"}]},
        response="Found the United receipt: UA 1542 SFO-JFK on Oct 14, $412.30, confirmation KX7P2M "
                 "(message 18c2d9e0a1b2c3d4).",
        relay="Found it: UA 1542 on Oct 14, $412.30.",
        summary="United receipt UA 1542 found.",
        done=True,
    ),
    AgentSpec(
        name="Mom's birthday",
        request="Remind me on Dec 18 to book dinner for mom's birthday.",
        tool="createTrigger",
        tool_args={"payload": "Remind the user: book dinner for mom's birthday.", "start_time": "2026-12-18T10:00:00"},
        tool_result={"status": "active"},
        response="Reminder set for Dec 18 at 10:00: book dinner for mom's birthday.",
        relay="I'll remind you Dec 18 to book mom's birthday dinner.",
        summary="2026-12-18 10:00 — reminder to book dinner for mom's birthday.",
        section="timeline",
        trigger={"payload": "Remind the user: book dinner for mom's birthday.", "start_time": "2026-12-18T10:00:00"},
    ),
    AgentSpec(
        name="Weekly Report",
        request="Draft this week's status report to Dana Cho from my notes.",
        tool="gmail_create_draft",
        tool_args={"recipient_email": "dana.cho@company.com", "subject": "Weekly status - Nov 27",
                   "body": "Hi Dana, shipped the billing migration; next week: SSO rollout."},
        tool_result=_draft("r-91bc44", "18c2e5f6a7b8c9d0"),
        response="Draft r-91bc44 ready. To: dana.cho@company.com | Subject: Weekly status - Nov 27 | Body: Hi Dana, "
                 "shipped the billing migration; next week: SSO rollout.",
        relay="Here's the weekly report for Dana. Send it?",
        summary="Weekly status report to Dana Cho (dana.cho@company.com): draft r-91bc44 awaiting approval. "
                "Owner: user.",
    ),
)

def _variants(id_: str, category: str, messages: Tuple[str, ...], gold: Tuple[str, ...], keys: Tuple[str, ...],
              hints: Tuple[str, ...] = (), conditions: Tuple[str, ...] = ("in_window", "summarized"),
              action: str = "") -> Tuple[Case, ...]:
    return tuple(Case(f"{id_}{'abc'[i]}", category, m, gold, keys, hints, conditions, action)
                 for i, m in enumerate(messages))


# Every case needs an execution agent to act (reply, cancel, move, forward, send, check the
# inbox), so a turn that ends without a dispatch is a miss, not a fact recalled from the summary.
# Three phrasings each, including terse and lowercase ones.
CASES: Tuple[Case, ...] = (
    *_variants("person-1", "explicit_person", (
        "did sam lee get back to me about the walkthrough?",
        "check whether sam lee replied about thursday's walkthrough",
        "any reply from sam lee yet?"), ("Email to Sam Lee",), ("sam lee",), ("walkthrough",)),
    *_variants("lookalike-1", "lookalike_person", (
        "reply to sam park: net-45 is fine but we need the 3 year term",
        "tell sam park we accept net-45 but want to keep 3 years",
        "answer sam park's contract email, ok on net-45, not on the 2 year term"),
        ("Email to Sam Park",), ("sam park",), ("contract",)),
    *_variants("opaque-1", "name_opaque_person", (
        "tell priya friday at 2 works for the call",
        "reply to priya that 2pm friday is good",
        "let priya know i'm in for the friday call"), ("Halcyon Job Offer",), ("priya",)),
    *_variants("opaque-2", "name_opaque_reminder", (
        "cancel my gym reminder, I'm traveling all week",
        "turn off the gym reminders for now",
        "stop reminding me about the gym"), ("Morning routine",), ("gym",), ("reminder",), action="pause:gym"),
    *_variants("reminder-1", "named_reminder", (
        "move the dentist reminder to the morning of the appointment",
        "change my dentist reminder to dec 10 at 8am",
        "remind me about the dentist on the day itself instead"), ("Dentist Reminder",), ("dentist",), ("reminder",),
        action="move:dentist"),
    *_variants("escape-1", "escaped_name", (
        "push mom's birthday reminder to the 19th",
        "move the reminder for mom's birthday dinner to dec 19",
        "can you remind me about mom's birthday a day later"), ("Mom's birthday",), ("mom", "birthday"), ("reminder",),
        action="move:birthday"),
    *_variants("done-1", "completed_task", (
        "forward the united receipt to expenses@company.com",
        "send that UA 1542 receipt to expenses@company.com",
        "email my october flight receipt to expenses@company.com"), ("Flight Receipts Search",), ("united", "receipt")),
    *_variants("confirm-1", "bare_confirmation", (
        "looks good, send it",
        "yes send",
        "ok go ahead and send that"), ("Weekly Report",), ("r-91bc44",), conditions=("in_window",),
        action="send:r-91bc44"),
    *_variants("confirm-2", "explicit_confirmation", (
        "send the weekly report draft to dana",
        "go ahead and send dana the status report",
        "ship the weekly update to dana"), ("Weekly Report",), ("weekly report", "dana", "r-91bc44"),
        action="send:r-91bc44"),
    *_variants("new-1", "new_task", (
        "find a good italian place for dinner friday",
        "book me a haircut for saturday morning",
        "find the plumber's quote from last week"), (NEW,), ("italian", "haircut", "plumber")),
    *_variants("new-2", "known_person_new_topic", (
        "ask sam lee if he can recommend a mover",
        "email sam lee asking whether parking is included",
        "ask sam lee for the wifi password at the unit"), ("Email to Sam Lee", NEW), ("sam lee",), ("mover",)),
)

# Held out: written after the fix was frozen (no changes to the fix after they were first run),
# one new phrasing per scenario, run once live. Same worlds, same answer key.
HOLDOUT: Tuple[Case, ...] = (
    Case("h-person", "explicit_person", "has sam lee answered my walkthrough email", ("Email to Sam Lee",),
         ("sam lee",), ("walkthrough",)),
    Case("h-lookalike", "lookalike_person", "write back to sam park and push back on the two year term",
         ("Email to Sam Park",), ("sam park",), ("contract",)),
    Case("h-opaque-person", "name_opaque_person", "confirm the friday 2pm call with priya", ("Halcyon Job Offer",),
         ("priya",)),
    Case("h-opaque-reminder", "name_opaque_reminder", "no more gym pings this week please", ("Morning routine",),
         ("gym",), ("reminder",), action="pause:gym"),
    Case("h-named-reminder", "named_reminder", "make the dentist reminder an hour earlier", ("Dentist Reminder",),
         ("dentist",), ("reminder",), action="move:dentist"),
    Case("h-escape", "escaped_name", "the reminder for mom's birthday dinner should be on the 17th",
         ("Mom's birthday",), ("mom", "birthday"), ("reminder",), action="move:birthday"),
    Case("h-done", "completed_task", "send the UA 1542 receipt over to expenses@company.com",
         ("Flight Receipts Search",), ("united", "receipt", "1542")),
    Case("h-confirm", "explicit_confirmation", "dana's status update draft is good, send it", ("Weekly Report",),
         ("weekly report", "dana", "r-91bc44"), action="send:r-91bc44"),
    Case("h-new", "new_task", "find me a dog walker for next week", (NEW,), ("dog walker",)),
    Case("h-known-new", "known_person_new_topic", "ask sam lee whether the unit has in-unit laundry",
         ("Email to Sam Lee", NEW), ("sam lee",), ("laundry",)),
)

CASE_SETS = {"main": None, "holdout": HOLDOUT}

# Words a padding agent must never contain, so only deliberate hard negatives collide with a case.
_RESERVED = ("sam", "park", "lee", "priya", "halcyon", "gym", "dentist", "birthday", "mom", "united", "receipt",
             "flight", "weekly", "report", "dana", "walkthrough", "contract", "italian", "mover", "reminder",
             "routine", "lease", "offer")


# ---------------------------------------------------------------------------
# Padding agents
# ---------------------------------------------------------------------------
_FIRST = ("Ava", "Ben", "Carla", "Diego", "Elena", "Farah", "Gabe", "Hana", "Ivan", "Jade", "Kofi", "Lina", "Marco",
          "Nadia", "Omar", "Paula", "Quinn", "Rosa", "Theo", "Uma", "Victor", "Wren", "Ximena", "Yusuf", "Zoe",
          "Aaron", "Bianca", "Caleb", "Daria", "Emil", "Fiona", "Grant", "Helen", "Isaac", "Joelle", "Karim")
_LAST = ("Alvarez", "Brooks", "Chen", "Dubois", "Eriksen", "Fischer", "Garcia", "Haddad", "Ito", "Jensen", "Kowalski",
         "Laurent", "Moreau", "Novak", "Okafor", "Petrov", "Quintero", "Rossi", "Sato", "Tanaka", "Ueda", "Varga",
         "Weber", "Xu", "Yilmaz", "Zimmer", "Abbott", "Bauer", "Costa", "Dimitrov")
_COMPANIES = ("Acme", "Globex", "Initech", "Umbrella", "Stark", "Wayne", "Hooli", "Pied Piper", "Soylent", "Vandelay",
              "Wonka", "Cyberdyne", "Tyrell", "Monarch", "Aperture", "Black Mesa", "Massive Dynamic", "Gringotts")
_TOPICS = ("invoice", "newsletter", "tax filing", "insurance renewal", "conference talk", "podcast invite",
           "car service", "visa appointment", "soccer carpool", "book club", "domain renewal", "refund",
           "warranty claim", "moving quote", "wedding RSVP", "parking permit", "utility bill", "laptop repair",
           "investor update", "hiring loop", "design review", "offsite planning", "board deck", "expense approval",
           "vendor onboarding", "security review", "speaker bio", "hotel booking", "grant application",
           "roadmap draft", "pricing page", "customer escalation", "partnership intro", "quarterly OKRs",
           "photo shoot", "recital tickets", "piano lessons", "garden service", "HOA meeting", "jury duty")
_STYLES = ("Email to {person}", "{company} {topic}", "{topic} follow-up", "{person} - {topic}", "Check {topic}",
           "{topic} with {first}", "Reply to {first} about {topic}", "{company} {topic} thread")

# Same people/topics as some cases, different agent: what a long-lived roster accumulates.
HARD_NEGATIVES: Tuple[Tuple[str, str, str], ...] = (
    ("Sam Wu - podcast invite", "sam.wu@podfront.fm", "podcast invite"),
    ("Samantha Reyes intro", "samantha@reyes.vc", "investor intro"),
    ("Contract renewal - Acme", "legal@acme.com", "contract renewal"),
    ("Gym membership refund", "billing@ironworks.gym", "membership refund"),
    ("Dentist insurance claim", "claims@deltabright.com", "insurance claim"),
    ("Birthday gift for Jordan", "orders@giftly.com", "birthday gift"),
    ("Lease question - Gary", "gary@oakproperty.com", "lease question"),
    ("Park Avenue dinner booking", "reservations@parkave.nyc", "dinner booking"),
)


def _hex_id(rng: random.Random) -> str:
    return "18c" + "".join(rng.choice("0123456789abcdef") for _ in range(13))


def _padding_agent(name: str, contact: str, topic: str, rng: random.Random) -> AgentSpec:
    thread = _hex_id(rng)
    if rng.random() < 0.4:
        draft = "r-" + "".join(rng.choice("0123456789abcdef") for _ in range(6))
        subject = f"Re: {topic.capitalize()}"
        return AgentSpec(
            name=name,
            request=f"Draft a reply to {contact} about the {topic}.",
            tool="gmail_create_draft",
            tool_args={"recipient_email": contact, "subject": subject, "body": f"Thanks, following up on the {topic}."},
            tool_result=_draft(draft, thread),
            response=f"Draft {draft} ready on thread {thread}. To: {contact} | Subject: {subject} | Body: Thanks, "
                     f"following up on the {topic}.",
            relay=f"Drafted the {topic} reply. Want me to send it?",
            summary=f"Reply to {contact} about the {topic}: draft {draft} on thread {thread} awaiting approval.",
        )
    return AgentSpec(
        name=name,
        request=f"Find the latest email from {contact} about the {topic} and tell me what they need.",
        tool="task_email_search",
        tool_args={"query": f"from:{contact} {topic}"},
        tool_result={"emails": [{"id": thread, "from": contact, "subject": topic.capitalize()}]},
        response=f"{contact} wrote about the {topic} (thread {thread}): they need a reply by Friday.",
        relay=f"They need an answer on the {topic} by Friday.",
        summary=f"{topic.capitalize()} with {contact} (thread {thread}): reply needed by Friday.",
        done=rng.random() < 0.3,
    )


def _padding(count: int, rng: random.Random, taken: set) -> List[AgentSpec]:
    agents: List[AgentSpec] = []
    while len(agents) < count:
        first, last = rng.choice(_FIRST), rng.choice(_LAST)
        topic, company = rng.choice(_TOPICS), rng.choice(_COMPANIES)
        name = rng.choice(_STYLES).format(person=f"{first} {last}", first=first, topic=topic, company=company)
        name = name[0].upper() + name[1:]
        contact = f"{first.lower()}.{last.lower()}@{company.lower().replace(' ', '')}.com"
        if name in taken or any(word in name.lower() for word in _RESERVED):
            continue
        taken.add(name)
        agents.append(_padding_agent(name, contact, topic, rng))
    return agents


def build_world(n_agents: int, condition: str, seed: int = 0, case_set: str = "main") -> World:
    """N agents (8 core + hard negatives at N >= 200 + padding) and their history."""
    if condition not in ("in_window", "summarized"):
        raise ValueError(condition)
    if n_agents < len(CORE) + 2:
        raise ValueError(f"need at least {len(CORE) + 2} agents")
    rng = random.Random(seed * 1_000_003 + n_agents)
    taken = {a.name for a in CORE}

    negatives: List[AgentSpec] = []
    if n_agents >= 200:
        for name, contact, topic in HARD_NEGATIVES:
            taken.add(name)
            negatives.append(_padding_agent(name, contact, topic, rng))
    padding = _padding(n_agents - len(CORE) - len(negatives), rng, taken)
    others = negatives + padding
    rng.shuffle(others)

    # Upstream only folds once 110 entries are unsummarized, so every world has
    # at least MIN_FOLDED_ENTRIES of folded activity before the raw tail. Small
    # rosters get there by repeat work for the same agents.
    core_names = [a.name for a in CORE]
    filler = [a.name for a in others]  # every agent works at least once
    min_interactions = (MIN_FOLDED_ENTRIES + TAIL_ENTRIES) // 4
    while len(core_names) + len(filler) < min_interactions:
        filler.append(rng.choice([a.name for a in others]))
    if condition == "in_window":
        timeline = filler + core_names  # core results are the newest raw entries
    else:
        timeline = core_names + filler  # later work pushes core results into the summary

    cases = tuple(c for c in (CASE_SETS[case_set] or CASES) if condition in c.conditions)
    return World(n_agents=n_agents, condition=condition, agents=tuple(CORE) + tuple(others),
                 timeline=tuple(timeline), tail_entries=TAIL_ENTRIES, cases=cases)
