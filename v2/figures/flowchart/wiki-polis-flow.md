# wiki-polis flow diagram — assets

How a wiki-polis conversation works, drawn in the production tool's design language
(off-white canvas, `--ink`/`--pass`/`--agree`/`--disagree`/`--spot` tokens, Inter Tight + JetBrains Mono).

## Where the diagram lives

The consultation list renders the diagram as HTML, from
[`frontend/src/features/legacy/consultation-flow.tsx`](../../frontend/src/features/legacy/consultation-flow.tsx),
with every word taken from the message catalogue (`flow-*` in `v2/i18n/en.json`), so it reads in the
page's language and wraps a longer translation instead of overflowing (#420). **That component is
the master.** A change to the diagram's wording goes into `en.json`; a change to its drawing goes
into the component.

The SVG files below are exports for slides, papers, posters and Commons. They are **generated from
the same catalogue** and carry every language in `v2/i18n/*.json` (Commons style: a `<switch>` per
text, a `systemLanguage` child per language including `en`, and English once more without
`systemLanguage` as the default for any other language). A viewer shows the
reader's language; on Commons, the page language or `?lang=nl` on the file page picks it. Lines
wrap to a per-slot character budget; a translation too long for its slot is still written, and the
build prints a warning naming the language and key.

The layout lives in `templates/` (the same drawings, with `data-slot="flow-…"` where the words go).
To regenerate after a catalogue or template change, from the repository root:

```
python3 v2/figures/flowchart/build_translated_svgs.py
```

Don't edit the four SVGs here by hand: the next build overwrites them.

## Updating Commons

`commons_sync.py` maps local files to their Commons titles (for now only `wiki-polis-flow.svg` →
[File:Proto flowchart complete.svg](https://commons.wikimedia.org/wiki/File:Proto_flowchart_complete.svg);
the box files are added once they have titles). To compare (read-only, no login, from the repository root; exit 0 same,
1 different, 2 error):

```
python3 v2/figures/flowchart/commons_sync.py check
```

To upload a new version, **only after Lodewijk's yes for that upload**:

```
COMMONS_BOTPASSWORD_FILE=/path/to/botpassword python3 v2/figures/flowchart/commons_sync.py upload wiki-polis-flow.svg --summary "what changed" --yes
```

It refuses without `--yes` or when Commons already has this exact version, and afterwards confirms the
Commons sha1 equals the local one. It logs in with a bot password of the account **Eiabot**
(Special:BotPasswords), read from the file named by `COMMONS_BOTPASSWORD_FILE`: line 1 the login
name (`Eiabot@<botname>`), line 2 the password. Lodewijk creates that file and sets the
variable; the agent never reads, prints or creates it.

## Files

| File | What it is |
|---|---|
| `wiki-polis-flow.svg` | Full 1200×600 vector diagram, all languages. An older English-only copy is still served at `/static/wiki-polis-flow.svg` for links made to it, but no page uses it. |
| `wiki-polis-flow.png` | Raster export of the full diagram in English, for places that can't take SVG. |
| `box-1-explore.svg` | Standalone "Explore the questions" panel (380×326), all languages. |
| `box-2-arguments.svg` | Standalone "Map the arguments" panel (380×326), all languages. |
| `box-3-informed-voting.svg` | Standalone "Express informed opinions" panel (380×326), all languages. |

## Re-exporting the PNG at any size

To get a crisp raster at any scale, open
`wiki-polis-flow.svg` in a browser, Figma, or Inkscape and export at the multiple you need
(e.g. 2× = 2400×1200). Fonts: the SVG references **Inter Tight** (headings/body) and
**JetBrains Mono** (the WHAT WE LEARN labels) by name — install them, or substitute, before
exporting if exact metrics matter.

## The three phases

Each phase acts on the **same statement-card motif**, on purpose:

1. **Explore the questions** — pencil-on-card (you write/edit statements) + yes/no vote. → *Clusters of statements.*
2. **Map the arguments** — dashed +/− fields you fill in. → *A pro/con argument map.*
3. **Express informed opinions** — solid +/− chips shown *to* you + a re-vote. → *How the community feels.*

The three outputs converge into **a more balanced policy draft** — a starting point handed back to
the community, not a verdict. (That closing line is documentation caption text and is intentionally
*not* baked into the figure.)

## Colour meaning

Blue `#1f5fa8` = pro / yes · Orange `#a85206` = no · Neutral grey = the "what we learn" info layer
(drawings and lines `#3f3f43`, label `#0c0c0e`, box fill `#f3f3f3` with border `#d3d3d4`) ·
Blue-grey `#34495e` = pencil accent only. The opinion pair is blue/orange, not green/red, so people with
red-green colour blindness can tell them apart; these are the app's `--agree` / `--disagree` tokens.
Opinion blue and orange are reserved to mean agreement and disagreement, never decoration.
