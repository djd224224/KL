"""INFO-RISK GATE: one screen for every automatic way into the IMM (Jack
2026-12-03: "Build P1 and P3", P1 of the hand-intervention study).

THE QUESTION. Who decides the outcome, and when? A market that ONE PERSON OR
ONE OFFICE DECIDES, AT A TIME OF ITS OWN CHOOSING -- a run or a drop-out, an
endorsement, a pick for a post, an executive act, a court's ruling, a
regulator's approval, a company's launch, a player's next team, an
appearance, one named member's own vote (Jack 2026-12-11: "who will vote for
the farm bill ... is determined by 1 person so should be off"), a release of
records an office holds (Jack 2026-12-21, the DOJ's Epstein files) -- is known first by whoever decides it and lands as one jump the
bot cannot see coming. It is HELD out of automatic admission and goes on
Jack's weekly list; his keep puts one back. Everything else stays open to the
families that admit it: a number someone publishes (a statistic, a price, a
count), a public vote or a legislature's process (Jack 2026-11-06 and his
11/30 "Yes keep quoting" of five bills under the 3h news pause), a game or a
ceremony, a broadcast, a decision made at a set time (a meeting, an awards
night).

WHY ONE SCREEN. Before this, five screens answered the question five ways,
each on part of the text: the Politics family's insider words (on the rules,
Politics only), the elections' one-person words (event titles, not-a-vote
rows only), the family watch's one-off insider words (titles, one-off and
custom series only), the wave tools' INFO_RISK words (series titles), plus
hand cut lists. On the series Jack stopped or questioned as news-driven since
July, the union of those screens on Kalshi's titles flagged 2 of 18
(study 2026-12-03). This reads every paying market's rules, the events'
titles and the series' title, with Kalshi's strike shape, and every path
asks it the same way.

Every class below is one Jack has already decided; the comment names the
decision. A class he has not decided stays open (the 3h news pause and the
bot's own defenses still apply): this screen encodes his calls, it does not
make new ones.

    python imm_info_risk.py KXFOO [KXBAR ...]   # verdicts, read live (no write)
    python imm_info_risk.py --sweep [--dry]     # every programmed series -> the verdict file
    python imm_info_risk.py --held              # the series held now, with their $/day
"""
import hashlib
import inspect
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Tuple

from replace_retry import replace_retry

VERSION = 1
VERDICTS_FILE = "info_risk_verdicts.json"      # in incentive_mm.STATUS_DIR
RECHECK_DAYS = 7.0          # a verdict is re-read this often (new markets, new terms)
MAX_RULES = 40              # distinct rules texts read per series

HOLD = "hold"
OPEN = "open"

# ---------------------------------------------------------------- the classes
# HOLD: one person or office decides, at a time of its choosing. Each pattern
# is a decision Jack made; the comment is its source.
_HOLD_CLASSES: Tuple[Tuple[str, str, str], ...] = (
    # ONE PERSON DECIDES (Jack 2026-12-02: "yes pull it out, and fix root
    # issue", KXRINERDROPOUT) -- runs, drops out, seeks, quits, resigns
    ("runs or quits",
     r"\b(run(?:s|ning)?\s+(?:for|again)|(?:presidential|senate|mayoral|re-?election|"
     r"governor\w*)\s+(?:run|bid)|enter\w*\s+the\s+race|drop(?:s|ped|ping)?\s+out|"
     r"withdraw\w*\s+from|suspend\w*\s+(?:\w+\s+)?campaign\w*|conced\w*|resign\w*|"
     r"step(?:s|ped|ping)?\s+down|leav(?:e|es|ing)\s+(?:office|the\s+race|the\s+party|"
     r"(?:his|her|their)\s+(?:post|role|job|position))|announc\w*\s+(?:a|an|his|her|their)?\s*"
     r"(?:run|candidacy|bid|campaign|retirement)|seek\w*\s+(?:a|another|re-?election|"
     r"(?:a\s+)?(?:second|third|fourth|fifth)\s+term)|retire\w*\s+(?:from|before|by|in))\b",
     "2026-12-02 ONE PERSON DECIDES"),
    # ENDORSEMENTS (Jack 2026-11-26 block, c87834c; 12/02 Macron)
    ("endorsement", r"\bendors\w*", "2026-11-26 endorsement block"),
    # PERSONNEL PICKS (Politics family 2026-11-06: chairs, ranking members,
    # leaders, nominees; KXNEXTSPEAKER 11/09; single-nominee confirmations
    # 12/02 "Yes, block all 10"; KXNFLNEXTTEAM's custom insider test 10/25;
    # the P2 proposal's QUOTE calls 12/03, "Why P1 first": a player traded
    # (KXNFLTRADE), an office's "X of the Year" (KXTIMECEO: "Will TIME name
    # Sundar Pichai CEO of the Year?", named whenever TIME chooses); the
    # QUOTE trials' dry run 12/04: a player's next club (KXJOINCLUB))
    ("a pick for a post",
     r"\b(ranking member|committee assignments?|assigned to the (?:\w+\s+){0,6}?committee|(?:next|new)\s+(?:speaker|chair\w*|leader|ceo|coach|manager|"
     r"commissioner|director|secretary|head|president of|governor of the)|"
     r"who will (?:be|become) (?:the\s+)?(?:next\s+)?(?:speaker|chair\w*|leader|ceo|"
     r"coach|commissioner|nominee for|pick for|secretary|ambassador|director)|"
     r"nominat\w*\s+(?:as|to\s+be|for\s+(?:the\s+)?(?:position|post|role|seat|"
     r"supreme court|fed|federal reserve|secretary|attorney general|ambassador))|"
     r"(?:will|to)\s+nominate\b|appoint\w*|hire[sd]?\b|fired\b|be\s+fired|"
     r"confirm(?:ed|ation)?\s+as|senate confirms?\s+(?:\S+\s+){1,4}as|to the position of|"
     r"(?:ceo|coach(?:es)?|manager|chair\w*|commissioner|secretary|director)s?\s+(?:out|leav\w*|"
     r"depart\w*|exit\w*)|out as\b|depart\w*\s+(?:from|as)|cabinet\s+(?:member|secretary)\s+"
     r"(?:leave|out|depart)\w*|next (?:team|club)|trade[ds]?\s+to|sign\w*\s+with|"
     r"(?:be|is|was|gets?|getting)\s+traded|(?:person|ceo|businessperson|entertainer|icon|"
     r"kid|hero|newsmaker)s?\s+of\s+the\s+year)\b",
     "2026-11-06 Politics rule; 2026-11-09 KXNEXTSPEAKER; 2026-12-02 confirmations; "
     "2026-10-25 custom insider test; 2026-12-03 P2's QUOTE calls; "
     "2026-12-04 QUOTE trials' dry run"),
    # EXECUTIVE ACTS (Politics 2026-11-06: orders, tariffs, vetoes, pardons,
    # emergencies; KXEOWEEK 9/07; bills-signed counts 12/02)
    ("an executive act",
     r"\b(executive (?:orders?|actions?)|\beos?\b\s+(?:this|next|signed)|proclamation|"
     r"presidential actions?|"
     r"pardon\w*|commut\w*|vetoe?s?\b|vetoed|martial law|(?:declare\w*|declaration of)\s+"
     r"(?:a\s+|an\s+)?(?:national\s+)?emergenc\w*|invok\w*\s+the|tariffs?\s+(?:of|on)\b|"
     r"impose\w*\s+(?:a\s+)?tariffs?|sanction\w*\s+on|bills\s+signed|signs?\s+(?:above|at least|"
     r"more than|over|fewer than|below|exactly)\s+\d+\s+bills|special\s+(?:legislative\s+)?"
     r"sessions?|calls?\s+a\s+special)\b",
     "2026-11-06 Politics rule; 2026-09-07 KXEOWEEK; 2026-12-02 bills signed / special session"),
    # IMPEACHMENT (Jack 2026-11-06: "stop quoting KXIMPEACH" -- one House
    # vote, or the news it is coming, moves every strike at once)
    ("an impeachment", r"\bimpeach\w*", "2026-11-06 KXIMPEACH"),
    # COURT RULINGS and REGULATORS' APPROVALS (Politics 2026-11-06)
    ("a court's ruling",
     r"\b(court of appeals|circuit court|district court|injunction|unconstitutional|"
     r"struck down|strike[s]? down|invalidat\w*|vacat\w*\s+(?:the|a)|rules?\s+(?:that|in favor|"
     r"against)|supreme court\s+(?:rule\w*|decid\w*|overturn\w*|uphold\w*)|indict\w*|"
     r"charged\s+with|convict\w*\s+(?:of|on)|sentenc\w*\s+to|arrest\w*)\b",
     "2026-11-06 Politics rule"),
    ("a regulator's call",
     r"\b(approv\w*\s+by\s+the\s+(?:fda|fcc|ftc|sec|ferc|nrc|faa|doj|eu|commission)|"
     r"(?:fda|fcc|ftc|sec|faa|ferc)\s+approv\w*|regulators?\s+approv\w*|antitrust\s+approv\w*)\b",
     "2026-11-06 Politics rule"),
    # APPEARANCES AND MEETINGS (KXPUBLICTALARICO 10/09; the family watch's
    # one-off insider words 10/22: meet, visit, summit, talks; the 11/08
    # wave review: KXTRUMPMEETM, KXLAGOVISITCOUNT; the QUOTE trials' dry run
    # 12/04: a performer picked for a show, KXPERFORMSUPERBOWL)
    ("an appearance or meeting",
     r"\b(seen in public|appear\w*\s+(?:in public|with|at)|meet\w*\s+(?:with|in\s+person)|"
     r"(?:will|to)\s+meet\b|visit\w*\s+(?:to\s+)?(?:the|a|an|[A-Z])|summit\s+with|talks\s+with|"
     r"phone\s+call\s+with|attend\w*\s+(?:the|a)\s+(?:funeral|wedding|inauguration|summit)|"
     r"perform\w*\s+at\s+(?:the\s+)?(?:[\w'.\-]+\s+){0,8}?(?:show|festival|ceremony|"
     r"inauguration|concert|awards|halftime)|headlin\w*\s+(?:the\s+)?(?:[\w'.\-]+\s+){0,6}?"
     r"(?:show|festival))\b",
     "2026-10-09 KXPUBLICTALARICO; 2026-10-22 one-off insider words; 2026-11-08 wave review; "
     "2026-12-04 QUOTE trials' dry run"),
    # DEALS AND ACTS OF STATE (family watch 10/22: deal, agree, ceasefire,
    # declare; Politics 11/06: coalitions; P2's QUOTE calls 12/03: two
    # parties agreeing a contract -- KXMLBCBA, "agree to any new CBA"; the
    # QUOTE trials' dry run 12/04: what a deal reached includes, KXMLBCBATERMS
    # "reach a new CBA that includes"; a team sold, KXMLBTEAMSALE)
    ("a deal or an act of state",
     r"\b(ceasefire|cease-fire|peace (?:deal|agreement|treaty)|trade (?:deal|agreement)|"
     r"nuclear deal|sign\w*\s+(?:a|an|the)\s+(?:deal|agreement|treaty|accord)|"
     r"(?:reach|strike)\w*\s+(?:a|an|the)\s+(?:new\s+)?(?:deal|agreement|contract|cba|"
     r"treaty|accord|settlement)|(?:team|club|franchise)\s+(?:\w+\s+){0,2}?(?:be|is|was|gets?|"
     r"getting)\s+sold\b|"
     r"agree\w*\s+(?:to|on)\s+(?:a|an|the|any)\s+(?:new\s+)?(?:deal|agreement|contract|cba|"
     r"treaty|accord|settlement)|collective\s+bargaining\s+agreement|\bcba\b|"
     r"recogni[sz]\w*\s+(?:the\s+)?"
     r"(?:state|independence|sovereignty)|declar\w*\s+war|invad\w*|military (?:strike|action)|"
     r"strikes?\s+(?:on|against)\s+[A-Z]|coalition\s+(?:government|agreement)|"
     r"form\w*\s+(?:a|the)\s+government)\b",
     "2026-10-22 one-off insider words; 2026-11-06 Politics rule; 2026-12-03 P2's QUOTE calls; "
     "2026-12-04 QUOTE trials' dry run"),
    # A COMPANY'S OR AN ARTIST'S CALL (family watch 10/22: launch, release,
    # unveil, acquire, merge, IPO; KXFEATURE 11/12; KXCEONVDA's CEO leaving;
    # P2's QUOTE calls 12/03: a company shipping a product, KXOAIPERSONALAGENT
    # "When will OpenAI release a personal AI agent?"; the QUOTE trials' dry
    # run 12/04: a company's price, KXGPTCOST "Will OpenAI increase the cost
    # of ChatGPT?", and where it runs its service, KXWAYMOCITY "Will Waymo
    # operate ride-hailing in Toronto?")
    ("a company's or an artist's call",
     r"\b(launch\w*|unveil\w*|announc\w*\s+(?:a|an|the|its|his|her|their)\s+(?:new|next|"
     r"release|album|tour|product|partnership|deal|acquisition|merger)|acquir\w*|"
     r"acquisition of|merge[rds]?\s+with|\bipo\b|go(?:es)? public|file[sd]?\s+for\s+"
     r"(?:an\s+)?ipo|who will be featured|featur\w*\s+on\s+(?:the|his|her|their)\s+(?:album|"
     r"song|track)|surprise (?:album|release)|(?:release|ship|roll\w*\s+out|debut)\w*\s+(?:a|an|"
     r"the|its|his|her|their)\s+(?:[\w-]+\s+){0,3}?(?:agent|product|feature|app|device|phone|"
     r"headset|glasses|chip|robotaxi|vehicle|console)\b|release\w*\s+(?:a|an|the|his|her|their)\s+"
     r"(?:new\s+)?(?:album|single|song|mixtape|ep|trailer|model)|delist\w*|bankruptc\w*|"
     r"(?:increase|raise|lower|cut|reduce|hike)[sd]?\s+the\s+(?:cost|price)\s+of\b(?!\s+living)|"
     r"operat\w*\s+(?:commercial\s+)?(?:[\w-]+\s+){0,3}?ride-?hailing)\b",
     "2026-10-22 one-off insider words; 2026-11-12 KXFEATURE; 2026-12-03 P2's QUOTE calls; "
     "2026-12-04 QUOTE trials' dry run"),
    # PRE-TAPED OR JUDGED TV (the 11/08 wave review: KXTHEVOICE) -- decided
    # before the broadcast by people who know
    ("pre-taped or judged TV",
     r"\b(the voice|american idol|survivor|the bachelor\w*|big brother|dancing with the stars|"
     r"(?:is\s+)?eliminated|elimination)\b",
     "2026-11-08 wave review"),
    # A RELEASE OF RECORDS (Jack 2026-12-21, of KXDOJEPSTEINLIST, auto-enrolled
    # 12/19 and quoted all day: "Should move to nights only and fix root
    # issue"): files, records or documents an office holds and makes public
    # when it chooses -- "Will the Justice Department release more Epstein
    # files?" (KXDOJEPSTEINFILES), "Who will be named in Epstein files released
    # in 2026?" (KXEPSTEINLIST), "named ... in records ... publicly released by
    # the U.S. Department of Justice" (KXDOJEPSTEINLIST), "When will Trump
    # release more UFO files?" (KXUAPFILES). The office knows the day and what
    # is in them, and every name moves in the one jump. All four read "open:
    # no one person or office decides it" before this class. Last in the
    # list, so no verdict another class already gave changes its label. A
    # release at a set date stays open (the "scheduled" exemption below); a
    # report, data or minutes someone publishes are not records it holds back.
    ("a release of records",
     r"\b(?:(?:releas(?:e|es|ed|ing)|declassif\w+|unseal\w*|disclos(?:e|es|ed|ing))\s+"
     r"(?:(?:more|new|any|the|all|additional|further|its|their|his|her|previously\s+"
     r"unreleased)\s+)*(?:[\w'.-]+\s+){0,3}?"
     r"(?:files?|records?|documents?|tapes?|transcripts?|footage|memos?|emails?|logs?)\b|"
     r"(?:files|records|documents|tapes|transcripts|footage|memos|emails|logs)\b"
     r"[^.?!]{0,80}?\b(?:(?:publicly\s+)?released|made\s+public|declassified|unsealed)\b)",
     "2026-12-21 a release of records (KXDOJEPSTEINLIST)"),
    # CALLING AN ELECTION (Jack 2026-12-28: "Yes on all 3", to "Block both snap
    # elections? ... Our risk file wrongly marks them as not decided by one
    # person"): a head of government calls, announces or triggers a snap, early
    # or extraordinary election -- "Will Greece call an early election before Mar
    # 1, 2027?" (KXSNAPELECTIONGRC), "... that an extraordinary general election
    # to the Senedd is called" (KXWALESSNAPPROV) -- or picks the day of the next
    # one ("Will Serbia call its presidential election before ...", which Jack
    # left out of the election family on 9/28). They read "open: a public vote"
    # on the word election, or "a legislature's process" on their rules. Not the
    # vote's result, and not a race CALLED by a newsroom ("Will AP call the 2026
    # Texas U.S. Senate election", "Will the election be called on election
    # day?"): those take "the" and no snap word. Last in the list, as above.
    ("calling an election",
     r"\b(?:(?:call|announc|trigger|hold)\w*\s+(?:for\s+)?(?:an?\s+|the\s+|its\s+|their\s+)?"
     r"(?:new\s+|next\s+)?(?:snap|early|extraordinary)\s+(?:[\w.-]+\s+){0,3}?elections?|"
     r"there\s+be\s+an?\s+(?:snap|early|extraordinary)\s+(?:[\w.-]+\s+){0,3}?elections?|"
     r"(?:snap|early|extraordinary)\s+(?:[\w.-]+\s+){0,3}?elections?\b[^.?!]{0,80}?"
     r"\b(?:is|are|be|gets?)\s+(?:called|announced)|"
     r"call(?:s|ed|ing)?\s+(?:an|its|their)\s+(?:next\s+|new\s+)?(?:[\w.-]+\s+){0,2}?elections?|"
     r"will\s+an?\s+(?:new\s+)?(?:[\w.-]+\s+){0,2}?elections?\s+be\s+called)\b",
     "2026-12-28 snap elections (KXSNAPELECTIONGRC, KXSNAPELECTIONMYS)"),
)
HOLD_CLASSES = tuple((label, re.compile(p, re.I), src) for label, p, src in _HOLD_CLASSES)
# classes whose words are names in a strike label (a show, a company, an album)
_NAME_CLASSES = frozenset({"pre-taped or judged TV", "a company's or an artist's call"})

# OPEN: decided in the open, or at a set time. Checked BEFORE the hold words:
# a public process uses the same verbs ("nominee", "announced as the winner").
_LEGISLATURE_RE = re.compile(
    # the Politics family's process words (2026-11-06), kept on Jack's 11/30
    # "Yes keep quoting" of five bills under the 3h pause. "Bill" before a
    # capitalised word is a first name, not a bill (Bill Gates, Bill Clinton:
    # KXDOJEPSTEINLIST 2026-12-21, which the Politics family took on that word)
    r"\b((?!(?-i:Bill)\s+(?-i:[A-Z][a-z]))bills?|laws?|legislation|legislatures?|"
    r"(?-i:Acts?)|enact\w*|repeal\w*|"
    r"codif\w*|statehood|compact|filibuster|cloture|constitutional amendment|"
    r"amend(?:s|ed|ing)? the constitution|ratif\w*|"
    r"judges? (?:are |is |were |was )?confirmed|passe[sd]? (?:the\s+)?(?:house|senate))\b", re.I)
_VOTE_RE = re.compile(
    r"\b(wins?|won|winner|elected|elections?|seats?|majority|control of|votes?|"
    r"vote share|margin|referend\w*|ballot measures?|primary|primaries|caucus\w*|runoff|"
    r"popular vote|electoral)\b", re.I)
_COMPETITION_RE = re.compile(
    r"\b(game|match|matchup|fight|bout|race|grand prix|tournament|championship|cup|"
    r"playoffs?|super bowl|world series|finals?|season|league|standings|mvp|"
    r"rookie of the year|cy young|heisman|ballon d'or|medal\w*|olympic\w*|"
    r"points|yards|touchdowns|goals|scores?|wins?\s+(?:the|a)\s+\w+)\b", re.I)
_AWARDS_RE = re.compile(
    r"\b(oscars?|academy awards?|grammys?|emmys?|golden globes?|tonys?|baftas?|"
    r"critics'? choice|sag awards?|mtv|billboard music awards|ama|cmas?|vmas?|"
    r"awards?\s+(?:ceremony|show|night)|nominations?\s+(?:for|at)\s+the|"
    r"nominated for (?:a|an|the)\s+\w*\s*(?:award|oscar|grammy|emmy|golden globe|tony)|"
    r"[a-z]+\s+awards)\b", re.I)
_SCHEDULED_RE = re.compile(
    # a decision or reveal at a set time: a meeting, a ceremony, a broadcast,
    # a show, a publication date
    r"\b(at (?:its|the|their) (?:\w+\s+){0,3}meeting|fomc|rate decision|policy decision|"
    r"ceremony|halftime show|keynote|during (?:the|his|her|their)|state of the union|"
    r"press conference on|earnings call|on (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
    r"\w*\.? \d{1,2},? \d{4})\b", re.I)
_WINDOW_RE = re.compile(
    # the answer can land any day in a window -- or on the day someone
    # announces it ("performs at (or it is announced that they will perform
    # at) the ... Halftime Show": KXPERFORMSUPERBOWL, 2026-12-04)
    r"\b(after issuance and before|before (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*|"
    r"it is (?:officially\s+)?announced that|"
    r"before \d{4}|by (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\.? \d|"
    r"by (?:the )?end of|at any time|this (?:week|month|year)|next (?:week|month)|"
    r"in (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w* \d{4})\b", re.I)
_EVENT_OCCURS_RE = re.compile(r"\bif (?:this|the) event occurs|after the event occurs|"
                              r"if the \w+ (?:is|are) (?:enacted|signed|announced|named)", re.I)
_SUB_BEFORE_RE = re.compile(r"^\s*(?:before|by|after listing)\b", re.I)
# ONE MEMBER'S VOTE (Jack 2026-12-11: "why is 'who will vote for the farm bill'
# quoting? that is determined by 1 person so should be off"): a market whose
# strike label is the one person whose own vote decides it -- "Will X vote for
# the farm bill?", "If X votes for Hakeem Jeffries", "If X formally dissented".
# Read on the markets' titles and rules with their labels taken out (_unlabel
# writes " X "), so it is the label's own vote: a count of votes, a ballot
# measure, a party's or a country's vote never has the label as the voter.
_MEMBER_VOTE_RE = re.compile(
    r"\b(?:will\s+(?-i:X)\s+(?:vote|dissent|abstain)|"
    r"if\s+(?-i:X)\s+(?:formally\s+)?(?:votes?|voted|dissent\w*|abstain\w*))\b", re.I)
# A ROLL-CALL COUNT (Jack 2026-12-15: "going forward, dont quote markets with
# this shape KXJEFFRIESDEFECT, KXJEFFRIESVOTES as too much insider
# information"): a number struck on how many members of a legislature, a
# caucus or a conference vote one way on one vote -- "the number of
# Democratic Representatives who vote for a candidate other than Hakeem
# Jeffries ... on the first roll call for Speaker", "the number of votes cast
# for Hakeem Jeffries on the first roll call", "the number of Senators voting
# Yea on the farm bill", "the number of Knesset members voting in favor of the
# government". The members and their whips know the count before the vote,
# and the strikes near it turn on a few members' own choices. Read on Kalshi's
# rules and titles (labels out), for a numeric series in a political category
# only: a vote share, a turnout, the popular vote or a count of confirmations
# is no member's roll call; a pass or fail of the same vote ("elected Speaker
# on the first ballot", a bill that passes) is not a count and stays open.
_ROLL_CALL_COUNT_RE = re.compile(
    r"\bnumber of (?:"
    # the members, counted as they vote
    r"(?:[\w'.-]+\s+){0,2}?(?:representatives|senators|members|deputies|MPs|lawmakers|"
    r"legislators|delegates|councill?ors|council\s?members|democrats|republicans)\s+"
    r"(?:who\s+)?vot(?:e|es|ed|ing)\b|"
    # the votes or ballots, counted on one roll call, caucus or conference
    # ballot, investiture or confidence vote
    r"(?:[\w'.-]+\s+){0,2}?(?:votes?|ballots?)\b[^.]{0,160}?\b(?:roll[- ]?call|"
    r"caucus\s+(?:vote|election|ballot)|conference\s+(?:vote|election|ballot)|investiture|"
    r"confidence\s+vote|vote\s+of\s+(?:no[- ])?confidence))|"
    # the count as the strike itself: "If 60 to 100 members of the Senate vote
    # Yea" (KXSENATETARIFFCOUNT, its label taken out: "If X members of ...")
    r"\b(?:representatives|senators|members|deputies|MPs|lawmakers|legislators)\s+"
    r"(?:of\s+the\s+[\w.]+(?:\s+[\w.]+){0,3}?\s+)?vot(?:e|es|ed|ing)\s+"
    r"(?:yea|nay|aye|in\s+favou?r)\b", re.I)
# A COMPANY'S EARNINGS DATE (Jack 2026-12-26 on KXMETAEARN, "Will Meta Platforms
# release Q4 FY2026 earnings the week ending Jan 29, 2027?": "it's realtime
# pickoff adverse selection", "don't quote this shape again"): WHEN a company
# releases its results, holds its call or files its 10-Q / 10-K, or whether it
# puts the day off. The company picks the day and posts it when it likes, and one
# post settles every week of the event. incentive_mm never quotes this class, the
# nights family included (earnings_date_series reads this label). What it reports
# (EPS, revenue, a KPI) and what is said on the call are not the date. Read on
# the titles and the rules, before the numeric "measure" exemption.
EARNINGS_DATE_KIND = "a company's earnings date"
_EARNINGS_DATE_RE = re.compile(
    r"\bearnings\s+(?:release\s+|report\s+|call\s+|announcement\s+)?date\b|"
    r"\b10-?[QK](?:/10-?[QK])?\s+filing\s+date\b|"
    r"\b(?:releases?|reports?|announces?|publish(?:es)?)\s+(?:its\s+|their\s+)?"
    r"(?:(?:Q[1-4]|FY\s?\d+|\d{4}|fiscal|(?:first|second|third|fourth)[- ]quarter|quarterly|"
    r"annual|full[- ]year)\s+){0,4}(?:earnings|results)\s+(?:in\s+)?"
    r"(?:the\s+week|before|by|between|on\s+or\s+before)\b|"
    r"\bearnings\s+(?:release|report)\b[^.]{0,60}?\bfirst\s+made\s+public\s+"
    r"(?:between|before|by|on)\b|"
    r"\bfiles?\s+(?:its\s+|their\s+|the\s+)?(?:(?:Q[1-4]|FY\s?\d+|\d{4}|Form|annual|"
    r"quarterly)\s+){0,4}10-?[QK]\b|"
    r"\b(?:delays?|postpones?)\s+(?:its\s+|their\s+)?(?:Q[1-4]\s+)?(?:FY\s?\d+\s+)?"
    r"earnings\b|"
    r"\bearnings\s+(?:call|release|report)\s+(?:is\s+|will\s+be\s+)?(?:postponed|delayed)\b",
    re.I)
_ROLL_CALL_CATS = frozenset({"Elections", "Politics", "World"})
# A PLAYER PLAYS OR SITS (Jack 2026-12-16 on KXNCAAFCOMPETE, auto-enrolled that
# day: "dont quote. 1 person decides this, adverse selection"): whether one
# named athlete takes part -- competes in a game, a match, a tournament or a
# fight, plays for a team, plays tonight or again, starts or is in the
# starting lineup, makes a debut or a first start, plays a next game after an
# injury, rejoins a tour. The player, the coach or the team decides it (an
# opt-out, an injury, a depth chart) and knows first; that the game is played
# on a field does not make the field decide who plays in it. Read on the
# markets' titles and rules (and the events' titles) of a Sports or Esports
# series. _PLAYER_TAKES_PART_RE's words have a person for their subject; they
# hold unless a strike names a team. _PLAYER_PLAYS_IN_RE's ("plays in a game",
# "plays for the team") also fit a team or a game ("selected to play in a bowl
# game", "maps played in the match"), so they hold only where a strike names a
# person (_ATHLETE_STRIKE_KEYS). A team's qualifying or schedule, and what a
# player does once in the game (points, yards, a win, a finish), stay open
# (audit 2026-12-16: Kalshi's 149,732 open non-parlay markets).
_PLAYER_TAKES_PART_RE = re.compile(
    r"\b(?:compet(?:e|es|ed|ing)\s+in\b|"
    r"(?:take|takes|took)\s+at\s+least\s+one\s+snap|"
    r"start(?:s|ed)?\s+(?:the\s+game|for)\b|(?:in|on)\s+the\s+starting\s+(?:batting\s+)?lineup|"
    r"listed\s+as\s+the\s+starting\s+\w+|first\s+start\b|next\s+(?:game|match)\s+played|"
    r"(?:make|makes|made)\s+(?:his|her|their)\s+(?:[\w-]+\s+){0,2}?debut|"
    r"fight\s+again\b|rejoin\w*)", re.I)
_PLAYER_PLAYS_IN_RE = re.compile(
    r"\bplay(?:s)?\s+(?:in\s+(?:a|an|any|the|his|her|their)\b|for\s+(?:a|an|any|the)\b|"
    r"tonight\b|today\b|again\b)", re.I)
_ATHLETE_STRIKE_KEYS = ("athlete", "player", "competitor", "fighter", "golfer", "driver")
_NUMERIC_STRIKES =frozenset({"greater", "greater_or_equal", "less", "less_or_equal", "between"})
_WHO_STRIKE_KEYS = ("person", "company", "entity", "candidate", "nominee", "name", "player",
                    "team", "artist", "song", "album",
                    "subject")       # KXDOJEPSTEINLIST 2026-12-21: {"Subject": a person}
# a WINDOWED mention (Jack 2026-10-13: "dont include things like KXTRUMPSAY /
# -COMPANY / -MONTH ... that run a week or month with no broadcast to stop
# before"): one person says it, any day in the window
_SAY_RE = re.compile(r"\b(?:say|says|said|mention\w*)\b", re.I)
_WHO_OPEN_CATS = frozenset({"Elections", "Entertainment"})
_MENTION_WINDOW_RE = re.compile(
    r"\b(this|next|each|every) (week|month)\b|\bweekly\b|\bmonthly\b|"
    r"\bin (january|february|march|april|may|june|july|august|september|"
    r"october|november|december)\b", re.I)


def _labels(m: dict) -> List[str]:
    """A market's strike labels -- the name of the song, the person, the
    measure or the topic it is about -- longest first. They are names, not
    the question: "Survivor" is a TV show searched on Google, "Prohibit
    Partial Veto ... Amendment" a ballot measure (study 2026-12-03)."""
    out = [str(m.get(k) or "").strip() for k in ("yes_sub_title", "no_sub_title")]
    out += [str(v).strip() for v in (m.get("custom_strike") or {}).values()]
    return sorted({x for x in out if len(x) >= 3}, key=len, reverse=True)


def _unlabel(text: str, labels: List[str]) -> str:
    for lb in labels:
        text = text.replace(lb, " X ")
    return text


def _texts(series: dict, markets: List[dict], events: List[dict]) -> Dict[str, List[str]]:
    """The texts a verdict reads, by where they come from; each market's own
    strike labels are taken out of its title and its rules."""
    seen = set()
    rules, rules_raw = [], []
    for m in markets:
        raw = str(m.get("rules_primary") or "").strip()
        r = _unlabel(raw, _labels(m))
        k = re.sub(r"\d+(?:\.\d+)?", "#", r)
        if r.strip() and k not in seen:
            seen.add(k)
            rules.append(r)
            rules_raw.append(raw)
        if len(rules) >= MAX_RULES:
            break
    titles, labels = [], []
    for m in markets[:MAX_RULES]:
        v = _unlabel(str(m.get("title") or "").strip(), _labels(m))
        if v.strip() and v not in titles:
            titles.append(v)
        for lb in _labels(m):
            if lb not in labels:
                labels.append(lb)
    evs = []
    for e in events:
        v = " / ".join(str(e.get(k) or "").strip() for k in ("title", "sub_title")).strip(" /")
        if v and v not in evs:
            evs.append(v)
    return {"series": [str(series.get("title") or "")], "events": evs, "titles": titles,
            "rules": rules, "rules_raw": rules_raw, "labels": labels,
            "early_close": sorted({str(m.get("early_close_condition") or "") for m in markets} - {""})}


def _first(rx, texts: Iterable[str]) -> Optional[str]:
    for t in texts:
        m = rx.search(t or "")
        if m:
            return m.group(0)
    return None


def classify(series: dict, markets: List[dict], events: List[dict],
             series_ticker: str = "") -> dict:
    """The verdict for one series: {"verdict": "hold"|"open", "kind", "why",
    "word", "source"}. `series`, `markets` and `events` are Kalshi's GET
    /series, /markets and /events objects (any subset of fields)."""
    st = series_ticker or str(series.get("ticker") or "")
    cat = str(series.get("category") or "")
    tx = _texts(series, markets, events)
    question = tx["series"] + tx["events"] + tx["titles"]
    every = question + tx["rules"]
    strikes = [m.get("strike_type") for m in markets]
    numeric = bool(strikes) and all(s in _NUMERIC_STRIKES for s in strikes)
    # a "who" strike (a person, a company, a team) -- not Kalshi's election key
    # ("Candidate/Party"), which names the sides of a public vote
    custom_who = next((f"{k} = {v}" for m in markets[:MAX_RULES]
                       for k, v in (m.get("custom_strike") or {}).items()
                       if any(w in str(k).lower() for w in _WHO_STRIKE_KEYS)
                       and not ("party" in str(k).lower() or "candidate" in str(k).lower())),
                      None)
    # a window reads the labels too: a strike named "Before Jan 1, 2027" is one
    window = (_first(_WINDOW_RE, tx["rules_raw"] + tx["events"] + tx["labels"])
              or next((e for e in tx["events"] if _SUB_BEFORE_RE.search(e.split(" / ")[-1])), None)
              or next((lb for lb in tx["labels"] if _SUB_BEFORE_RE.search(lb)), None))
    occurs = _first(_EVENT_OCCURS_RE, tx["early_close"])
    scheduled = _first(_SCHEDULED_RE, question + tx["rules_raw"])

    def out(verdict, kind, why, word=None, source=""):
        return {"verdict": verdict, "kind": kind, "why": why, "word": word, "source": source,
                "window": window, "numeric": numeric, "category": cat, "v": VERSION,
                "rules": RULES}

    # MENTIONS: words said at a broadcast (open; the mention families' own
    # gates), unless the series is a window with no broadcast
    # (a SAY in the ticker counts only with "say" in the question: KXELSAYEDMEET
    # is a meeting, 2026-12-03)
    if cat == "Mentions" or (re.search(r"MENTION|SAY", st) and _first(_SAY_RE, question)):
        w = _first(_MENTION_WINDOW_RE, tx["series"] + tx["events"])
        if w or any(_SUB_BEFORE_RE.search(e.split(" / ")[-1]) for e in tx["events"]):
            return out(HOLD, "mention window", "one person says it, any day in a window: "
                       "no broadcast to stand down before", w or "before ...",
                       "2026-10-13 mention auto rule")
        return out(OPEN, "mention", "words said at a broadcast (the mention gates apply)")
    # AN EXECUTIVE ACT decides even a number: a count of one office's acts (EOs
    # this week 9/07, bills signed 12/02), a rate it sets (a tariff, 12/02), a
    # special session it calls (12/02) -- read in the question, not the rules
    ex = HOLD_CLASSES[[c[0] for c in HOLD_CLASSES].index("an executive act")]
    w = _first(ex[1], question) or next(
        (m.group(0) for t in every for m in [re.search(
            r"bills\s+signed|signs?\s+\w+\s+\w*\s*\d+\s+bills|special\s+(?:legislative\s+)?"
            r"sessions?", t, re.I)] if m), None)
    if w and (numeric or re.search(r"bills\s+signed|signs?\s+\w+|special", w, re.I)):
        return out(HOLD, ex[0], f"one person or office decides it, when it chooses "
                   f"(\"{w}\")", w, ex[2])
    # ONE MEMBER'S VOTE decides it (Jack 2026-12-11, _MEMBER_VOTE_RE): a senator
    # on a bill (KXVOTEFARMBILLS), a member on the Speaker ballot
    # (KXVOTEJEFFRIES), an FOMC member's dissent (KXFEDDISSENT). The member
    # knows first and can say so any day before the roll call; a legislature's
    # process, a set meeting or a numeric strike does not make it open. A COUNT
    # of the members' votes is the next class (a roll-call count, 2026-12-15).
    w = _first(_MEMBER_VOTE_RE, tx["titles"] + tx["rules"])
    if w:
        w = " ".join(w.split())                       # "Will X vote" (X: the member)
        return out(HOLD, "one member's vote", f"one named person's own vote decides it "
                   f"(\"{w}\")", w, "2026-12-11 one member's vote (KXVOTEFARMBILLS)")
    # A ROLL-CALL COUNT (Jack 2026-12-15, _ROLL_CALL_COUNT_RE): how many
    # members vote one way on one vote -- a defection count on the Speaker
    # ballot (KXJEFFRIESDEFECT), a candidate's votes on it (KXJEFFRIESVOTES), a
    # bill's Yea count, an investiture's. Whip counts know it first; the
    # numeric strike does not make it a published statistic.
    if numeric and cat in _ROLL_CALL_CATS:
        w = _first(_ROLL_CALL_COUNT_RE, tx["rules"] + tx["titles"])
        if w:
            w = " ".join(w.split())
            return out(HOLD, "a roll-call count", f"a count of members' votes on one vote: "
                       f"the members and their whips know it first (\"{w}\")", w,
                       "2026-12-15 roll-call count (KXJEFFRIESDEFECT, KXJEFFRIESVOTES)")
    # A COMPANY'S EARNINGS DATE (Jack 2026-12-26, _EARNINGS_DATE_RE): the week it
    # reports (KXMETAEARN), the day it files (KXNVDA10Q), a call put off
    # (KXNVDADELAY). Kalshi's terms carry no window word, no "occurs" and no "who"
    # strike, so the hold words below would leave it open.
    w = _first(_EARNINGS_DATE_RE, question + tx["rules"])
    if w:
        w = " ".join(w.split())
        return out(HOLD, EARNINGS_DATE_KIND, f"the company picks the day and posts it when "
                   f"it likes (\"{w}\")", w, "2026-12-26 a company's earnings date (KXMETAEARN)")
    # A PLAYER PLAYS OR SITS (Jack 2026-12-16, _PLAYER_TAKES_PART_RE and
    # _PLAYER_PLAYS_IN_RE): whether one named athlete competes, plays, starts
    # or returns (KXNCAAFCOMPETE, a QB's first start, a golfer in a major, a
    # fighter's next fight). The player and the team know first; the game
    # being on the field, a window or a set kickoff does not make it open.
    # Checked before the numeric "measure" and the "competition" exemptions,
    # which would read it as the game's.
    if cat in ("Sports", "Esports"):
        keys = [str(ck).lower() for m in markets[:MAX_RULES]
                for ck in (m.get("custom_strike") or {})]
        team = any("team" in k for k in keys)
        person = any(any(a in k for a in _ATHLETE_STRIKE_KEYS) and "team" not in k for k in keys)
        texts = tx["titles"] + tx["rules"] + tx["events"]
        w = ((_first(_PLAYER_TAKES_PART_RE, texts) if person or not team else None)
             or (_first(_PLAYER_PLAYS_IN_RE, texts) if person else None))
        if w:
            w = " ".join(w.split())
            return out(HOLD, "a player plays or sits", f"whether one named athlete takes part: "
                       f"the player and the team know first (\"{w}\")", w,
                       "2026-12-16 a player plays or sits (KXNCAAFCOMPETE)")
    # A NUMBER someone publishes: a statistic, a price, a count, a public tally
    if numeric:
        return out(OPEN, "measure", "a number someone publishes (a statistic, a price, a count)")
    # A LEGISLATURE'S PROCESS (open on Jack's 11/06 rule and 11/30 keep), unless
    # it is one person's act inside it (a pick, a signing count, a veto...)
    leg = _first(_LEGISLATURE_RE, every)
    # A PUBLIC VOTE, a game, a ceremony
    vote = _first(_VOTE_RE, question) if cat in ("Elections", "Politics") else None
    awards = _first(_AWARDS_RE, every)
    sport = cat in ("Sports", "Esports")
    comp = (_first(_COMPETITION_RE, question) or cat) if sport else None
    # the hold words: the QUESTION first (the series', the events' and the
    # markets' titles); words only the rules hold -- a bill's name, a clause on
    # how a regulator's approval counts -- hold only a question that names no
    # public process (study 2026-12-03: KXLOCALLAW's "Home Run for Anaheim Act")
    hold = None
    for label, rx, src in HOLD_CLASSES:
        w = _first(rx, question)
        if w:
            hold = (label, w, src)
            break
    if hold is None and not (_first(_LEGISLATURE_RE, question) or vote or awards or comp):
        # ...and the strike labels, for an act's name ("Which immigration
        # actions will Trump take?": a pardon, the Insurrection Act); a show's,
        # a company's or an artist's name is a name, not a decision
        for label, rx, src in HOLD_CLASSES:
            w = _first(rx, tx["rules"]) or (None if label in _NAME_CLASSES
                                            else _first(rx, tx["labels"]))
            if w:
                hold = (label, w, src)
                break
    if hold:
        label, w, src = hold
        # a public process that uses a hold word only in passing stays open:
        # a party's nominee chosen in primaries, an award "nominated for", a
        # bill that "passes the House" -- but never a pick, a run, an
        # endorsement or an act of one office, which the process words also
        # surround ("Senate confirms X as ...")
        soft = label in ("a company's or an artist's call", "a deal or an act of state",
                         "an appearance or meeting")
        if awards and label in ("a pick for a post", "a company's or an artist's call"):
            return out(OPEN, "ceremony", f"revealed at an awards night or announcement "
                       f"(\"{awards}\")")
        if leg and soft:
            return out(OPEN, "legislature", f"a legislature's public process (\"{leg}\")")
        if scheduled and not window:
            return out(OPEN, "scheduled", f"decided at a set time (\"{scheduled}\"), not when "
                       f"someone chooses")
        if not (window or occurs or custom_who):
            return out(OPEN, "scheduled", f"\"{w}\" but nothing says it can land any day")
        return out(HOLD, label, f"one person or office decides it, when it chooses (\"{w}\")",
                   w, src)
    # a "who" strike -- the Politics rule's (2026-11-06); a team or a player in a
    # game is the competition's, decided on the field; an Elections or an
    # Entertainment "who" is a candidate's count or a name on a chart
    # (KXUNDERHARRIS, KXGOOGLESEARCH: study 2026-12-03)
    if custom_who and cat not in _WHO_OPEN_CATS and not (vote or comp or awards or sport):
        if window or occurs:
            return out(HOLD, "a pick", f"a \"who\" market ({custom_who}) that lands when "
                       f"someone chooses", custom_who, "2026-11-06 Politics rule (\"who\" strikes)")
    # an Elections question with a vote word is a vote, whatever its terms say of
    # the seats ("State legislature winners", KXSTATELEG: study 2026-12-03)
    if leg and not (vote and cat == "Elections"):
        return out(OPEN, "legislature", f"a legislature's public process (\"{leg}\")")
    if vote:
        return out(OPEN, "vote", f"a public vote (\"{vote}\")")
    if awards:
        return out(OPEN, "ceremony", f"revealed at an awards night (\"{awards}\")")
    if comp:
        return out(OPEN, "competition", f"a game or season (\"{comp}\")")
    return out(OPEN, "event", "no one person or office decides it")


def _rules_id() -> str:
    """THE RULES' FINGERPRINT (2026-12-04): the source of classify and of every
    helper it calls, every pattern and word list of the module, and the hold
    classes, hashed. A verdict read under other rules is outdated: due at once
    and read as a new series is (sweep), so a change to the classes reaches
    every series within a few watch runs with nothing to bump by hand. (12/04:
    the six classes the QUOTE trials' dry run added left VERSION 1 as it was,
    so 12/03's open verdicts for them would have stood a week.)"""
    g = globals()
    parts, seen, todo = [], set(), ["classify"]
    while todo:
        name = todo.pop()
        f = g.get(name)
        if name in seen or not inspect.isfunction(f):
            continue
        seen.add(name)
        parts.append(inspect.getsource(f))
        codes = [f.__code__]
        while codes:                         # nested functions (out) too
            c = codes.pop()
            todo.extend(c.co_names)
            codes.extend(x for x in c.co_consts if inspect.iscode(x))
    for k in sorted(g):
        v = g[k]
        if isinstance(v, re.Pattern):
            parts.append(f"{k}:{v.pattern}:{v.flags}")
        elif isinstance(v, (tuple, frozenset, set)) and v and all(isinstance(x, str) for x in v):
            parts.append(f"{k}:{sorted(v)!r}")
    parts.append(repr([(label, rx.pattern, src) for label, rx, src in HOLD_CLASSES]))
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()[:12]


RULES = _rules_id()


# ---------------------------------------------------------------- reading terms
def read_terms(series: str, get=None) -> Tuple[dict, List[dict], List[dict]]:
    """Kalshi's series, up to 100 of its open markets (else its newest) and 10
    events. `get(path, params)`; default kalshi_reads.kalshi_get. Raises when
    nothing can be read."""
    if get is None:
        from kalshi_reads import kalshi_get as get  # noqa: N813
    se = (get(f"/series/{series}", None) or {}).get("series") or {}
    ms = (get("/markets", {"series_ticker": series, "status": "open", "limit": 100})
          or {}).get("markets") or []
    if not ms:
        ms = (get("/markets", {"series_ticker": series, "limit": 60}) or {}).get("markets") or []
    evs = (get("/events", {"series_ticker": series, "limit": 10}) or {}).get("events") or []
    if not se and not ms:
        raise RuntimeError(f"{series}: nothing read")
    return se, ms, evs


def shape_of(series: dict, markets: List[dict]) -> dict:
    """The series' SHAPE (P2, Jack 2026-12-03: "a new series whose category,
    settlement source and strike structure match an enrolled family joins
    it"): Kalshi's category, contract (its certification PDF's name), the
    names of its settlement sources, its frequency and its markets' strike
    types. Stored with each verdict; imm_shape_join compares them."""
    contract = str(series.get("contract_url") or "").rsplit("/", 1)[-1]
    if contract.lower().endswith(".pdf"):
        contract = contract[:-4]
    sources = sorted({str(x.get("name") or "").strip()
                      for x in (series.get("settlement_sources") or [])
                      if isinstance(x, dict) and str(x.get("name") or "").strip()})
    strikes = sorted({str(m.get("strike_type")) for m in markets or [] if m.get("strike_type")})
    return {"category": series.get("category") or "", "contract": contract,
            "sources": sources, "frequency": series.get("frequency") or "",
            "strikes": strikes}


def verdict_for(series: str, get=None) -> dict:
    se, ms, evs = read_terms(series, get)
    v = classify(se, ms, evs, series)
    v["title"] = se.get("title")
    v["shape"] = shape_of(se, ms)
    v["at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return v


# ---------------------------------------------------------------- the verdict file
# {"v": VERSION, "updated_at": iso, "series": {S: verdict}}: each verdict as
# classify() returns it, plus "title", "at" (read), "shape" (shape_of: P2's
# enroll by shape), "first_held" (when it was first held) and "err" (the last
# failed read, the old verdict kept). The bot reads only "series" -> "verdict"
# (incentive_mm.load_info_risk).
def _imm():
    import incentive_mm as imm      # late: the classifier itself needs no bot
    return imm


def verdicts_path() -> str:
    return os.path.join(_imm().STATUS_DIR, VERDICTS_FILE)


def keep_path() -> str:
    return os.path.join(_imm().STATUS_DIR, _imm().INFO_RISK_KEEP_FILE)


class FileCorrupt(ValueError):
    """A verdict or keep file that is there but will not read (or is not in its
    shape): a writer saves nothing over it (landing review 2026-12-04)."""


def _read_series(path: str, strict: bool) -> Dict[str, object]:
    """The file's "series" object: {} with no file; a file that will not read or
    is not {"series": {...}}: {} -- or FileCorrupt when `strict`."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f) or {}
        if not isinstance(data, dict) or not isinstance(data.get("series") or {}, dict):
            raise ValueError('not {"series": {...}}')
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        if strict:
            raise FileCorrupt(f"{path} will not read ({e})") from e
        return {}
    return data.get("series") or {}


def load_verdicts(path: Optional[str] = None, strict: bool = False) -> Dict[str, dict]:
    return {str(k): v for k, v in _read_series(path or verdicts_path(), strict).items()
            if isinstance(v, dict)}


def save_verdicts(verdicts: Dict[str, dict], path: Optional[str] = None) -> None:
    path = path or verdicts_path()
    tmp = f"{path}.{os.getpid()}.tmp"      # each writer its own (the watch, the enroller, a CLI)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"v": VERSION, "updated_at": _iso(time.time()),
                   "series": dict(sorted(verdicts.items()))}, f, indent=1)
    replace_retry(tmp, path)         # the bot may be reading it (Windows)


def load_keeps(path: Optional[str] = None, strict: bool = False) -> Dict[str, dict]:
    return {str(k): (v if isinstance(v, dict) else {})
            for k, v in _read_series(path or keep_path(), strict).items()}


def set_keep(series: str, why: str, keep: bool = True, path: Optional[str] = None) -> Dict[str, dict]:
    """Jack's keep: `series` back to its family whatever the gate says (keep=False
    takes the keep away). Returns the keeps now on file."""
    path = path or keep_path()
    keeps = load_keeps(path, strict=True)   # an unreadable file is never rewritten with one key
    if keep:
        keeps[series] = {"at": _iso(time.time()), "why": why or "Jack's keep"}
    else:
        keeps.pop(series, None)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"series": dict(sorted(keeps.items()))}, f, indent=1)
    replace_retry(tmp, path)
    return keeps


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts(iso) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def outdated(v: Optional[dict]) -> bool:
    """A verdict read under other rules (RULES), another file version, or
    before verdicts carried a shape (P2, 2026-12-03): read again as a new
    series is."""
    return not v or v.get("v") != VERSION or v.get("rules") != RULES or "shape" not in v


def due(v: Optional[dict], now: float) -> bool:
    """A series' verdict is due a read: none yet, outdated (above), or older
    than RECHECK_DAYS (spread over a day by the name, so a file seeded in one
    run is not all re-read in another)."""
    if outdated(v):
        return True
    at = _ts(v.get("at"))
    if at is None:
        return True
    spread = (sum(map(ord, str(v.get("title") or ""))) % 24) * 3600
    return now - at >= RECHECK_DAYS * 86400 + spread


def sweep(get, series: Iterable[str], verdicts: Optional[Dict[str, dict]] = None,
          now: Optional[float] = None, max_new: int = 150, max_recheck: int = 40,
          terms=None) -> Tuple[Dict[str, dict], List[str], List[str]]:
    """Read the series whose verdict is due (new ones first, then outdated ones
    -- read under other rules -- up to max_new together; then up to
    max_recheck stale ones) and classify them. Returns (verdicts,
    newly held, newly open). A failed read keeps the old verdict (a new series
    stays unread: open) and is tried again next run. `terms(series)` replaces
    the Kalshi read (tests, a seed from a cache)."""
    now = time.time() if now is None else now
    verdicts = dict(verdicts if verdicts is not None else load_verdicts())
    fresh = [s for s in series if s not in verdicts]
    redo = [s for s in series if s in verdicts and outdated(verdicts[s])]
    stale = [s for s in series if s in verdicts and not outdated(verdicts[s])
             and due(verdicts[s], now)]
    held, opened = [], []
    for s in (fresh + redo)[:max_new] + stale[:max_recheck]:
        try:
            se, ms, evs = terms(s) if terms else read_terms(s, get)
        except Exception as e:                       # noqa: BLE001
            if s in verdicts:
                verdicts[s]["err"] = f"{_iso(now)} {type(e).__name__}"
            continue
        v = classify(se, ms, evs, s)
        v["title"] = se.get("title")
        v["shape"] = shape_of(se, ms)
        v["at"] = _iso(now)
        old = verdicts.get(s) or {}
        if v["verdict"] == HOLD:
            v["first_held"] = old.get("first_held") if old.get("verdict") == HOLD else _iso(now)
            if old.get("verdict") != HOLD:
                held.append(s)
        elif old.get("verdict") == HOLD:
            opened.append(s)
        verdicts[s] = v
    return verdicts, held, opened


RUN_MAX_NEW = 150          # new series read per watch run (a wave of new programs)
RUN_MAX_RECHECK = 6         # stale verdicts re-read per run: 48 runs a day re-read ~290
                            # series a day, the programmed set inside RECHECK_DAYS


def newest_of(on_file: Dict[str, dict], mine: Dict[str, dict]) -> Dict[str, dict]:
    """Two verdict sets as one: per series the newer verdict ("at"), `mine` on a
    tie or where only it has the series; one only `on_file` has stays."""
    out = dict(on_file)
    for s, v in mine.items():
        o = out.get(s)
        if o is None or str(v.get("at") or "") >= str(o.get("at") or ""):
            out[s] = v
    return out


def run_sweep(client=None, series: Optional[Iterable[str]] = None, dry: bool = False,
              log=print) -> Tuple[Dict[str, dict], List[str], List[str]]:
    """The watch's pass (each family-watch run, from the enroller): every
    programmed series (active + upcoming) read when due, the file written.
    Returns (every verdict, newly held, newly open)."""
    if client is not None:
        def get(path, params):
            return client.get(path, params=params) if params else client.get(path)
    else:
        get = None
    # a verdict file that is there but will not read stops the run (FileCorrupt,
    # which the callers log): read as empty, it would be re-read from scratch
    # and saved over (landing review 2026-12-04)
    load_verdicts(strict=True)
    if series is None:
        series = programmed_series(client)
    verdicts, held, opened = sweep(get, sorted(set(series)), max_new=RUN_MAX_NEW,
                                   max_recheck=RUN_MAX_RECHECK)
    # another writer (the enroller and the family watch both sweep) may have
    # saved while this run read Kalshi: merged, never overwritten
    on_file = load_verdicts(strict=True)
    verdicts = newest_of(on_file, verdicts)
    held = [s for s in held if verdicts[s].get("verdict") == HOLD]
    opened = [s for s in opened if verdicts[s].get("verdict") != HOLD]
    if not dry and verdicts != on_file:
        save_verdicts(verdicts)
    for s in held:
        v = verdicts[s]
        log(f"[INFORISK] held {s} ({v.get('title')}): {v.get('why')}")
    for s in opened:
        log(f"[INFORISK] open again {s} ({verdicts[s].get('title')}): {verdicts[s].get('why')}")
    return verdicts, held, opened


def programmed_series(client=None) -> List[str]:
    """Every series with an active or upcoming incentive program."""
    if client is None:
        from kalshi_reads import kalshi_get

        def page(params):
            return kalshi_get("/incentive_programs", params)
    else:
        def page(params):
            return client.get("/incentive_programs", params=params)
    out = set()
    for status, limit in (("active", 200), ("upcoming", 1000)):
        cursor = None
        for _ in range(500):
            params = {"status": status, "limit": limit}
            if cursor:
                params["cursor"] = cursor
            resp = page(params) or {}
            for p in resp.get("incentive_programs") or []:
                s = str(p.get("market_ticker") or "").split("-")[0]
                if s:
                    out.add(s)
            cursor = resp.get("next_cursor")
            if not cursor:
                break
    return sorted(out)


# ---------------------------------------------------------------- the weekly list
WEEKLY_DOW = 0              # Monday (ET)
WEEKLY_HOUR_ET = 7          # from 07:00 ET, the first watch run sends it


def weekly_due(last_sent_iso: Optional[str], now: Optional[float] = None) -> bool:
    """The weekly list is due: Monday from 07:00 ET, once that week."""
    imm = _imm()
    now = time.time() if now is None else now
    et = datetime.fromtimestamp(now, timezone.utc).astimezone(imm.ET)
    if et.weekday() != WEEKLY_DOW or et.hour < WEEKLY_HOUR_ET:
        return False
    last = _ts(last_sent_iso)
    return last is None or now - last > 6 * 86400


def held_now(verdicts: Dict[str, dict], keeps: Dict[str, dict]) -> Dict[str, dict]:
    imm = _imm()
    return {s: v for s, v in verdicts.items()
            if v.get("verdict") == HOLD and s not in keeps
            and s not in imm.INFO_RISK_KEEP_ENV and not imm.info_risk_hand_listed(s)}


def weekly_body(verdicts: Dict[str, dict], keeps: Dict[str, dict], per_day: Dict[str, float],
                now: Optional[float] = None) -> Tuple[str, str]:
    """(subject, body) of the weekly list: the series held now, newest first,
    with what their programs pay a day (the pool, not our share)."""
    now = time.time() if now is None else now
    held = held_now(verdicts, keeps)
    new = {s: v for s, v in held.items() if (_ts(v.get("first_held")) or 0) >= now - 7 * 86400}
    paying = {s: per_day.get(s, 0.0) for s in held if per_day.get(s, 0.0) > 0}
    subject = (f"IMM info-risk gate: {len(new)} newly held this week, {len(held)} held "
               f"({len(paying)} paying ${sum(paying.values()):,.0f}/day in pools)")
    lines = [subject, "",
             "These series are held out of automatic quoting: one person or office decides "
             "them, at a time of its choosing, so whoever decides knows first (your calls: "
             "ONE PERSON DECIDES 12/02, endorsements 11/26, the Politics rule's picks / "
             "executive acts / rulings 11/06, the custom insider test 10/25). Their "
             "positions ride. A bill, a vote, a number, a game or a broadcast is never "
             "held.", "",
             "To quote one anyway, tell Claude \"keep KXFOO\" (it runs "
             "`python imm_info_risk.py --keep KXFOO --why \"...\"`): a series a family "
             "already holds quotes from the bot's next refresh, any other from the next "
             "family-watch run (every 30 min) that enrolls it.", ""]

    def row(s, v):
        pd = per_day.get(s, 0.0)
        return (f"- {s}: {v.get('title') or ''} -- {v.get('kind')}: \"{v.get('word')}\""
                + (f"; programs pay ${pd:,.0f}/day" if pd > 0 else "; no program running"))
    if new:
        lines.append(f"NEW THIS WEEK ({len(new)}):")
        for s in sorted(new, key=lambda x: -per_day.get(x, 0.0)):
            lines.append(row(s, new[s]))
        lines.append("")
    rest = {s: v for s, v in held.items() if s not in new and per_day.get(s, 0.0) > 0}
    if rest:
        lines.append(f"STILL HELD, PAYING NOW ({len(rest)}):")
        for s in sorted(rest, key=lambda x: -per_day.get(x, 0.0))[:25]:
            lines.append(row(s, rest[s]))
        if len(rest) > 25:
            lines.append(f"... and {len(rest) - 25} more (python imm_info_risk.py --held)")
        lines.append("")
    if keeps:
        lines.append(f"KEPT BY YOU ({len(keeps)}): " + ", ".join(sorted(keeps)))
    return subject, "\n".join(lines)


# THE MONDAY LIST AS A PAGE (Jack 2026-12-07: "format this email better", of
# "IMM info-risk gate: 155 newly held this week, 155 held (37 paying $7,246/day
# in pools)" -- 155 bullet lines, the paying ones and the idle ones mixed). The
# HTML part leads with the counts, then one table of the paying series (the
# money a keep could earn), then the idle new ones folded by kind, then how to
# keep one; the text part (weekly_body) stays the plain fallback.
PAYING_ROWS = 40            # paying series shown as table rows; the rest are counted


def kind_label(kind) -> str:
    """'a pick for a post' -> 'Pick for a post' (the class, without its article)."""
    k = str(kind or "held").strip()
    for art in ("a ", "an "):
        if k.lower().startswith(art):
            k = k[len(art):]
            break
    return k[:1].upper() + k[1:]


def _word(v: dict) -> str:
    """The words that put a series in its class, when they read as words
    (a strike id such as 'company = 4a6deca3-...' does not)."""
    w = str(v.get("word") or "").strip()
    # a local pattern, not a module one: _rules_id hashes every module
    # pattern, and this one is display only (it must not outdate a verdict)
    uuidish = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-", w, re.I)
    return "" if not w or uuidish or len(w) > 48 else w


def weekly_html(verdicts: Dict[str, dict], keeps: Dict[str, dict], per_day: Dict[str, float],
                now: Optional[float] = None, extra_html: str = "") -> str:
    """The HTML part of the Monday list (weekly_body's subject and series):
    counts, the paying series in one table (biggest pool first, NEW marked),
    the new series with no program running folded by class, the keeps, then
    how to keep one. `extra_html` (the family watch's YOUR CALL table) goes
    before the fine print."""
    import alert_html as ah
    now = time.time() if now is None else now
    held = held_now(verdicts, keeps)
    new = {s for s, v in held.items() if (_ts(v.get("first_held")) or 0) >= now - 7 * 86400}
    paying = sorted((s for s in held if per_day.get(s, 0.0) > 0), key=lambda s: (-per_day[s], s))
    pool = sum(per_day[s] for s in paying)
    idle_new = sorted(s for s in new if per_day.get(s, 0.0) <= 0)
    parts = [ah.headline(f"{len(held):,} series held out of automatic quoting",
                         tone="amber" if paying else "ink",
                         sub_html=ah.esc(f"{len(paying)} of them have programs paying {ah.money(pool)} in pools "
                                         f"(the whole pool, not our share); {len(new)} newly held this week")),
             ah.tiles([("Held", f"{len(held):,}", "ink"),
                       ("Paying now", f"{len(paying):,}", "amber" if paying else "muted", ah.money(pool)),
                       ("New this week", f"{len(new):,}", "ink"),
                       ("Kept by you", f"{len(keeps):,}", "good" if keeps else "muted")])]
    if paying:
        rows = []
        mark_new = not set(paying) <= new          # all new (the gate's first week): no mark says more
        for s in paying[:PAYING_ROWS]:
            v = held[s]
            w = _word(v)
            rows.append([f"<b>{ah.money(per_day[s])}</b>",
                         f"<b>{ah.esc(s)}</b>" + (" " + ah.pill("NEW", "blue") if mark_new and s in new else ""),
                         ah.esc(v.get("title") or ""),
                         ah.esc(kind_label(v.get("kind"))) + (ah.small("&ldquo;" + ah.esc(w) + "&rdquo;") if w else "")])
        parts += [ah.h("Paying now, held", len(paying)), ah.table(["Pools", "Series", "Market", "Why held"], rows,
                                                                   right={0}, widths={0: "70px"})]
        if len(paying) > PAYING_ROWS:
            parts.append(ah.note(f"+{len(paying) - PAYING_ROWS} more paying: "
                                 + ah.code("python imm_info_risk.py --held")))
    if idle_new:
        by: Dict[str, List[str]] = {}
        for s in idle_new:
            by.setdefault(kind_label(held[s].get("kind")), []).append(s)
        rows = [[f"<b>{ah.esc(k)}</b>" + ah.small(f"{len(ss)} series"),
                 ah.chips(f"<b>{ah.esc(s)}</b> <span style=\"color:{ah.MUTED}\">"
                          f"{ah.esc(held[s].get('title') or '')}</span>" for s in ss)]
                for k, ss in sorted(by.items(), key=lambda kv: (-len(kv[1]), kv[0]))]
        parts += [ah.h("Newly held, no program running now", len(idle_new)),
                  ah.note("Nothing to earn on these today; they are listed so you see what the gate caught."),
                  ah.table(["Class", "Series"], rows, widths={0: "150px"})]
    if keeps:
        parts += [ah.h("Kept by you (quoted whatever the gate says)", len(keeps)),
                  ah.p(ah.chips(f"<b>{ah.esc(s)}</b>" for s in sorted(keeps)))]
    parts.append(extra_html)
    parts += [ah.h("To quote one anyway"),
              ah.p(f"Tell Claude {ah.code('keep KXFOO')} (it runs "
                   f"{ah.code('python imm_info_risk.py --keep KXFOO --why ...')}). A series a family already holds "
                   f"quotes from the bot's next refresh; any other from the next family-watch run (every 30 min) "
                   f"that enrolls it."),
              ah.note("Why these are held: one person or office decides each of them, at a time of its choosing, so "
                      "whoever decides knows first (your calls: ONE PERSON DECIDES 12/02, endorsements 11/26, the "
                      "Politics rule's picks / executive acts / rulings 11/06, the custom insider test 10/25). Their "
                      "positions ride. A bill, a vote, a number, a game or a broadcast is never held.")]
    return ah.page(*parts)


def pools_per_day(progs: Dict[str, dict]) -> Dict[str, float]:
    """series -> what its active programs pay a day, the whole pool (the feed
    audit's own arithmetic: imm_feed_audit._dollars_per_day)."""
    import imm_feed_audit as ifa
    out: Dict[str, float] = {}
    for t, p in (progs or {}).items():
        s = str(t).split("-")[0]
        out[s] = out.get(s, 0.0) + ifa._dollars_per_day(p)
    return out


# ---------------------------------------------------------------- CLI
def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("series", nargs="*", help="series to read and classify now (no write)")
    ap.add_argument("--sweep", action="store_true", help="every programmed series, when due")
    ap.add_argument("--dry", action="store_true", help="with --sweep: write nothing")
    ap.add_argument("--held", action="store_true", help="the series held now")
    ap.add_argument("--keep", metavar="SERIES", help="Jack's keep: quote it whatever the gate says")
    ap.add_argument("--unkeep", metavar="SERIES", help="take a keep away")
    ap.add_argument("--why", default="", help="with --keep: why (Jack's words)")
    a = ap.parse_args(argv)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    if a.keep or a.unkeep:
        keeps = set_keep(a.keep or a.unkeep, a.why, keep=bool(a.keep))
        print(f"{'kept' if a.keep else 'keep removed'}: {a.keep or a.unkeep}; "
              f"{len(keeps)} on file ({keep_path()})")
        return 0
    if a.sweep:
        _v, held, opened = run_sweep(dry=a.dry)
        print(f"sweep: {len(held)} newly held, {len(opened)} open again"
              f"{' (dry)' if a.dry else ''}")
        return 0
    if a.held:
        vs, keeps = load_verdicts(), load_keeps()
        h = held_now(vs, keeps)
        print(f"{len(h)} held ({len(keeps)} kept by Jack) -- {verdicts_path()}")
        for s, v in sorted(h.items()):
            print(f"  {s:26s} {v.get('kind'):30s} \"{v.get('word')}\" | {v.get('title') or ''}")
        return 0
    for s in a.series:
        try:
            v = verdict_for(s.upper())
        except Exception as e:                       # noqa: BLE001
            print(f"{s}: unread ({e!r})")
            continue
        print(f"{s}: {v['verdict'].upper()} -- {v['kind']}: {v['why']}"
              + (f" [{v['source']}]" if v.get("source") else "") + f" | {v.get('title')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
