"""Application services shared by HTML routes and the versioned JSON API."""

# The User-Agent every outgoing request to a Wikimedia service or canivote carries. It
# lives here, not in app.py, so a service (the wiki-based access provider) can use it
# without importing the app.
MW_USER_AGENT = 'wiki-polis/2.0 (Toolforge tool; https://wiki-polis.toolforge.org)'
