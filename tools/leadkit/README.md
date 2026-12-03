# Lead kit for the FloydBot lead bots

Instructions and helpers for the three bots that run head to head with the GrokBots on the Mac mini.
Everything here works without signing in to any site.

| File | What it does |
|---|---|
| `bots/psi-intel.md` | PSI Intel Monitor instructions (daily 7:00 ET). A list of 5 to 8 named, verified leads: City-case owners and listing agents of older homes, flips first. |
| `bots/simple-man-daily.md` | Simple Man Daily instructions (weekdays 7:30 ET), spoken briefing for Dave with 3 to 6 leads: apartment owners and contractors with City orders, rentals newly for sale, older-home listings. |
| `bots/rr-seo-watch.md` | R&R SEO Watch instructions (weekdays 8:00 ET), plus a short daily leads section: City cases on apartment and commercial buildings, weather alerts, local fire and flood news. |
| `lead_sources.py` | `indy-code [--use apt,com,res]`: Marion County code-enforcement cases from the last N days on business-owned property, with the City's record URL, the owner's mailing address and property use from the county assessor; apartments and the most cases first; vacant lots, parking lots and closed cases with no order left out. Private individuals are excluded. `ledger show/check/add`: the one already-sent list all three bots share (`DELIVERED-ALL.md` beside the script). |
| `make_audio.py` | Turns a briefing script into `.m4a` with macOS `say`, one paragraph at a time with retries, because `say` can hang on long text. |

Lead sources the bots use, all public and without sign-in (tested from the Mac on 2026-12-03):

- City of Indianapolis open data, code enforcement (`lead_sources.py indy-code`): named landlord and investor companies, cases opened in the last 3 days.
- Redfin city searches (built before 1975 or 1985, listed in the last 3 days), read in Safari, then each home's Zillow page for the listing agent, email and price history (flips, rentals newly for sale). Redfin county pages go to the wrong state and Redfin listing pages block bots, so the bots use city pages and Zillow.
- Craigslist Indianapolis gigs, read in Safari only (a plain fetch gets nothing).
- r/indianapolis search only.
- NWS alerts and Google News RSS for fire and flood news (R&R).

Dropped: Facebook group searches (nothing could be verified). Not reachable without an account: X, Nextdoor posts, old.reddit.

On the Mac the helpers live in `/Volumes/Storage/FLOYDBOT-data/lead/`, and the instructions are loaded into the bots from there.
