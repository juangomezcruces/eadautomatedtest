"""Rules that decide which series the agents collect. Edit these to change the scope."""

from __future__ import annotations

import re

# Country keys in the Master sheet that are not approval of a national head of
# state or government. They are never sent to the agents.
NON_EXECUTIVE_KEYS: dict[str, str] = {
    "Elon Musk": "not a head of state or government",
    "Jeff Bezos": "not a head of state or government",
    "Mark Zuckerberg": "not a head of state or government",
    "Florida": "subnational (US state)",
    "Florida_pres": "subnational sample (US state)",
    "GA": "subnational (US state)",
    "GA_Pres": "subnational sample (US state)",
    "New York": "subnational (US state)",
    "NYC": "subnational (city)",
    "CABA": "subnational (Buenos Aires city)",
    "LibCon": "ideology series, not approval",
    "Chevenement": "not a head of state or government",
    "Montebourg_Eco": "not a head of state or government",
    "Israel_Likud": "party rating, not approval",
    "Israel_NationalUnity": "party rating, not approval",
    "Israel_opposition": "opposition rating, not approval",
    "israel-bibi": "non-standard key (Netanyahu ratings); confirm before collecting",
    "Turkey_TRUST": "trust series, not collected",
    "East Germany": "historical state",
    "West Germany": "historical state",
}

# Series that come from licensed data. The codebook notes that the Gallup World
# Poll cannot be redistributed; its marginals come from Gallup Analytics.
LICENSED = re.compile(r"GALLUP ?WORLD|Gallup World Poll", re.IGNORECASE)

# Cross-national academic survey programs. Their marginals are computed from
# microdata released per wave, so they are collected by hand when a wave is out.
MICRODATA = re.compile(
    r"AFRO ?BAROMETER|ARAB ?BAROMETER|ASIAN ?BAROMETER|CAUCASUS ?BAROMETER|EURO ?BAROMETER"
    r"|LATINOBAR|^LB$|^LB[_-]|LAPOP|AMERICAS ?BAROMETER|\bCSES|Comparative Study of Electoral"
    r"|^ESS$|^ESS[_-]|European Social Survey|^EES|European Election Stud|World Values|^WVS|\bISSP",
    re.IGNORECASE,
)

# A series is "active" when its latest marginal is at most this old.
DEFAULT_ACTIVE_DAYS = 730
# Do not look for a new release sooner than this many days after the last one...
DEFAULT_MIN_DAYS_SINCE_LAST = 21
# ...or sooner than this share of the series' typical interval between releases.
DEFAULT_INTERVAL_SHARE = 0.6

# Source hosts that are internal or unusable as evidence for new data.
INTERNAL_HOSTS = {
    "drive.google.com",
    "docs.google.com",
    "sites.google.com",
    "analyticscampus-gallup-com.proxyiub.uits.iu.edu",
    "executiveapprovaldata.org",
    "executiveapproval.org",
    "eap-test.netlify.app",
}

# Shared hosting and CDN domains: a wildcard on these would open the sandbox to
# anyone's bucket or site, so the allowlist keeps the exact host instead.
SHARED_HOSTING = {
    "amazonaws.com", "cloudfront.net", "googleusercontent.com", "googleapis.com",
    "azureedge.net", "windows.net", "akamaized.net", "fastly.net", "github.io",
    "netlify.app", "vercel.app", "herokuapp.com", "wixsite.com", "wordpress.com",
    "blogspot.com", "substack.com", "medium.com", "squarespace.com", "weebly.com",
}
# Path-style storage endpoints that serve anyone's bucket: never allowlisted.
SHARED_ENDPOINTS = {"s3.amazonaws.com", "storage.googleapis.com", "blob.core.windows.net"}
