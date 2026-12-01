# Privacy & data handling

> DRAFT — not for publication. Pending legal/comms review. This reflects the agreed
> design; commitments below (especially retention) are subject to that review.
> Placeholders marked `pending` need operator/legal input before publishing.

wiki-polis is a deliberation tool for the Wikimedia community. This page explains what
we collect, how your participation is kept private, and how long we keep it.

## What we collect

- Some login information. Such as your Wikimedia login (username and user ID), through Wikimedia OAuth — no password. 
- A pseudonym you choose for each conversation. It is linked internally to your login; see below for how long that link is kept.
- The opinions you submit — your votes, and any statements or arguments. We call these collectively your *opinions* below.
- A notification preference, if you set one (see *Email and notifications*). Currently this happens only via wiki-mail and talkpage messages on Wikimedia. 

We never see or store your email address.

## What you write, and who may reuse it

Statements and arguments you write are released under [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/), which places them in the public domain. You agree to this on the join screen for a consultation you take part in directly.

This is what makes the results shareable: a consultation only has a point if its outcome can be published, quoted in a community discussion, and reused by anyone who wants to build on it — without having to track down every contributor for permission first. 

What this does and does not mean:

- **It covers what you write, not who wrote it.** Contributions are published under your   pseudonym. CC0 waives the requirement to credit you, so nobody has to name even that.
- **Votes are not covered.** A vote is a fact rather than a work, and facts are not copyrightable in the first place.
- **It cannot be withdrawn.** CC0 is irrevocable. Deleting your account later does not un-license text that has already been published.
- **It does not change what is public.** Whether a statement is shown at all is governed by moderation and by the sections above; the licence only governs reuse of what does get published.

## How your opinions stay private

Results combine multiple people's responses. Individual votes stay private in the app. Statements and arguments can appear under your consultation pseudonym.

Before a consultation closes, participants who joined can see results from voting rounds that have ended. Authorized staff can read finished-round results in their admin views. Participant-facing counts are shown in ranges while the consultation is open.

After close, anyone can read the public report and the participant totals for each round. The public report shows eligible percentages and comparisons between rounds. Joined participants, consultation organizers and site admins can also see eligible response counts and opinion groups in the full report.

We withhold opinion figures with fewer than 10 responses in their base. Intermediate opinion groups appear only when at least 25 people took part and every group has at least 10 members. The moderation log is public after close, with participant pseudonyms and event times removed.

See [Results access and reporting](spec_results-access.md) for when consultation results become available and who can see them.

## Pseudonyms

Each conversation gives you a different pseudonym from a generated list. A pseudonym is unique across the whole platform and is never reused, so it cannot be used to track you from one conversation to another.

## What the pseudonym does — and does not — protect

Your opinions are stored in the deliberation engine (Polis) under a one-way hash of your Wikimedia user ID, not your name. This is a separation, not anonymity: Wikimedia user IDs are public, so the hash is not cryptographically anonymous.

Only the platform managers could theoretically connect your username with the opinions you have expressed. That link exists mainly for technical reasons — for example, making sure each person participates once (deduplication). It is never shown to other participants or to the public.

## Email and notifications

If you opt in to email updates we do **not** receive your email address. We only learn from Wikimedia whether your account can be emailed, and any updates would be sent through Wikimedia's own email system, which never reveals your address to us. Notifications are opt-in and best-effort; today we record your preference but do not yet send any.

## Showing your name (optional, after a conversation closes)

After a conversation closes you may choose to publicly attach your Wikimedia username to your pseudonym for that conversation. This is voluntary — and once you do it the connection is permanent: it stays on the record and is not designed to be reversible. If you never choose this, no such public connection is ever made.

## How long we keep things

- Your opinions (under your pseudonym) are kept forever so results and any published datasets stay valid. Because they are part of a community process, we are unable to delete them unless there are exceptional reasons to do so (e.g. a mistaken copypaste of private data or breach of the Code of Conduct)
- The internal link between your Wikimedia account and your pseudonym is never public. We intend to remove it 180 days after a conversation closes. That removal is not automated yet; until it is, the link is kept.
- A public connection you chose to make (above) is permanent, by your choice.
- You cannot ask us to delete the internal link early: otherwise someone could influence a consultation and then erase the evidence.

## Your choices

- Whether to reveal your name after a conversation closes is entirely your choice — and permanent if you do.
- Email updates are opt-in.

## Who runs this, and changes to this notice

Please contact https://meta.wikimedia.org/wiki/user:Effeietsanders for further questions. 
