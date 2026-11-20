# CAPTCHA handling options

Research note, 2026-11-20. The app is getting a pluggable CAPTCHA-handler interface with one handler
wired in: "ask the human to solve it in a browser". This note lays out what else could be plugged in
so the owner can decide later. It is research only: nothing was signed up for, no solver was called,
and no solver or unblocker was used on any site (the improvements-run rules forbid it). This is not
legal advice; have a Lithuanian lawyer look at it before anything is public.

Every price carries its source URL and the date it was read (2026-11-20 unless noted). A number I
could not read on the vendor's own page is marked **unverified**. Vendor speed and success figures
are marketing claims, not measurements.

## Recommendation (three sentences)

Ship the human-in-the-loop handler alone and treat any CAPTCHA as "skip this source, tell the owner":
at tens of pages a day that is a rare, 30-second chore. The one wall that really stops us is aruodas's
PerimeterX, which none of the four mainstream solvers lists, whose session cookie lasts about 5.5
minutes, and which sits on a site that disallows all crawling, so a solver there would buy
circumvention evidence rather than coverage. If the owner wants a solver later, add it only for a
Cloudflare challenge on a site whose terms he has read and that does not ban bots (alio.lt is the
candidate once its terms are read; skelbiu's clause 8.2.3 rules it out), where CapSolver or 2Captcha
cost a few dollars a month at this volume, and expect to have to replay the solved session from the
same IP and browser fingerprint.

## Which of our sites show a CAPTCHA or challenge at all

Seen by plain `curl` with an honest user agent on 2026-11-20 (details in `OFFICIAL_CHANNELS.md`),
plus the earlier finding in `ACCESS_OPTIONS.md`.

| Site | What a plain HTTP client meets | Type | Source |
|---|---|---|---|
| aruodas.lt | HTTP 403 "Access to this page has been denied", PerimeterX collector calls | **PerimeterX / HUMAN** (behavioural, sometimes "press and hold") | `ACCESS_OPTIONS.md` recon 2026-11-15. Not re-fetched today (robots.txt disallows everything for `*`). Whether it escalates to press-and-hold: **unverified** |
| skelbiu.lt | `/sitemap.xml` returned 403 with Cloudflare "Attention Required!" and a captcha container; the home page and a search page returned 200 | Cloudflare, per-path | seen today. `ACCESS_OPTIONS.md` recorded a 403 plus captcha on listing pages earlier |
| alio.lt | Home page and `/sitemap.xml` returned 403, `cf-mitigated: challenge`, "Just a moment..." | Cloudflare managed challenge (JS, may show Turnstile) | seen today |
| domoplius.lt, realu.lt, capital.lt, rasknt.lt | Nothing. Served behind Cloudflare in places (`server: cloudflare`) but no challenge on any request | none seen | seen today |
| meguvosbustas.lt, pamario-nt.lt, alginosnt.lt, kretingosskelbimai.lt, ntseptynetas.lt | Nothing | none | seen today |

No site showed reCAPTCHA, hCaptcha or DataDome. So the only solver features that matter here are
"Cloudflare challenge / Turnstile" (alio, parts of skelbiu) and "PerimeterX" (aruodas).

## Option 1: human in the loop (free)

The handler pauses the run, shows the challenge in a real browser, the owner solves it, the run
continues from that browser session.

- **Cost to the owner:** a few seconds to a minute per challenge (my estimate, **unverified**) plus
  being at the machine. A scheduled night run cannot use it unattended; it would have to wait for him
  or skip the source and send a notification.
- **How long a solve lasts (what decides how often he is asked):**

| Challenge | Lifetime of what the solve produces | Source (read 2026-11-20) |
|---|---|---|
| PerimeterX / HUMAN | session cookie `_px2`/`_px3`: **5.5 minutes**; `_pxvid`/`_pxhd`: 1 year. The `_px3` HMAC is checked against the user agent | HUMAN cookie table, as recorded in `ACCESS_OPTIONS.md` (not re-read today) |
| Cloudflare challenge | `cf_clearance` cookie: **30 minutes by default**, Cloudflare recommends 15 to 45 minutes, set per zone by the site owner. Cloudflare says the cookie is "securely tied to the specific visitor and device it was issued to" | default and range: Cloudflare Challenge Passage page, via a web-search summary of https://developers.cloudflare.com/fundamentals/security/challenge-passage/ (page itself not read); binding sentence: https://developers.cloudflare.com/cloudflare-challenges/concepts/clearance/ |
| Cloudflare Turnstile widget token | **300 seconds**, single use (this is a form token, not a browsing session) | https://developers.cloudflare.com/turnstile/get-started/server-side-validation/ |
| reCAPTCHA token | **2 minutes**, verified once | https://developers.google.com/recaptcha/docs/verify |
| hCaptcha token | expires after **120 s by default**, single use | https://docs.hcaptcha.com/ |
| DataDome cookie | **unverified** (its docs URL returned 404) | n/a |

- **What this means in practice:** a solved PerimeterX session cannot be handed to Scrapy and
  replayed for days (this matches the "does not hold" finding in `ACCESS_OPTIONS.md`). The only
  workable human pattern is to run the fetch inside the same browser that was just solved, within
  minutes. For Cloudflare the window is about half an hour, so one solve could cover a whole
  evening's batch for alio or skelbiu if the fetches come from that same browser, IP and fingerprint.
  Handing the cookie to a different client (Scrapy, curl_cffi) is the fragile step. **Unverified** for
  these specific sites; I did not try it.

## Option 2: solver services

Prices below are what each vendor's own page showed on 2026-11-20. Solve times and success rates are
vendor claims.

| Service | Price per 1,000 solves (as shown) | Types relevant to us | Speed and success (vendor claim) | Source |
|---|---|---|---|---|
| **2Captcha** | reCAPTCHA v2 EUR 0.99 to 2.8; v3 EUR 1.4 (score <= 0.3) or EUR 2.8; **Cloudflare Turnstile EUR 1.4; DataDome EUR 1.4**. hCaptcha, PerimeterX and Cloudflare Challenge were **not listed** on the pricing page | Turnstile (including "Turnstile captcha on Cloudflare Challenge pages"), DataDome, reCAPTCHA. No hCaptcha or PerimeterX section in the API docs text I could read (read 200 of 243 K characters; the API client README found by search lists hCaptcha, **unverified**) | Pricing page shows "0 sec." for every type, so no usable figure | https://2captcha.com/pricing , https://2captcha.com/2captcha-api |
| **CapSolver** | reCAPTCHA v2 $0.8; v3 $1.0; v3 Enterprise $3.0; AWS WAF $2.0; **Cloudflare Turnstile $1.2; Cloudflare Challenge $1.2**; "package market" saves "up to 50%" | reCAPTCHA, Turnstile, **Cloudflare Challenge**, AWS WAF, GeeTest. hCaptcha, DataDome, PerimeterX **not mentioned** | Turnstile under 3 s, Cloudflare Challenge under 10 s, reCAPTCHA v2 under 5 s. No success percentage | https://www.capsolver.com/ (the `/pricing` URL returned 404) |
| **Anti-Captcha** | image $0.5 to 0.7; reCAPTCHA v2 $0.95 to 2; v3 $1 to 2; reCAPTCHA Enterprise $5; **Turnstile $2**; GeeTest $1.8; Arkose $3; Amazon WAF $2 | reCAPTCHA, Turnstile, Arkose, GeeTest. hCaptcha, DataDome, PerimeterX **not mentioned** | none on the page | https://anti-captcha.com/ |
| **CapMonster Cloud** | reCAPTCHA v2 $0.60 (tokens); v3 $0.90; v2 Enterprise $1.00; v3 Enterprise $1.50; **Cloudflare Turnstile $1.30; Cloudflare Bot Challenge $1.30**; Amazon WAF $1.40 | reCAPTCHA, Turnstile, Cloudflare Bot Challenge. DataDome appears only in a "show all" list; hCaptcha and PerimeterX not mentioned | 97 to 99% listed per type; "5 to 10 seconds" in one user review quoted on the page | https://capmonster.cloud/ |
| **NopeCHA** | Flat plans: Starter $4.99/month, Basic $19.99, Professional $49.99, Enterprise $99.99 (monthly); quotas stated per day (2,000 / 20,000 / 80,000 / 200,000). Per-1,000 prices are **not stated**; any per-solve figure I could compute depends on how the page counts "solves", so I give none | Page body does not list supported types (meta mentions reCAPTCHA and hCaptcha; points to a GitHub README) | "Fast / faster / prioritized" only | https://nopecha.com/pricing |
| **PerimeterX-specific vendors** (claims **unverified**, found by web search, not tested) | EzCaptcha: PerimeterX **press-and-hold $2.0 per 1,000**, invisible-cookie variant $0.5 per 1,000 (read on its own docs page). Takion: about $0.004 per request (search snippet only; its page shows no price). Capzy: "from $0.001 per solve" (search snippet only) | These return `_px3`/`_pxvid` cookies for PerimeterX. Takion says it needs your own session proxy and the same user agent you will replay | Takion: "about 100 ms to generate the payload", hold captcha async "in seconds". CaptchaSonic: 6 to 12 s median. No independent test found | https://ezcaptcha.atlassian.net/wiki/spaces/IS/pages/616726537/PerimeterX , https://takionapi.tech/bypass/perimeterx , https://github.com/capzy-ai/Perimeterx-Solver |

Key facts for the decision:

- **Only the niche anti-bot vendors claim PerimeterX.** The four mainstream services (2Captcha,
  CapSolver, Anti-Captcha, CapMonster) do not list it on the pages I read. (A "not listed" on a
  summary of a long page is weaker than "not offered", but it is what I could confirm.)
- **A PerimeterX session depends on IP and user agent.** The niche vendors' own docs say the cookie
  must be used from the same proxy and user agent, so a solver there also means a residential proxy
  and a replay client, i.e. the stealth setup that `ACCESS_OPTIONS.md` and the owner's earlier "no
  captcha solving, no stealth plugins" decision (#15) already exclude.
- **Cloudflare is where solvers are mature**, with explicit "Cloudflare Challenge" or "Turnstile on
  challenge pages" tasks at about $1.2 to $2 per 1,000. But a solved `cf_clearance` is tied to the
  device, so the follow-up requests must look like the browser that solved it. Our alio spider only
  gets 200 from curl_cffi (Chrome TLS) and 403 from Scrapy's own client (`ACCESS_OPTIONS.md`), which
  suggests fingerprint checks sit behind the challenge. Whether a solver token would work with
  curl_cffi: **unverified**.

## Terms of service and legal risk

Plainly, for a personal single-user tool that republishes nothing:

- **The vendors' own terms put the risk on the customer.**
  - CapSolver (https://www.capsolver.com/terms, read 2026-11-20, no date shown): bans "any form of
    collection of non-public information", use "that poses a security risk to the website" and
    illegal, fraudulent or abusive use; says "you shall be solely responsible for your use of our
    Services" and that you indemnify CapSolver; liability is capped at fees paid; it "does not
    address the terms of target websites".
  - 2Captcha: its terms page (https://2captcha.com/terms) returned 404 and search did not find the
    text. **Unverified.** A security vendor's commentary says the legal burden "falls on the
    customer" (Radware, https://www.radware.com/cyberpedia/bot-management/how-2captcha-works/,
    third party, not 2Captcha).
  - Anti-Captcha: the pages I could read (https://anti-captcha.com/legal/aup) look like the policy
    for using its own website (bars "automated use of the system"); the API service agreement
    (`/legal/serviceagreement`) was not read. **Unverified.**
  - CapMonster, NopeCHA and the niche PerimeterX vendors: terms not read. Takion's page says its tool
    is for data you are authorised to access, "can be abused for fraud", and gates trials behind a
    use-case conversation (https://takionapi.tech/bypass/perimeterx, read 2026-11-20).
- **Per site (see `ACCESS_OPTIONS.md` for the EU/Lithuania background):**
  - **aruodas.lt:** robots.txt disallows all crawlers for `*` (read today) and PerimeterX actively
    blocks bots. Its own terms are **unverified** (page unreachable), but the sister site's terms
    ban bots. Using a solver here is deliberate circumvention of a site that said no twice. That is
    the fact pattern that counts against you in a database-right, contract or unfair-competition
    claim and under the draft EDPB web-scraping guidelines. A personal, non-commercial use makes a
    claim less likely, not lawful.
  - **skelbiu.lt:** clause 8.2.3 bans automated tools, bots and scrapers (carried over from
    `ACCESS_OPTIONS.md`). A solver would add circumvention on top of a contract breach. Not
    recommended.
  - **alio.lt:** terms **unverified** (the site was not reachable). Read them first; if they ban
    bots, the answer is the same as skelbiu.
  - **domoplius.lt:** no CAPTCHA, so no solver question, but its ToS bans robots collecting content
    (read today, see `OFFICIAL_CHANNELS.md`).
  - Others: no CAPTCHA seen.
- **Practical enforcement risk for one person at tens of pages a day is a block or a cease-and-desist
  letter, not a lawsuit.** That is my judgement, not a source. The legal exposure grows with any
  public use, with storing anything personal, or with a written "no" from the operator that you then
  ignore.

## Cost at this app's real volume

Volumes: today's scope (Kretinga houses, about 10 to 30 requests a day per blocked site, from
`ACCESS_OPTIONS.md`), the same with a margin, and the national scale that document used. Worst case
is one solve per request, which is the PerimeterX case (5.5 minute session). Arithmetic is price per
1,000 times solves; dollars and euros are not converted.

| Service and task (price per 1,000) | 900 solves a month (about 30 a day) | 3,000 a month (100 a day) | 90,000 a month (3,000 a day) |
|---|---|---|---|
| Human in the loop | $0 (owner time) | $0 (owner time, probably too many interruptions) | not workable |
| CapSolver, Cloudflare Challenge ($1.2) | $1.08 | $3.60 | $108 |
| CapMonster, Cloudflare Bot Challenge ($1.30) | $1.17 | $3.90 | $117 |
| 2Captcha, Turnstile (EUR 1.4) | EUR 1.26 | EUR 4.20 | EUR 126 |
| Anti-Captcha, Turnstile ($2) | $1.80 | $6.00 | $180 |
| EzCaptcha, PerimeterX press-and-hold ($2.0, vendor docs) | $1.80 | $6.00 | $180 |
| Takion, PerimeterX (about $0.004 per request, search snippet, **unverified**) | $3.60 | $12 | $360 |
| NopeCHA Starter ($4.99 a month flat, 2,000 solves a day per its page) | $4.99 | $4.99 | exceeds the daily quota |

Things the table leaves out: minimum top-ups and deposit rules (not checked, **unverified**), the
residential proxy a PerimeterX solve needs (`ACCESS_OPTIONS.md` puts Lithuanian residential at about
$0.8 to $6.6 per GB), and failed solves that still bill. At our size the solver fee is a few dollars
a month. The cost that matters is not money.

## Decision checklist for the owner

1. Is the CAPTCHA on a site whose terms you have read and that does not ban bots? If it is
   aruodas or skelbiu, the answer from `ACCESS_OPTIONS.md` and this note is no.
2. Is the data worth it? Measure the aruodas coverage gap first (the 30-minute hand count in
   `ACCESS_OPTIONS.md`); if small, the question disappears.
3. Would a written permission or a feed from the operator remove the CAPTCHA question altogether?
   (See the ranked list in `OFFICIAL_CHANNELS.md`.)
4. If you still want a solver for a Cloudflare challenge, use a pay-as-you-go service, keep the
   interface pluggable as planned, log every solve, and keep the human handler as the fallback.

## What I could not verify

- 2Captcha's terms (404) and its hCaptcha and PerimeterX support (pricing page and API-doc text I
  read do not show them; 43 K characters of its API page were not read).
- Anti-Captcha's API service agreement, and CapMonster's, NopeCHA's and the niche vendors' terms.
- Any independent success rate for any solver, and any solver's behaviour against these specific
  sites (I ran none).
- The DataDome cookie lifetime, and Cloudflare's 30-minute default from the page itself (only a
  search summary of it).
- Whether aruodas shows press-and-hold or only the 403 block page to a normal browser, and aruodas's
  terms.
- Minimum deposits and volume discounts at each vendor.
