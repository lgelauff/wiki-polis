# Private recognition in consultations

> **Deliberate spec** for [#482](https://github.com/lgelauff/wiki-polis/issues/482). Review when a criterion, audience or disclosure decision changes.

## Who sees contributions

**Your contributions** is a private view for the signed-in person with a multi-consultation Wikimedia account. A title links to the consultation. Neither staff nor other participants can select someone else’s view. Practice activity and access-code accounts are separate. No link between a username and a pseudonym appears in the overview.

[Count milestones](../spec_functional-design.md#home-page) recognise participation within each consultation and across real consultations. They give no credit for speed, streaks or repeated changes to an answer. Keep them out of voting, recommendations and public profiles. Avoid rankings, follower counts and author labels that could influence independent judgement. Following a consultation uses the participant’s existing reminder choices. Those choices confer no permission to share activity.

## A featured statement (#486)

Show a single private acknowledgement per consultation after publication. Match an original submission or completed rewording to a confirmed selection by its consultation and Explore statement ID. Require that exact selection in the latest saved public final report. Check the consultation’s moderation snapshot and the saved public and full versions against the same participant exclusion rules as the report and its PDF. When these checks fail, hide the credit and keep only the author’s withdrawal control. Verify the author against the consultation-specific account in Polis and check current approval in Explore and any mapped informed round. Withhold the message on missing evidence, including older reports with no saved public copy. Never infer authorship from similar text, a vote or a copied seed.

The overview returns the acknowledgement and a route to the author’s controls. Opening those controls previews each statement separately, with its published wording, the consultation title and the Wikimedia account name. No public attribution exists by default. Sharing requires a fresh confirmation for that statement after the disclosure warning. No wiki post or other delivery is made.

A link can be read by anyone who receives it. Only the fragment of the link carries the random capability, and the browser presents it to the API in a header. Never log that header. The grant ties the membership and selection to the exact preview and report version. A read repeats the public selection and live authorship checks, including current moderation in both rounds. A new publication or a different preview invalidates the link. The author can withdraw it even if the statement is unavailable. Withdrawal deletes the grant and cannot recall copies. Treat grants as identity links during retention and removal. Never include them in reports, exports, public directories or audit events.

## Before any wider recognition

- **Barnstars (#485).** Eligibility is limited to multi-consultation Wikimedia accounts. The owner ruled out speed and streak awards. A milestone at 50 personal reactions is already private. Whether a barnstar would recognise 50 personal responses or participation in a consultation with 50 responses overall remains undecided. Larger tiers, destinations and delivery also need decisions. No barnstar is awarded or sent.
- **Disclosure (#486).** Every future publication requires a separate, explicit choice for that individual award or action, including each post on a wiki. Preview the exact content, destination and audience. For authorship, say “Others will be able to see which statement you wrote” before confirmation. Allow withdrawal for future displays and explain that recipients and wiki histories may retain earlier copies. Joining, username reveal, reminders and an earlier publication never imply consent.
- **Moderation and research.** Before adding thanks, replies or public links, agree who handles harassment, coordinated voting and attempts to farm credit. Record the deployed criteria, release, activation date and affected consultations in the release log so researchers can compare incentives over time without recording individual achievements.
