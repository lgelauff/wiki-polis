# Reusing a consultation

In **Settings → Basics**, save changes and download the configuration as an organizer or site administrator. The file may contain unpublished organizer text. Review it before sharing.

In **Site admin dashboard → New consultation**, load this JSON file. Review the title, slug, route, language, wiki, goals and seeds. Choose a new slug if the original already exists. The new form starts with invitation-only access. Review admission before creating it. A site administrator can then add roles and invitations in Settings.

Version 1 uses the same `RoundConfiguration` object across routes and deployments. Its `round` section holds the version, short title, recommendation tier and original seed texts with their meta flags. The argument target is an optional goal for each featured statement. A blank target uses the tier recommendation. None of these settings changes the voting budget.

The export excludes votes, results, participant contributions, copied statements, roles, access rules, activity, schedule and wiki approval. It requires the voting database to verify seed status. Unknown versions, wikis, routes or additional fields cannot be loaded. A single import supports up to 200 seeds and a 2 MiB file. A server using manually linked voting conversations can load a setup without seeds. Posting seeds requires a new managed conversation.

Creation never overwrites an existing consultation. If an upstream seed write fails after creation, the form links to the new consultation and counts failures. Check the moderation queue before adding missing seeds by hand.
