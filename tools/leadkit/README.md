# Lead kit for the FloydBot lead bots

Instructions and helpers for the three bots that run head to head with the GrokBots on the Mac mini.
Everything here works without signing in to any site.

| File | What it does |
|---|---|
| `bots/psi-intel.md` | PSI Intel Monitor instructions (daily 7:00 ET). Must deliver at least one named, verified lead or say where it looked. |
| `bots/simple-man-daily.md` | Simple Man Daily instructions (weekdays 7:30 ET), spoken briefing for Dave. |
| `bots/rr-seo-watch.md` | R&R SEO Watch instructions (weekdays 8:00 ET). |
| `lead_sources.py` | `indy-code`: Marion County code-enforcement cases from the last N days on business-owned property, with the City's record URL and the owner's mailing address from the county assessor. Private individuals are excluded. |
| `make_audio.py` | Turns a briefing script into `.m4a` with macOS `say`, one paragraph at a time with retries, because `say` can hang on long text. |

Lead sources the bots use, all public and without sign-in (tested from the Mac on 2026-12-03):

- City of Indianapolis open data, code enforcement (`lead_sources.py indy-code`): named landlord and investor companies, cases opened in the last 3 days.
- Zillow and Realtor.com new listings of older homes: the listing agent.
- Craigslist Indianapolis gigs: homeowners asking for plumbing help, dated.
- reddit.com search (old.reddit now requires a login) and Google, past week, for public Facebook group and Nextdoor posts. A post that asks for a login is not used.

Not reachable without an account: X, Nextdoor posts, old.reddit.

On the Mac the helpers live in `/Volumes/Storage/FLOYDBOT-data/lead/`, and the instructions are loaded into the bots from there.
