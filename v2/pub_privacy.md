# Privacy & data handling

> DRAFT — not for publication. Pending legal/comms review. This reflects the agreed
> design; commitments below (especially retention) are subject to that review.
> Placeholders marked `pending` need operator/legal input before publishing.

wiki-polis is a deliberation tool for the Wikimedia community. This page explains what
we collect, how your participation is kept private, and how long we keep it.

## What we collect

- Your Wikimedia username and user ID, through Wikimedia OAuth. Your password stays with Wikimedia; we never see it.
- If a consultation uses access codes instead: a keyed fingerprint of your code, never the code itself, and no name.
- If you request a consultation, site administrators can see your Wikimedia username, proposed title and purpose. You can read their decision on your consultations page. The request is separate from your votes.
- If an organizer invited you by username: that username, and your user ID once you have logged in.
- When you log in, we may verify your eligibility through the canivote service.
- A pseudonym you choose for each conversation. It is linked internally to your login; see below for how long that link is kept.
- The opinions you submit — your votes, and any statements or arguments. We call these collectively your *opinions* below.
- If you flag a statement or argument for the moderators: which one, the reason you chose, any note you add, and that the flag came from you. Moderators see the flag and its note, not who sent it. We keep a record of actions taken on the site.
- When you tick the consent box: when you ticked it, and which wording you agreed to.
- When you turn an optional feature such as writing tips on or off, we save that setting with your account. It follows your Wikimedia account across consultations and devices. An access code keeps its own settings for its consultation. Practice settings belong to the practice guest. To study how statement order affects responses, we also record when you change the order of rewordings and which setting you select. We record when you finish each pack of statements, how many responses it covers and when you first open your own review or the comparison with others. These records contain no vote choices or statement text.
- A notification preference, if you set one (see *Email and notifications*). The two options are wiki-mail and a message on your Wikimedia talk page.

We never see or store your email address.

## Your browser and this site

- Everything your browser loads comes from this site. There are no third-party scripts, fonts, images or trackers, and we use no analytics. Logging in sends you to Wikimedia and back; that is navigation, not an embedded resource.
- Details your browser sends, such as your network address and browser type, are used only to run and protect the service. They are not stored with your account, and not used for analytics or profiling. Rate limits use a keyed one-way code of your account or session.
- We collect no personal data beyond what is listed under *What we collect*.

## What you write, and who may reuse it

Statements and arguments you write are released under [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/), which places them in the public domain. You agree to this on the join screen for a consultation you take part in directly.

This is what makes the results shareable: a consultation only has a point if its outcome can be published, quoted in a community discussion, and reused by anyone who wants to build on it — without having to track down every contributor for permission first. 

What this does and does not mean:

- **It covers what you write, not who wrote it.** Published results do not show who wrote a statement or an argument. CC0 waives the requirement to credit you, so nobody has to name even your pseudonym.
- **Votes are not covered.** A vote is a fact rather than a work, and facts are not copyrightable in the first place.
- **It cannot be withdrawn.** CC0 is irrevocable. Deleting your account later does not un-license text that has already been published.
- **It does not change what is public.** Whether a statement is shown at all is governed by moderation and by the sections below; the licence only governs reuse of what does get published.

## How your opinions stay private

If you use a Wikimedia account, you can open Your contributions on the consultations page. Only you can see this overview of your counts and milestones across consultations. It leaves out practice activity, pseudonyms and how you voted. Proto calculates it when you open it and does not save a separate profile.

While a conversation is collecting opinions, no screen shows who voted what on statements — not to other participants, not to the public. Organizers and moderators can see, for each participant, how many statements they have voted on (not how), how many arguments they have written and prioritised, and when they last took part.

Results are shown only in aggregate. Before a consultation closes, only the people who joined it see results, and only for voting rounds that have ended. While it is open, they see the number of participants as a range, such as 10–14. Its organizers and moderators and the site administrators see the results of ended rounds in their admin views.

After close, anyone can see the public view: whole-number percentages per statement, the change between the two voting rounds, and the number of participants in each round, with no opinion groups. People who took part in a consultation, and its organizers and the site administrators, see a fuller view with exact counts and opinion groups.

A figure based on fewer than 10 responses is left out. Opinion groups from the Explore round are shown before close only if at least 25 people took part and every group has at least 10 people. The organizer decides when results open and publishes the final report, which closes the consultation; nobody can join after that. The published report is stored as it was at that moment. The stored copy holds totals and the texts shown in the report, including the statements and arguments participants wrote, but not usernames or individual votes. If a site administrator later has the report made again, the earlier versions are kept, and only site administrators can read them.

Proto stores a public copy and a more detailed organizer copy of the report at publication. If a site administrator regenerates the report, earlier dated versions remain available. Anyone can read the public versions. Only organizers and site administrators can read the detailed earlier versions. Stored copies omit your personal answer markers, pseudonym and choice about showing your name.

When statement checks are on, submitting a draft sends it to this site for advice before it is added. Proto does not log the draft or send it to a third party for these checks. Check for identifying details yourself before submitting.

See [Results access and reporting](spec_results-access.md) for when consultation results become available and who can see them.

## Pseudonyms

Each conversation gives you a different pseudonym, picked from a generated list of two-word names such as `quiet-otter`. A pseudonym is unique across the whole platform and is never reused, so others cannot use it to follow you from one conversation to another.

## What the pseudonym does — and does not — protect

Your votes are stored in the deliberation engine (Polis) under a one-way code, not your name. If you joined with a Wikimedia account, the code is made from your Wikimedia user ID and the conversation, with a secret key that only the platform holds, so it is different in every conversation and cannot be worked out from a public user ID alone. This is a separation, not anonymity: whoever holds the key and the databases could connect the two.

For Wikimedia accounts, our own database keeps your username next to your pseudonym. That link exists mainly for technical reasons — for example, making sure each person participates once (deduplication), and letting you come back. It is never shown to other participants or to the public. It is shown to:

- the organizers of a consultation and the site administrators, in that consultation's list of participants;
- no one else on the site: a moderator who is not also an organizer sees pseudonyms only.

Organizers and moderators also see each argument next to the pseudonym of the person who wrote it, so they can moderate. People with direct access to the databases and keys could connect more.

## Moderation

[Universal Code of Conduct](https://foundation.wikimedia.org/wiki/Special:MyLanguage/Policy:Universal_Code_of_Conduct)

If a moderator bans or unbans someone in a conversation, the conversation's moderation log records the date, the action, the pseudonym of that person and the Wikimedia username of the moderator who acted. Until the consultation closes, only the people who joined it, and its moderators and organizers, can read this log. After it closes, anyone can read it, without the dates and with "a participant" in place of each pseudonym; the moderator's username stays. The consultation's moderators and organizers still see the full log.

The log also lists decisions on statements and arguments. It identifies the moderator and the item, never the author. Readers can see approved statements and visible arguments on approved featured statements. The consultation’s moderators and organizers can also see hidden and waiting statements.

## Email and notifications

If you opt in to email updates we do **not** receive your email address. We only learn from Wikimedia whether your account can be emailed, and any updates would be sent through Wikimedia's own email system (wiki-mail), from the account Protowikibot, which never reveals your address to us. A message on your talk page is public: anyone can read it. By default it does not name the consultation. Notifications are opt-in and best-effort; today we record your preference but do not yet send any.

Replies to a reminder email are not read, and Proto does not collect them. For questions or requests, write on [Talk:Proto](https://meta.wikimedia.org/wiki/Talk:Proto) on Meta-Wiki.

For each reminder we record whether it was sent to you, not what it said. That record is detached from your account two weeks after the consultation has ended and its last reminder has gone out.

## Showing your name (optional, after a conversation closes)

Once a conversation has closed there is a waiting period of 30 days. After that, for another 30 days, you may choose to publicly attach your Wikimedia username to your pseudonym for that conversation. After those 30 days you can no longer do it. This is voluntary — and once you do it the connection is permanent: it stays on the record and is not designed to be reversible. If you never choose this, no such public connection is ever made.

If you wrote a featured statement, you can separately create an unlisted link showing your Wikimedia username, the consultation title and your statement. Anyone with the link can read it or share it. You must confirm each action, including creating or revoking a link. Revoking the link stops access through it. Copies others made may remain.

## How long we keep things

- Your opinions (under your pseudonym) are kept forever so results and any published datasets stay valid. Because they are part of a community process, we are unable to delete them unless there are exceptional reasons to do so (e.g. a mistaken copypaste of private data or breach of the Code of Conduct)
- We intend to remove the internal link between your Wikimedia account and your consultation pseudonym 37 days after the final report is first published. This change is pending. The link is currently kept. Before removal starts, we need to reconcile that deadline with the current 60-day period for deciding whether to show your name.
- If you choose to link your username publicly to your pseudonym, that choice is permanent. The separate link to a featured statement can be revoked.
- You cannot ask us to delete the internal link early: otherwise someone could influence a consultation and then erase the evidence.

## Your choices

- Whether to reveal your name after a conversation closes is entirely your choice — and permanent if you do.
- Email updates are opt-in.

## Who runs this, and changes to this notice

Please write on [Talk:Proto](https://meta.wikimedia.org/wiki/Talk:Proto) on Meta-Wiki for further questions. You can also contact https://meta.wikimedia.org/wiki/user:Effeietsanders.
