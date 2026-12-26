# Toolforge and Wikimedia compliance requirements

The [WMCS Terms of Use][terms] and [Toolforge rules][rules] apply to this service.
The policy review used [Terms revision 2145322][terms-rev] and
[Rules revision 2239062][rules-rev]. Recheck the live pages when changing a row.
The original code inventory below was recorded at `795f42a0`. It describes controls
and gaps, without certifying the deployment.

[terms]: https://wikitech.wikimedia.org/wiki/Wikitech:Cloud_Services_Terms_of_use
[rules]: https://wikitech.wikimedia.org/wiki/Help:Toolforge/Rules
[terms-rev]: https://wikitech.wikimedia.org/w/index.php?oldid=2145322
[rules-rev]: https://wikitech.wikimedia.org/w/index.php?oldid=2239062
[cross]: https://wikitech.wikimedia.org/wiki/Wikitech:Cloud_Services_Cross_Site_Policy

## Requirements

| # | Requirement | How the app meets it | Enforced by |
|---|---|---|---|
| R1 | **All end-user traffic goes through Toolforge's front proxy; the browser calls no third party.** No CDN script, hosted font, analytics, remote image. Wikimedia counts here too: its pages may be linked, not loaded. | The SPA, its CSS and its fonts are served from `/static` (fonts are self-hosted under `static/fonts`). The browser talks only to the Toolforge origin; the Particiapi/Polis backend is reached server to server. The CSP is `default-src 'self'` with `script-src 'self'` plus a per-request nonce, `style-src 'self' 'unsafe-inline'`, `font-src 'self'`, `connect-src 'self'`, `img-src 'self' data:` and `frame-ancestors 'none'` (see `_security_headers` in `app.py`). It sets no `form-action` and no `base-uri`, and `default-src` does not cover those, so form targets and `<base>` are not restricted by the CSP; organizer-written HTML is limited to a few text tags (`nh3` with `_TEXT_ALLOWED_TAGS`, `app.py`), which leaves out `form` and `base`. | `tests/test_security.py::test_security_headers_on_every_response` (CSP present, `default-src 'self'`, `frame-ancestors 'none'`). `tests/test_third_party_urls.py`: fails if the frontend source, the stylesheets, the built bundle (in the CI `frontend` and `test` jobs), the server-written HTML or the rendered shell and error page name any host other than ours, except as the target of a link (Wikimedia's domains, the CC0 deed, this project's issue tracker). |
| R2 | **No tracking or analytics.** | None is installed, and R1 keeps a tracker from being added unnoticed. The only cookies are the Flask session cookie (`HttpOnly`, `SameSite=Lax`, `Secure` outside debug) and the `uselang` language choice. The server-side Polis session jar never keeps response cookies. | R1 tests above. `tests/test_http_pool.py::test_shared_session_jar_never_stores_response_cookies`. No test covers "no new cookie": gap. |
| R3 | **User agent and forwarded metadata are used only for maintenance** (debugging, security, rate limiting), never for profiling or sharing, and kept minimal. | The app stores no user agent and no IP address in its database (none of the models in `db.py` has such a column). The rate limiter keys on a keyed hash of the account or session identity, not on the raw value. Logs go through a redaction formatter before they reach `uwsgi.log` or Loki. Loki keeps 30 days (`loki-config.yaml`); see `guide_logging.md`. The outbound `User-Agent` on calls to the MediaWiki API names the tool and its address, as the Wikimedia User-Agent policy asks. | `tests/test_security.py::test_ratelimit_identity_key_hashes_forwarded_client_identity` and `::test_ratelimit_identity_key_ignores_untrusted_forwarded_client`. `tests/test_identity_access.py::test_limiter_hashes_account_xid_without_dedicated_secret`. `tests/test_logging.py` (redaction and the JSON formatter). No test checks that a new column is not a user agent or IP: gap. No test pins retention; `uwsgi.log` retention is Toolforge's. |
| R4 | **No collection of other personal data or Wikimedia usernames** beyond §7.2. Review the ID and invitation cases below. | Identity is the OAuth username and user id, a per-conversation pseudonym, and a derived `xid`. No email address is read or stored; reminders go through MediaWiki's email-user and talk-page routes. | `tests/test_auth.py` covers the OAuth callback (what it creates). `tests/test_privacy_boundary.py` keeps opinion content out of the identity tables. No test asserts "no email column": gap. |
| R5 | **A privacy statement users can read.** | `v2/pub_privacy.md` is the source text for it. The public page at `/privacy` is marked DRAFT pending review. | `frontend/src/features/legacy/privacy-page.test.tsx` checks the page. Accuracy still needs human review. |
| R6 | **Open-source licence for the code, with the source public.** | GNU GPL v3 in `LICENSE` at the repository root; the repository is public on GitHub. | None. A removed or changed licence file would not fail a test: gap. |
| R7 | **Contributions carry a stated licence.** | Participants accept CC0 for what they write; the accept-licence text links to the CC0 deed. | Frontend tests in `frontend/src` assert the CC0 link on the join and settings screens (search `publicdomain/zero`). |
| R8 | **Credentials are not in the repository** and are not world-readable on the tool account. | Secrets come from `/run/secrets/wiki-polis/<name>` or environment variables (`_read_secret` in `app.py`); `.env` files are gitignored. | `tests/test_logging.py::test_startup_fingerprint_logs_scheme_not_secrets` (start-up logs name no secret). No repository secret scan runs: gap. |

## What the R1 third-party test checks, and what it cannot

`tests/test_third_party_urls.py` reads files and fails on any absolute URL (`http`, `https`, `ws`, `wss` or scheme-relative) whose host is not
ours (the two exact hosts `wiki-polis.toolforge.org` and `wiki-polis-dev.toolforge.org`; every other `*.toolforge.org` host is someone else's tool and counts as a third party). The host is parsed with `urllib.parse.urlsplit`, so a user-info prefix such as `en.wikipedia.org:x@` does not hide the real host. Narrow exceptions are written into the test with their reason: links the
user follows (Wikimedia's domains `wikimedia.org`, `wikipedia.org`, `wikidata.org` and `mediawiki.org`, the CC0 deed and this project's GitHub issue tracker, allowed only as an
`<a href>`, or as the compiled JSX anchor `jsx("a",{href:…})` that the bundler writes for one). A link-only URL may also be the visible text of an anchor to that same URL (`<a href="X">X</a>`, or `jsx("a",{href:"X",children:"X"})`), as the contact address on the privacy page is; anywhere else as text it is reported. Wikimedia is link-only because the CSP blocks a load from it like from any other origin: an image from `upload.wikimedia.org` would pass a looser test and then break in production. The second exception is the XML namespace names that SVG and React write into markup but never fetch. A third, for the built bundle only: three exact strings that React and React Router keep in their error messages (`https://react.dev/errors/`, the React Router `picking-a-router` page, and `http://localhost` as a dummy base for URL parsing). They are printed, never requested; a source file naming one is still reported.

It scans:

- `frontend/index.html`, the frontend source (not its tests or the generated API types), and the stylesheets and SVGs under `static/`;
- the built bundle in `static/spa/`. It is gitignored, so a plain `pytest` before `npm run build` skips this part. The CI `frontend` job runs this test file with `REQUIRE_SPA_BUILD=1` right after `npm run build`, and with that variable set a missing bundle fails instead of skipping. The CI `test` job also builds the frontend before pytest and sets the same variable;
- resource attributes (`src`, `href`, `action`, every `srcset` candidate, CSS `url()` and `@import`) in the Python modules that write HTML (`app.py`, `error_pages.py`, `maintenance.py`). A module on that list that no longer exists fails the test, so a move cannot make the scan pass with nothing checked;
- the rendered SPA shell and the 404 page.

It cannot see a URL assembled at run time (`'https://' + host`), data fetched from our own
origin that itself contains a URL, or a dependency that loads a third party only when it runs.
For those, the CSP makes the browser refuse a script, style, font, image or connection
from another origin. It does not cover form targets or `<base>` (no `form-action` or
`base-uri` directive), so neither layer alone covers everything, and that is why both exist.

To allow a new host, add it to `OWN_HOSTS` or `LINK_ONLY` in the test, and add
a row here saying why. A third-party host that loads in the browser also needs the CSP to change,
and that is a Toolforge-terms decision, not a code tidy-up.

## Reviewing a change

The [pull request checklist](../../.github/pull_request_template.md) applies to both
the app and its deployment. Check which of these boundaries the change crosses.

- **Browsers and services.** Keep all end-user requests on the anonymizing proxy.
  Check the built bundle with `REQUIRE_SPA_BUILD=1 pytest tests/test_third_party_urls.py`
  from `v2`. Review dynamic URLs, redirects and form targets manually. For each new
  server-side call, review the destination, exact payload, failure logs and retention.
  Sending data from the server still needs review under [the cross-site policy][cross]
  and §§4–5. The same-origin resource rule is this project's stricter default.
- **Identity and retention.** Section 7.2 limits collection to proxy-forwarded user
  agent information for maintenance and OAuth-provided usernames and email addresses.
  It sets no general retention period in days. It expressly excludes §§7.1 and 7.3
  for Toolforge projects. For each allowed field, document the purpose, readers,
  expiry and deletion path, including logs, exports and backups. Compare with
  [the privacy text](../pub_privacy.md). Do not use consent to justify collecting
  additional personal information.
- **Non-public data.** Check authorization before reading, copying or disclosing
  other people's data (§§4.1–4.2). Use synthetic data for tests and omit private
  details from issues and logs. Review the numeric OAuth ID and names supplied by
  organizers in invitations with WMCS before treating them as covered by §7.2.
  That section does not explicitly name either case. See §4.9 for exceptions.

## Operational checks

These require human review. A passing test suite cannot certify a running tool.

| Policy | What to check in this project |
|---|---|
| Terms §§3, 4.1, 4.5–4.6 and Toolforge rules | Keep the service useful to Wikimedia. Do not expose a generic proxy, arbitrary SQL or command execution. Bound background work and API traffic. Check moderation and opt-in controls for abuse, harassment, unlawful content and unsolicited mail. |
| Terms §§4.3–4.4 and 6 | Check source availability and OSI-approved licences for deployed software and dependencies. Verify rights to imported statements, images, fonts and other content as well as participant submissions. Check maintenance and handover arrangements when retiring a tool. |
| Terms §§4.7–4.8 | Follow the Wikimedia trademark policy and make the project's independent status clear. Keep passwords outside the app. Never authenticate against Wikimedia Developer account LDAP. |
| Toolforge rules on posting | Prevent open registration for posting content. Review how a contributor is validated, including who issues access codes and whether a practice session can publish anything. |
| Toolforge rules on processes | Run unattended jobs under a tool account. Submit long or resource-intensive work to the cluster. Keep bastion activity to short operations such as submitting a job. Verify the deployed service and schedules against the repository. |

## Open points

- Gaps named in the table (no cookie test, no "no user agent or IP column" test, no licence-file test, no secret scan) are not built here; each is a candidate for its own small issue.
- Verify the retention promises and the §7.2 identity questions above before removing the draft notice from the public policy.
