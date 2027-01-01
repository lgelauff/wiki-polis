# Organizer guide

> **⚠️ AI-generated draft — not reviewed.** Drafted by an AI assistant from this repo's
> research synthesis (`docs/research/`) and functional design. It has **not** been
> reviewed by a human. External citations carry confirmed-accessible URLs but the
> *claims* have not been independently re-verified against the primary sources — do that
> before relying on or publishing this guide (decision D-RESEARCH). Points marked
> *unknown — requires literature review* are open questions we have not resolved.

This guide is for **organizers**: you set up and run a consultation on wiki-polis from
start to finish. It describes the platform as it works **today**.

---

## What wiki-polis is

wiki-polis lets a Wikimedia community find out where it actually stands on a topic.
Participants vote Agree / Disagree / Pass on short **statements**, and the system maps
them into **opinion groups** — and, crucially, surfaces **cross-group consensus**:
positions that people across different groups agree on, not just overall majorities or
the views of the loudest contributors [5][6]. It is built on Polis.

It is a **structured listening exercise** — a map of where a community stands that you
can then act on. It is **not**:

- **not a decision-making or voting tool** — it surfaces opinion structure; it does not
  produce binding outcomes;
- **not a discussion forum** — no threads, replies, or quote chains;
- **not a social network** — no followers, no vote histories, no reputation;
- **not a replacement for on-wiki processes** — it complements them.

## How a consultation works (the phases)

A consultation moves through a linear sequence of phases — each builds on the last. The default route has **seven** steps. The admin pages call them Preparation, Explore, Featured selection, Arguments, Cleanup, Informed opinion and Report. Two shorter routes exist (see [Choosing your path](#choosing-your-path)); the route is chosen when the consultation is created:

1. **Preparation** — setup only; participants can't do anything yet. You write seed statements and the intro text, and set who can take part and how statements are moderated. A site admin gives people the moderator and organizer roles.
2. **Submission** (UI: *Explore*) — participants submit statements and vote on them (the data-collection phase).
3. **Featured selection** — joined participants can see the results of Explore while you curate the featured statements that the argument layer will use.
4. **Argument mapping** (UI: *Arguments*) — opens a pro/con argument layer on the featured statements. Participants read, submit, and vote on short pro/con arguments.
5. **Cleanup** — a quiet pause: participants are idle while you moderate the arguments before the informed vote. This **is** a real phase toggle (`phase_cleanup`) — don't confuse it with the flag-less preliminary-results window under step 6.
6. **Informed voting** (UI: *Informed opinion*) — a second, independent voting round on the featured statements only, with the Cleanup-reviewed arguments shown inline so participants deliberate before casting a clean Agree / Disagree / Pass vote. Participants who skipped earlier phases can join here; the statement set is fixed. Moving on to this phase sets up the second round for you (see [Starting informed voting](#starting-informed-voting)).
   *After you move on from informed voting to Report:* joined participants see **preliminary results** while you review and moderate before publishing (see [section 7](#7-review-results-and-publish-the-preliminary-results-window)).
7. **Publish final report** (UI: *Report*) — you publish the final report once you are satisfied with the results. This closes the consultation, publishes the report at `/c/<slug>/report`, stores it as published, and starts the 30-day wait before participants can reveal their username. Closing is **irreversible**.

### Moving between phases

There are two ways to advance, both on the consultation's **Overview** page in the admin console:

- **Move on (guided, the normal path).** A "Move on to *<next phase>* →" box walks you one step forward. It spells out the consequences (what opens, what closes, what's irreversible) and shows a **readiness checklist** you must confirm before the button enables. Some items are machine-checked (e.g. "at least one featured statement selected" shows a met / not-met badge); the rest are judgement calls you tick off. The server re-checks everything on submit, so the checklist is a real gate, not just a reminder.
- **Advanced phase controls (global admin only).** An "Advanced phase controls" panel exposes each phase as an independent on/off toggle, including moving **backward**. Use this only when you deliberately need a non-linear state; it opens automatically if the conversation is already in one. The guided **Move on** step can be taken by an organizer; the advanced toggles and any backward move are restricted to a global admin, and conversation moderators see phase controls read-only.

**Scheduling.** On the Overview you can set a date and time (UTC) for the *end* of Explore, Arguments or Informed opinion. Opening one of those phases is always done by hand. A scheduled move runs without the checklist; if a machine-checked item is not met at that time, the move is not made and stays on hold. You can cancel it until it runs.

**Pause / Resume** is separate from phases: it temporarily disables voting without starting the identity-reveal clock, and is fully reversible. Pausing before informed voting is a good way to buy time to re-invite participants. Only a site admin can pause and resume, so ask one.

**Ending participation early.** In Featured selection and in Cleanup you can go straight to Report without going through the remaining phases (see [section 8](#8-publish-the-final-report-and-identity-reveal)).

**Closing new statements before Explore ends.** To give participants time to vote on
late proposals, tick **Close new statements 24 hours before Explore ends** when you set
the transition time in Overview. Voting and rewording suggestions stay open. The
scheduler checks every five minutes. If you set or unfreeze a schedule with less
than a day left, it closes new statements on the next run.

Moving the transition moves the deadline. Freezing or cancelling the transition also
freezes or cancels a pending closure. Once the closure has run, changing the schedule
won't reopen submissions. You can reopen them in **Settings → Basics**. The next
scheduler run will respect that choice.

**Seed statements lock.** You can add and import seed statements during Preparation and while Submission is on. Once any later phase is on and Submission is off, seeding is locked; turning Submission back on (global admin, advanced controls) reopens it. Once the conversation is closed, seeding is locked for good.

The guards that block or warn on these transitions (hard and soft) are catalogued in [`spec_functional-design.md`](../v2/spec_functional-design.md#phase-control-and-transition-guards).

### Participation after Explore

Organizers and site admins can see return rates on the consultation **Overview**.
Each percentage uses the people who responded in Explore as its base. Joining alone
does not count. A pass counts as a response, and changing a response does not add
another person. The two percentages are independent.

- **Arguments** counts Explore respondents who wrote or rated a visible argument on a featured statement. Reading or skipping a side does not count.
- **Informed opinion** counts Explore respondents who responded again, using the same two-round match as the report.

If the opening was recorded, the label shows whether someone opened the phase
manually or a scheduled transition ran. The median time runs from the first opening
to each returning person's first recorded action, including any intervening pauses.
For arguments this is the earliest contribution or rating still visible. For the informed
vote it is the first response, even if the person later changed it. When phases overlap,
the figures measure participation in both phases regardless of the order of actions.

Rates appear in ten-point ranges until publication. After publication you can also
see the counts. The Overview omits rates when data cannot be matched or a group is
too small. Missing timing data or too few returning people leaves out the median.
The figures use current records and may change with moderation. They do not measure
who saw an announcement or whether the schedule caused anyone to return.

## What a statement is

A **statement** is the atomic unit participants vote on: a single declarative claim, one
idea, that someone can Agree / Disagree / Pass on. Each vote is a data point, so a
statement is really a *measurement instrument* — if it's badly formed, the data it
produces is unreliable and the opinion map is wrong [1].

---

## 1. Choose the topic and scope

Pick a question narrow enough that statements stay on a shared subject, but broad enough
that there's genuine disagreement to map. Decide the scope up front so you can be
consistent later. See [`research/06`](../docs/research/06-scope-and-topic.md).

## 2. Create the conversation

A **site admin** creates the consultation and makes you its organizer; ask one with the
title, the slug (the short name in the address) and the route you want. The route can't be
changed afterwards, except to a shorter one by ending participation early. A site admin can also
start from a copy of an earlier consultation, with or without its statements.

Then fill in the settings yourself:

- **Settings › Basics:** the **title**, an **intro** (what the topic is and why you're
  asking), and an optional **outro** (shown after a participant has voted on everything).
  The optional **short title** is a few neutral words used in mails. Here you also set
  whether new statements wait for approval, and by which channels participants can be
  reminded.
- **Settings › Access:** who can take part. Either anyone with a Wikimedia account, only
  people on the **invitation list**, anyone with an **access code**, or people who meet a
  policy based on **wiki activity** (people on the invitation list can then take part too).
  (A practice consultation, open to people who are not logged in, is set by a site admin.)
  You can change this at any stage. People who have joined and have access keep it: they are
  put on the invitation list for you, or keep their access code. The new choice applies to
  everyone else, including people you invited who have not joined yet. To withdraw access
  from one person afterwards, remove their invitation or withdraw their access code.
- **Settings › Invitations** or **Access codes:** the list of usernames, or the codes to
  hand out. New codes are shown once, so download them when you make them.

What each role may do is in the
[rights table](../v2/spec_functional-design.md#rights-by-role).

## 3. Writing good statements

> This section is written to stand on its own — it may be published separately as a
> "how to write statements" guide.

Statements are the primary input to the algorithm, and their quality determines the
quality of everything downstream. The **seed statements** you write before opening have
outsized influence: they appear first, get the most votes, and frame the whole
conversation [1]. About 1 in 10 participants will add their own
statements; the rest only vote [3].

**Drawing statements from a document** (a white paper, a strategy draft)? See
[Sourcing statements from a document](guide_sourcing-statements.md) for a worked method:
how to harvest and rewrite candidates, why measured figures belong in the intro rather
than the statement pool, and how to handle where the statements came from.

**What makes a statement good:**

- **One claim (atomic).** Never join two claims with "and / but / because." A compound
  statement forces someone who agrees with only part of it to Pass, which deletes their
  signal from the clustering [1]. *Bad:* "Wikipedia should require
  reliable sources and editors should disclose conflicts of interest." → split in two.
- **Neutral, not leading.** Don't load the wording. Framing genuinely changes votes — in
  one real Polis run the same policy drew 56% support under one framing and opposition
  under another [4]. *Bad:* "Shouldn't the Foundation be more
  transparent about grants?" → *"The Wikimedia Foundation should make its grant decisions
  more transparent."*
- **Concrete, not vague.** "Wikimedia should support a healthier community" earns
  near-universal agreement and tells you nothing. Name something specific.
- **Right scope.** Too broad ("Wikipedia should be accurate") and too narrow (one
  obscure template) both add no signal.
- **A claim, not a question or a title.** Questions can't be voted Agree/Disagree.

**How many, and how balanced:**

- **Start from the admin panel's target, and go up to about 10–15 if the topic needs it.**
  The panel recommends a number by the topic's complexity tier, which you set for the
  conversation: **8** seed statements for a *Medium topic* (the default), 5 for a *Simple
  topic*, 12 for a *Complex topic*. Treat that as the minimum to reach before opening.
  Research suggests about 10–15 [3], so going above the target is fine; going far beyond
  15 means you're over-determining the landscape, and fewer than the target leaves the
  space ill-defined.
- **Keep each statement to 280 characters or less.** The platform enforces this limit,
  in the add form and in the import. Most good statements are much shorter.
- **Cover the range of views, not just your own framing** — include positions you
  disagree with. Mix *diagnostic* claims (what's the problem?) and *policy* claims (what
  should be done?), and deliberately include points where you expect **genuine
  disagreement**, not just easy consensus.
- So: **not boring, not one-sided** — a good seed set spans the real spread of opinion on
  the topic while staying on it.
- **What proportion should agree with a good statement?** *Unknown — requires further
  research / literature review.* The sources don't give a target agreement level (the 56%
  figure above is a framing illustration, not a guideline).

### Importing several seed statements at once

Instead of adding seed statements one at a time, you can paste several at once into
**Content › Statements › Import seed statements from text**. There is no file upload.

- **Format:** one statement per line. Blank lines are ignored.
- **Limits:** up to **20 lines** per import and **280 characters** per line. The 20-line cap
  is a deliberate nudge, not a ceiling: you can run the import again with the next lines.
- **All or nothing:** a list over 20 lines, a line over 280 characters, or the same line
  twice rejects the whole import, and nothing is added. The lines at fault are listed; fix
  them and import again.
- **Already there:** a line that matches a statement already in this conversation
  (ignoring case) is skipped on its own, and the summary says how many were skipped. So
  importing the same list twice adds nothing the second time.
- **Signs at the start:** a line that starts with `=`, `+`, `-`, `@` or `|` is imported as it
  is. Our CSV files put an apostrophe before such a statement, so that a spreadsheet does not
  read it as a formula. When you paste lines from such a file into the box, that apostrophe is
  left out.
- **When:** before the first phase opens, and while Explore is on (see *Seed statements
  lock* above).
- **Result:** a summary of how many statements were imported and skipped. If the voting
  service refuses some, they are reported, and the text stays in the box so you can retry.

This seeds statements the same way the manual "add statement" form does; everything in
[*Writing good statements*](#3-writing-good-statements) above still applies.

### Correcting a statement

To change the meaning of a statement, hide the original and add a
corrected version. The "Add seed statement" form has an optional **"Corrects statement #"**
field: enter the number of the statement you're replacing. This records that the new
statement comes from the original ([#143]) and shows as a small `↳ #id` note in the admin
list. Leave the field blank for a new statement.

To fix only spelling and grammar, an organizer can use **Correct text** on any approved
statement, in any phase (see [Correcting spelling and grammar](#correcting-spelling-and-grammar)).
Don't change the meaning. The report shows both the original text and the
correction. Moderators can't do this.

Participants have a path of their own: right after voting on a statement they can choose
**"Suggest different wording"**, which submits a reworded version linked to the original. If
the site has the similarity check switched on (it is off by default) and the rewording is
very different, the participant is asked to confirm it. It is never refused for that reason.

**Marking a statement as meta.** A *meta statement* asks about the participant rather than
the topic (for example "I have edited for more than five years"). Mark a seed statement as
meta on the Statements page. It is asked in Explore only, can't be featured, and is listed
separately in the report.

[#143]: https://github.com/lgelauff/wiki-polis/issues/143

## 4. Open submission and moderate

Once open, participants vote and propose statements. **How strict should moderation be?**
This is a real judgment call, and the sources pull in two directions:

- Removing statements is common practice — keeping a conversation on-topic, non-abusive,
  and free of near-duplicates [2].
- But the Computational Democracy Project recommends removing **only abusive content** —
  *not* "off-topic," "duplicate," or low-quality statements. Removing non-abusive
  statements risks silencing perspectives that challenge your framing, especially from
  under-represented groups [5][1].

**Recommendation:** lean permissive — remove abuse, and be cautious about removing merely
off-topic or duplicate statements. **Consequences either way:** over-moderating biases
the opinion map toward your own framing and loses real perspectives; under-moderating
lets abuse and noise degrade the data. When in doubt, leave a non-abusive statement in.

When you have enough statements, you can close **new** statements under **Settings ›
Basics** while voting goes on. Participants can then still vote and suggest a different wording.

### Correcting spelling and grammar

Organizers and site admins can open **Content → Statements**, choose the approved
list and use **Correct text** in any phase. Featured statements also have this
action in the featured list. Use **Suggest different wording** for a change of meaning.
If the service cannot verify approval, wait for it to recover before saving.

Each correction keeps the original wording, earlier changes and every response.
Live pages show the latest wording. The moderation log records who made the
correction and when. A report shows the original and corrected words together.
A published version stays as issued. Only a site admin can regenerate the report
to include later corrections, and the previous version remains on file.

## 5. Read the results

The algorithm reduces the (mostly empty) vote matrix with PCA and clusters participants
with k-means into **opinion groups** [1]. Read two things:

- **Consensus** — statements many groups agree on (e.g. 78% of group A *and* 80% of
  group B). These bridging points are the headline output.
- **Division** — statements one group backs and another rejects (e.g. 95% vs 20%). Still
  useful, but not consensus.

**Small samples:** in the intermediate results, opinion groups are shown only when at least 25
people took part and every group has at least 10 members. In the final report only the 10 per
group applies. Any figure based on fewer than 10 answers is left out. *The 25 figure is a
provisional choice of ours; it requires literature review.*
Don't over-read groupings from few participants.

## 6. Feature statements and the argument layer

> **Current limitation:** featuring well depends on first seeing **which opinion groups
> exist** — and that cluster view **doesn't work reliably yet**. This needs fixing first;
> it should get easier once the cluster tooling improves. *(pending — cluster
> identification not reliable yet.)*

Once you can see the groups, curate a small set of **featured statements** (group-
representative or strongly dividing ones) from the system's suggestions, or add them
manually. On featured statements participants read, submit, and vote on short pro/con
arguments. Keep the set focused: the admin panel recommends a target by the topic's complexity
tier — **15** featured statements for a *Medium topic* (the default), 8 for a *Simple
topic*, 24 for a *Complex topic*. Curation quality drives the argument layer.

### Hiding or removing a featured statement

**Hide** a statement under **Moderation → Statements** to reject it. It disappears
from Explore, Arguments, the informed vote, preliminary results and both report
previews. It no longer counts towards participants’ progress. You can still find it
marked **Hidden** under **Moderation → Featured**. Approve it again to bring it back
with its arguments and votes.

**Remove** a statement under **Moderation → Featured** if you want to keep it in
Explore but leave it out of the later rounds. Removing it deletes its arguments.

When you publish, the report leaves out hidden statements. If you hid every
featured statement, it shows the remaining approved Explore statements alone.
If Proto cannot check moderation, try publishing again later. A published report
stays as it was until a site admin regenerates it.

## 7. Review results and publish (the preliminary-results window)

When you move on from informed voting to **Report**, participants can no longer vote, and the
final report is not public yet. This is the **preliminary-results window**. (Don't confuse it
with the **Cleanup phase** in step 5, which comes *before* the informed vote.)

**What to do in this window:**
- Open the **report preview**, linked from the Overview. Organizers and site admins can see
  it; moderators can't. Opening it is recorded.
- Moderate any flagged statements from the informed voting round.
- If someone broke the rules, you can **block** them under **Moderation › People**. The
  moderation log records it. Blocking stops them from taking part, but **does not remove the
  votes they already cast**: those still count in the report. Hiding a statement
  leaves it out of the report, also after an informed vote. Hide it rather than remove it
  under **Moderation › Featured**: if you remove it after the informed vote, it leaves the
  report's list of statements, but its text can still appear in the
  description of an opinion group. Removing it also deletes its arguments.
- When you are satisfied, publish the final report (section 8).

> **Don't rush this step.** The report is stored as it is when you publish. Moderation
> afterwards does not change it.

### Who sees which results, and when

| Results | When | Who |
|---|---|---|
| **Intermediate results** (from Explore) | after Explore ends, until close | joined participants |
| **Preliminary results** (from the informed vote) | after the informed vote ends, until close | joined participants |
| **Report preview** | before you publish | organizers and site admins |
| **Final report** at `/c/<slug>/report` | after you publish | everyone; joined participants, organizers and site admins see more detail, such as counts and, after an informed vote, opinion groups |

Before you publish, participants and the **Preliminary report** show percentages as bands of
ten points (for example 50–60%), and no shift between the two rounds. **Preview final report**,
linked from the Overview where publishing is possible, shows organizers and site admins the
report as it would be published, with whole percentages, counts and shifts. After an informed
vote, joined participants see their own answers marked. The exact rules are in
[Results access and reporting](../v2/spec_results-access.md).

Participants are not notified automatically when the final report goes live. Consider posting
an update yourself. A site admin can download the list of people who agreed to updates, and
can send them a message.

### Two data sources — what the platform checks
The platform queries **two sources** and compares them:
- **Polis Postgres directly** (`votes_latest_unique`) — ground truth for vote counts;
  moderation filters are applied here.
- **Particiapi results API** — provides the cluster/group structure that Polis math computed.

If participant counts diverge by more than 5% (e.g. a moderation sync lag), the app writes a
warning to the server logs, which the people who run the site can read.

## 8. Publish the final report and identity reveal

Use **Publish final report** on the Overview, under **Ending the consultation**. An organizer
or a site admin can do this. You first confirm a short checklist.

**Publishing is irreversible.** It closes the consultation, stores the report as published,
and starts the clock for revealing usernames.

**If the published report has a mistake,** ask a site admin. Only a site admin can regenerate
it from the current data. The new version replaces the published one and carries that day's
date, and the moderation log shows publicly that it happened. Everyone can still read the
earlier versions, until a site admin withdraws one. Ask for that too if the old version should not
stay public. A withdrawn version can't be put back.

**Ending participation early.** You don't have to finish every phase. **End participation** moves
the consultation to Report. It publishes nothing: you review and publish from there.
- From **Featured selection** you get a report on Explore alone. You need at least
  one confirmed featured statement.
- From **Cleanup** you get a report without the informed vote.

The page names the phases that will not take place. They can't be added back later.

**Reports without an informed vote** list every approved statement from Explore, not only the
featured ones. Meta statements are listed separately. These reports show no opinion groups.

**Ending without a report.** A site admin can **archive** a consultation. That stops it
without publishing anything. Joined participants keep the results they could already see, and
a site admin can reopen it.

**Revealing a username.** From 30 days after close, and for 30 days, a participant may
*voluntarily and permanently* attach their Wikimedia username to their pseudonym. That reveal
is never undone. For participants who did **not** reveal, our commitment is to remove the
internal link between account and pseudonym within 180 days *(pending — the automatic removal
is not built yet)*. See the identity model in
[`spec_functional-design.md`](../v2/spec_functional-design.md) and the
[privacy statement](../v2/pub_privacy.md).

---

## Choosing your path

Not every consultation needs every phase. There are three routes:

| Route | Phases | What you get |
|---|---|---|
| **Default 7-step path** | all of them | first opinions, arguments, and a second opinion after reading the arguments |
| **Arguments, no informed opinion round** | Explore, Featured selection, Arguments, Cleanup, Report | opinions and arguments, but no measure of whether the arguments changed anyone's mind |
| **Short path to report** | Explore, Featured selection, Report | an opinion poll. Opinion groups are shown only before you publish (in the intermediate results and the preliminary report), not in the final report |

If you're unsure, take the longer route: you can still switch to a shorter one by ending
participation early, but never to a longer one.

## Good-practice checklist

- Scope written down before you open.
- Atomic, neutral, concrete seed statements that span the real range of views: at least the admin panel's target, up to about 10–15.
- Move through the phases in order; don't end a voting round before there's enough data.
- Moderate for abuse; be cautious removing non-abusive statements.
- Don't over-read small samples.
- Be clear with participants: closing is permanent, revealing your name is optional and permanent.

## Starting informed voting

On the Overview, use **Move on** from Cleanup to *Informed opinion*. This opens the phase and
sets up the second round: it creates a separate Polis conversation for it and copies each
confirmed featured statement into it. It takes a few seconds. Do it once; if the page says the
outcome is unknown, don't try again but ask a site admin to check.

After that the **Informed voting** tab is visible to everyone who has joined. People who did
not take part in Explore can also join and vote.

> A site admin who switches phases with the advanced controls has to do the setup as a
> separate step, with **Initialise Phase 6** on the same page.

**What participants see**

Each featured statement is shown as a card with:
- The statement text.
- Up to 3 arguments for and 3 against; the rest are behind a fold-out.
- A placeholder if no arguments were submitted for a side.
- Three vote buttons: **Agree**, **Disagree**, **Pass**.

Participants vote independently of Explore — their earlier votes are not shown, and the second-round votes go into a separate Polis conversation for clean analysis.

## References

> External sources, carried from the repo's research synthesis. URLs were confirmed
> accessible; the *claims* still need checking against the primary sources before
> publication (D-RESEARCH).

1. Small, Bjorkegren, Erkkilä, Shaw, Megill (2021), "Polis: Scaling Deliberation by Mapping High Dimensional Opinion Spaces," *RECERCA* 26(2). <https://gwern.net/doc/sociology/2021-small.pdf>
2. Huang, Siddarth et al. (2023), "Opportunities and Risks of LLMs for Scalable Deliberation with Polis," arXiv:2306.11932. <https://arxiv.org/abs/2306.11932>
3. EA Forum, "Polis: why and how to use it." <https://forum.effectivealtruism.org/posts/9jxBki5YbS7XTnyQy/polis-why-and-how-to-use-it>
4. Open Rights Group & Demos (2020–21), "Democratic Innovations: Polis and the Political Process." <https://www.openrightsgroup.org/publications/democratic-innovations-polis-and-the-political-process/>
5. Computational Democracy Project, "Polis" / "Lottery-Selected Assemblies." <https://compdemocracy.org/polis/>
6. Wikipedia, "Pol.is." <https://en.wikipedia.org/wiki/Pol.is>
