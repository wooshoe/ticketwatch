# Feasibility review (Dec 23, 2026)

## Sources
- **Front Gate catalog and event pages:** robots.txt disallows only `/cart/`, `/checkout/`, `/job/` and `/user/`. However, the pages link Ticketmaster's Terms of Use, which prohibit robots, spiders, scrapers or other automated means without express written permission. TicketWatch does not fetch them.
- **fvdedinthepark.com:** refused automated fetching under its robots rules. TicketWatch does not fetch it.
- **Ticketmaster Discovery API:** free key, covers Front Gate. It returns listings, status, sale and presale windows, and min/max face value (US, CA, AU, NZ, MX). It does not return fees, tax or layaway terms. **Whether FVDED appears needs to be confirmed with a dry run once the key is set.**
- **Bank of Canada Valet API (`FXUSDCAD`):** free, no key, one official rate per business day.

## Dec 23 manual check (all three passes match the build-plan references)
| Pass | Base | FMF fee | Service | Tax | Total |
|---|---:|---:|---:|---:|---:|
| Weekend GA | 329.99 | 12.00 | 67.79 | 20.49 | 430.27 |
| Weekend GA+ | 359.99 | 12.00 | 71.81 | 22.19 | 465.99 |
| Weekend VIP | 469.99 | 12.00 | 86.55 | 28.43 | 596.97 |

The $12 fee is labelled "FMF Fee" (the plan called it a facility fee). Tax is 5% of base plus fees. Pages show "Maximum reached" to signed-out visitors, so a page alone can't reliably show availability.

## Cost
GitHub Free includes 2,000 Linux minutes a month for private repos, and a weekly run uses about 3 minutes. Telegram, the Discovery API and the Bank of Canada are free. Set the Actions budget to $0 to rule out charges.

## Known limits
- All-in totals are **estimates** until a source with full breakdowns is authorized.
- Layaway and payment-plan terms can't be monitored without page access. The code supports them if a permitted source provides them.
- Weekly sampling can miss short sales.
- `offsale` from the API is not treated as sold out.
