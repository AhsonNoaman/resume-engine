# Ahson Noaman: everything, in one place

Generated from `bank.yaml`. Edit that file, then run `python engine/doc.py`.

## Contact

- ${APPLICANT_PHONE} | ${RESUME_EMAIL} | linkedin.com/in/ahson-noaman | ahsonnoaman.vercel.app
- Home base: New York, NY until 2026-12-18; then Toronto, ON

## Rules every resume follows

- No em dashes or en dashes anywhere. Plain hyphens in date ranges.
- One page. Experience first, education near the bottom.
- Call it the negative-balance recovery service or the recovery service. Never the internal codename.
- Uber. No team name, no manager name, no launch codename. Say the Northern Ontario launch.
- Uber. The LLM tool and the dashboards were handed off. Do not claim they still run.
- Uber. He left before the Courier experiment produced results. Describe the design, not an outcome.
- Gemini. Stock rewards are regular fractional stocks, not onchain stocks. No stock ticker for Gemini.
- Gemini. Use the book of about $165M for product, startup and operations roles. Drop it for banks and asset managers.
- Say wrote only for documents he authored.
- 1Password. Listed as an intern with the future dates and a description of the job. Never the word incoming.
- 1Password. Only where it helps. Off for product, design, sales and growth roles, where product to finance reads as moving away. On where finance is adjacent and it reads as a buildup.
- Leave out the Laurier Digital Asset Investment Club. It has no online presence.
- Do not print a work authorization line. That question is answered on the form.
- Coursework. Only courses on the transcript.
- Same graduation date and same titles for every application to one company.
- Capstone numbers. Always the 15+ interviews and about $1.3B/yr set. The older 8 interviews and $20M+ pipeline set is retired.

## Graduation date and degree line

- Default: Expected Dec 2027.
- Already used Dec 2027 with: Uber, Coinbase, Robinhood, Figure, Bain, Red Hat, N1.
- Already used Apr 2028 with: Google, Microsoft, Epic Games, 1Password, Wealthsimple, Palantir, Tesla, NVIDIA, Zipline, Visa, Cloudflare, Intuit, IMC, Pinterest, Lucid Software, Zoox, Addepar, Amazon, UBS, Tower Research, VanEck, Meta.
- Degree line: Bachelor of Business Administration, Minor in Computer Science. Without the minor for: Bain, Zipline.

## Experience

### 1Password: Finance Operations Intern

Remote, Canada | Jan 2027 - Apr 2027

**Facts**

- Winter 2027 term, remote from Canada. Offer accepted Dec 1, 2026.
- The role covers accounts payable, accounts receivable, process automation and special projects.
- Only describe the job. No accomplishments until the term has happened.

**Resume bullets** (strongest first)

- Winter 2027 term on the Finance Operations team: accounts payable (vendor invoices, corporate card transactions), accounts receivable (customer billing, deposit reporting), and AI automation of finance workflows.

### Gemini: Product Manager Intern

New York, NY | Sep 2026 - Dec 2026

**Facts**

- Sep 1 to Dec 18, 2026, New York. Product manager intern on the fraud and risk side. The recovery service and its follow-on strategy were about 80% of the term.
- Recovery service. What it is: the service that sells a customer's assets to cover a negative balance after a deposit is returned (ACH returns, card chargebacks) and a 5-day cure period passes.
- Recovery service. Sizing in Databricks SQL: a book of about $165M. $9.2M/yr in losses after $7.6M/yr recovered. A $1.3M/yr prediction-contract gap. $3.8M/yr in projected upside.
- Recovery service. Roadmap: a v1/v2/v3 feature map across 15 dimensions (assets, triggers, cure periods, emails, exclusions, admin tooling and more). Engineering, Risk and Legal adopted it as the 6 to 9 month plan. Teammates called it the most detailed they had seen at the company.
- Recovery service. Prioritization: 20+ features sorted into launch blockers, fast follows and later versions, each with acceptance criteria. MVP scope cut to legacy parity to ship on schedule.
- Recovery service. Wrote the PRD, the success criteria and the OKRs. Success metrics are per-asset recovery and collection rate, tracked in Datadog. The recovery dashboard was ported off a legacy system with Engineering and Data Science.
- Recovery service. Team rhythm: leads every daily standup for 8 people across Engineering, Risk, Legal and Compliance, well over 25 of them, including two weeks covering for the manager. Linear rebuilt with 13 dated milestones. Weekly status update that executives read, synced to Slack.
- Recovery service. Policy with Legal: accounts in bankruptcy, under sanctions or on law-enforcement hold are never liquidated, checked at queue and again at execution. Drafted the immediate-seizure policy (operational error, confirmed fraud, prediction contracts).
- Recovery service. Design: the Ops admin tool (queue view, bulk add with dual control, account detail, audit history, permission-gated approvals) and its next version. One modular customer email replacing three, plus push copy under 160 characters.
- Recovery service. Launch: wrote the pre-launch checklist, won Legal and Compliance sign-off, presented the walkthrough on Nov 10 to Ops, Customer Support, Fraud and Compliance. Launched November 2026.
- Recovery service. Also scoped: clawback of rewards earned by fraudulent card accounts, and seizure of prediction contracts.
- Collections strategy (November). Wrote Gemini's first strategy for balances the service cannot recover: liquidation, then demand letters, then a licensed collections agency, with handoff rules and owners.
- Collections strategy. Evidence: since May, 152 accounts got a demand letter, $829K was at stake and $30.5K came back (3.7%). 86% never replied.
- Collections strategy. Finding by balance band: under $4K recovers about 12% but is 7% of dollars owed. $4K to $50K is 75% of dollars and recovers under 3%.
- Collections strategy. With a data scientist, flagged that the dataset mixed customer payments with liquidation proceeds before it reached a decision doc.
- Collections strategy. Compared two agencies on fees (25% to 35% contingency), licensing, compliance and credit reporting. Proposed a pilot of about 1,000 accounts in Q1 2027, judged on net recovery after fees.
- Collections strategy. Legal checks: FDCPA scope, unfair-practices law, state collection laws. Wrote handling for account-takeover claims, payment plans, customers 55+ and bankruptcy. Ran discovery through a weekly working group with Fraud Ops, Legal, Compliance, Risk and Accounting.
- Stock rewards on the Gemini Credit Card. The card is Gemini's second-largest revenue driver. Helped pitch stock rewards on customer demand for equities. Cardholders earn fractional stock rewards (regular stocks, not onchain) and can change their selection at any time.
- Stock rewards. Owned design and requirements across 5 surfaces: web dashboard and card activity, reward picker, mobile rewards history, referrals and the admin portal. Made the Figma mockups himself with Figma MCP and Claude.
- Stock rewards. Ran a 1-hour review that closed 7 open decisions, including descoping one feature on legal risk and cutting reward statuses from 5 to 4. Specified the reward lifecycle data model. Solved the sub-dollar case with fractional shares at 3 decimals.
- Stock rewards. Delivered the today-versus-proposed design deck. It cleared Compliance and the partner bank returned comments in mid-November. Worked with Marketing on how to take it to market.
- Stock rewards. Scoped referral economics (50 a year cap, 10 bonuses of $250, $5,000 ceiling), a KYC field comparison across products, and a combined card and equities onboarding flow.
- Secure document exchange (cancelled Oct 29). Wrote the phase 3 PRD to bring document exchange into the mobile and web apps, replacing a $36K/yr vendor. Finished a 20-case end-to-end test plan and tested the earlier release with Support.
- Analytics migration. Interviewed internal analytics users across teams before a move from Mixpanel to an internal event stream. Found a 40% drop-off at one step of the equities onboarding funnel.
- Tools: Figma, Figma MCP with Claude, Claude Code, Cursor, Databricks (SQL, Genie), Looker, Datadog, Mixpanel, Linear, Slack, Braze, Zendesk, Jira.
- Internal figures. Confirm with the manager which numbers can go on a page that leaves Gemini.

**Resume bullets** (strongest first)

- Led product for the rebuild of Gemini's negative-balance recovery service through its November 2026 launch: wrote the PRD, success criteria, and the roadmap Engineering, Risk, and Legal adopted as the 6 to 9 month plan, and led the daily standup for an 8-person team.
  - Shorter: Led product for the rebuild of Gemini's negative-balance recovery service through its November 2026 launch: wrote the PRD, success criteria, and the 6 to 9 month roadmap, and led the daily standup for an 8-person team.
- Sized a negative-balance book of about $165M in Databricks SQL: $9.2M/yr in losses after $7.6M/yr recovered, six months of outcomes by balance band, and a $3.8M/yr upside that made the case to rebuild the recovery service.
  - For banks and asset managers: Sized the recovery problem in Databricks SQL: $9.2M/yr in losses after $7.6M/yr recovered, six months of outcomes by balance band, and a $3.8M/yr upside that made the case to rebuild the recovery service.
- Owned requirements and design for stock rewards on the Gemini Credit Card, its second-largest revenue driver: helped pitch it on market demand for equities and aligned Legal, Compliance, Marketing, and the partner bank.
  - Shorter: Owned requirements and design for stock rewards on the Gemini Credit Card, its second-largest revenue driver.
- Set the KPIs (collection rate, per-asset recovery) tracked in Datadog, wrote the weekly status update executives read, and caught a dataset mixing two payment sources before a decision was made on it.
  - Shorter: Set the KPIs (collection rate, per-asset recovery) tracked in Datadog and wrote the weekly executive update.
- Wrote and presented Gemini's first collections strategy (demand letters, then a collections agency) for balances the service cannot recover.
  - Shorter: Wrote and presented Gemini's first collections strategy (demand letters, then a collections agency).
- Found that 75% of unrecovered dollars sat in a balance band recovering under 3%, compared two collections agencies on fees and licensing, and proposed a 1,000-account pilot judged on net recovery.
- Prioritized 20+ features into launch blockers, fast follows, and later versions with acceptance criteria, and cut MVP scope to legacy parity so the team shipped on schedule.
  - Shorter: Prioritized 20+ features into launch blockers and fast follows and cut MVP scope to ship on schedule.
- Designed 5 customer and admin surfaces for stock rewards in Figma and ran the 1-hour review that closed 7 open product decisions, including cutting reward statuses from 5 to 4.
  - Shorter: Designed 5 customer and admin surfaces in Figma and ran the review that closed 7 open product decisions.
- Wrote the pre-launch checklist, won Legal and Compliance sign-off, and presented the launch walkthrough to Ops, Customer Support, Fraud, and Compliance.
  - Shorter: Wrote the pre-launch checklist and won Legal and Compliance sign-off ahead of the November launch.
- Set with Legal which accounts are never liquidated (bankruptcy, sanctions, law-enforcement hold), checked at queue and again at execution, and drafted the immediate-seizure policy.
- Designed the Ops admin tool for the service (queue view, bulk add with dual control, audit history, permission-gated approvals) and one modular customer email that replaced three.
- Interviewed internal analytics users before a move from Mixpanel to an internal event stream and found a 40% drop-off at one step of the equities onboarding funnel.
  - Shorter: Interviewed internal analytics users and found a 40% drop-off at one step of an onboarding funnel.
- Rebuilt the project plan in Linear with 13 dated milestones and a weekly status update synced to Slack for executive visibility.
  - Shorter: Rebuilt the project plan in Linear with 13 dated milestones and a weekly status update for executives.
- Scoped clawback of rewards earned by fraudulent card accounts and seizure of prediction contracts as follow-on phases of the service.
  - Shorter: Scoped clawback of rewards earned by fraudulent card accounts as a follow-on phase of the service.
- Wrote the phase 3 PRD to bring secure document exchange into the mobile and web apps, replacing a $36K/yr vendor.
  - Shorter: Wrote the phase 3 PRD to bring secure document exchange in-app, replacing a $36K/yr vendor.

### Uber: Strategy & Operations Intern

Toronto, ON | May 2026 - Aug 2026

**Facts**

- May to Aug 2026, Toronto, Uber Canada. Small Strategy and Operations team on the rider and marketplace side, plus tools built for the B2B sales teams (Uber for Business, Transit, Health).
- Capstone. Mandate: find the government money Uber Canada was not capturing. No playbook existed. 40+ federal and provincial programs scanned with a scoring model built from scratch. 15+ interviews across the Transit, Health and Uber for Business sales teams.
- Capstone. Sizing: about $1.3B/yr, sized for the first time. Transit about $200M. Health about $975M, including an $825M/yr payer pool nobody worked. Uber for Business Government about $100M (Crown corporations, federal taxi vouchers, safety-ride programs).
- Capstone. Real problem found: the owners sat in the US with no Canada point person, so leads fell between teams. Fix proposed: a three-question routing map, one shared tracker and a quarterly Canada review with leadership.
- Capstone. Results during the summer: the $825M/yr payer pool was added to the mid-market team's book. A provincial pilot of about $2.5M/yr was caught falling between teams. A Mohawk Medbuy inquiry was routed to an owner. About $20M/yr in taxi spend was found in the first 2 of 47 Crown corporations, with one pilot signed.
- Capstone. Also: grant leads submitted to the Transit, Health and Uber for Business owners, outreach to candidate cities, and a seat in a Canada public-policy meeting. Presented to Uber Canada leadership, including the General Manager of Mobility.
- LLM research tool. Built solo in Python with AI coding tools: interviews, requirements, build, demos, feedback, handoff. Surfaces expiring contracts and dropped or failed RFPs before they reach a bid board. Ran unattended every Monday for the Transit, Health and Uber for Business sales teams in place of manual account research. Nobody asked for it. The runbook was handed to his mentor.
- Reserve Airport Pickup. Billy Bishop Toronto (YTZ), with Edmonton (YEG) in test. Enablement with Product Ops, first-in-first-out geofence setup in venue tooling, regulatory checks with legal and airport operations. Ran the test plan with test accounts through launch. Pulled Reserve data with Product to support new-city launches.
- Courier acquisition experiment. A $25K budget, two target segments, audience cohorts sized to the budget. Forecast redemption rates from past promo data. Set the A/B split and sample sizes. Wrote the message blocks, cleared legal and French-language approval, created and tested the promo codes, submitted the deployment brief. He left before results came in.
- Market-penetration model. Penetration by postal area (FSA) in SQL: riders and trips against population. Found commuter traffic inflating rider counts in the wrong areas and rebuilt it on signup geography. The model steered a seven-figure marketing budget. The corrected top-market list covered 5.3M people and fed national media outreach.
- Dashboards. Four dashboards automated with scheduled SQL: weekly product-level P&L, neighbourhood tracker, competitive position, and a pricing index with ETAs against competitors by city. Metrics handled: Normalized Pricing Index, ETAs, competitive score by city, EBITDA, market size.
- Rider ratings. Did every data pull (rider, driver and trip ratings). Built the internal dashboard and the presentation behind a national media story on best and worst cities, 2020 to 2025.
- Northern Ontario launch. Took an unowned query, research and mapping workstream: geofence IDs and operating boundaries, taxi-stand geofences, pickup-pin testing near rail lines, driver training course edits.
- Regulatory and competitive. Appendices and testing for a British Columbia regulatory report. A detailed secret-shop analysis report.
- Waymo x Uber expansion case, 1st place. Internal competition among interns at the Strategy and Operations Summit, 5 or 6 teams, his a team of about 4. Used pre-launch Austin as the proven analog, then cut candidate cities on regulatory and weather risk.
- Tools: production SQL (trip, rider, driver, ratings data), Python, LLM APIs, internal CRM and promo tooling, Google Sheets and Excel, Claude Code and Cursor.

**Resume bullets** (strongest first)

- Found that the national market-penetration model steering a seven-figure marketing budget was wrong (commuter traffic was inflating rider counts), rebuilt it in SQL on true signup geography, and reset where the spend should go.
- Sized a government mobility market of about $1.3B/yr for the first time from 15+ interviews across Transit, Health, and Uber for Business, and presented the recommendation to Uber Canada leadership.
- Built an LLM research tool solo in Python, from user interviews to production handoff, that replaced manual account research for three sales teams with an automated weekly run.
  - Shorter: Built an LLM tool solo in Python that automated weekly account research for three sales teams.
- Set up a Courier acquisition experiment on a $25K budget: forecast redemption rates from past promo data, sized the samples, set the A/B split, and cleared copy through legal and French-language review.
  - Shorter: Set up a $25K Courier acquisition experiment: forecast redemption from promo data and sized the A/B test.
- Automated four recurring dashboards with scheduled SQL, including a weekly product-level P&L and a competitor-normalized pricing index, covering ETAs, competitive score by city, EBITDA, and market size.
  - Shorter: Automated four dashboards with scheduled SQL, including a weekly product-level P&L and a pricing index.
- Launched Reserve Airport Pickup for riders at Billy Bishop Toronto with Product Ops: set up the first-in-first-out pickup geofence, ran the test plan with test accounts, and cleared regulatory checks with legal and airport operations.
  - Shorter: Launched Reserve Airport Pickup at Billy Bishop Toronto with Product Ops: set up the pickup geofence, ran the test plan, and cleared regulatory checks with legal and airport operations.
- Given an open mandate to find government funding Uber Canada was missing, found the real problem (accounts owned from the US with no Canada point person) and proposed a routing map, one shared tracker, and a quarterly leadership review.
  - Shorter: Given an open mandate to find government funding Uber Canada was missing, found the real problem (accounts owned from the US with no Canada point person) and proposed the fix to leadership.
- Results before the summer ended: an $825M/yr payer pool added to a sales team's book and about $20M/yr in taxi spend found in the first 2 of 47 Crown corporations, with one pilot signed.
- Took on an unowned mapping workstream for the Northern Ontario launch: operating boundaries and geofence IDs, taxi-stand geofences, pickup-pin testing near rail lines, and driver training course edits.
- Did every data pull for a rider-ratings analysis of best and worst cities from 2020 to 2025 and built the internal dashboard and presentation behind a national media story.
- Built appendices and ran testing for a British Columbia regulatory report and wrote a detailed secret-shop competitive analysis.
  - Shorter: Built appendices for a British Columbia regulatory report and wrote a secret-shop competitive analysis.

### Books Beyond: Finance & Operations Analyst

Kitchener, ON | May 2025 - Aug 2025

**Facts**

- May to Aug 2025, Kitchener. Reconciled and rebuilt three years of fragmented financial records and resolved every open break.
- Cleared $4,000 in compliance exposure through validated corporate tax corrections.
- Cut the month-end close and reporting cycle 60% (10 days to 4) by mapping the process end to end, digitizing reconciliations and standardizing workflows.
- Built the 12-month rolling cash-flow forecast and KPI dashboard leadership ran the business on (Excel Power Query, PivotTables, macros, INDEX-MATCH).
- First point of contact for reporting exceptions. Documented the reconciliation procedure so it re-runs hands-off. Tools were Excel and QuickBooks Online.

**Resume bullets** (strongest first)

- Reconciled and rebuilt three years of fragmented financial records, resolving every open break and clearing $4,000 in compliance exposure.
  - Shorter: Reconciled three years of fragmented financial records, clearing every open break and $4,000 in exposure.
- Cut the month-end reporting cycle 60% (10 days to 4) by mapping the process end to end and rebuilding the workflow in Excel (Power Query, PivotTables, macros).
  - Shorter: Cut the reporting cycle 60% (10 days to 4) by rebuilding the workflow in Excel (Power Query, PivotTables).
- Built the 12-month rolling cash-flow forecast and KPI dashboard leadership ran the business on.

### HotTakes: Business Development Intern

Remote | Sep 2024 - Dec 2024

**Facts**

- Sep to Dec 2024, remote. Early-stage consumer app for students. Title of record is Business Development Intern. Earlier resumes also used Product Operations and Strategy Intern. Use the one the founder would confirm.
- Turned user feedback and behavioural data into 15+ prioritized requirements, user stories and acceptance criteria that shaped the V2 roadmap.
- Mapped user journeys and analyzed drop-off to diagnose activation friction. Liaison between users and the engineering team.
- Market and competitive research. Designed and ran data-backed outreach campaigns for a student audience, testing acquisition-channel hypotheses.

**Resume bullets** (strongest first)

- Turned user feedback and behavioural data into 15+ prioritized requirements, user stories, and acceptance criteria that shaped the V2 roadmap of an early-stage consumer app.
  - Shorter: Turned user feedback into 15+ prioritized requirements and user stories that shaped the V2 roadmap.
- Ran data-backed outreach campaigns for a student audience, testing acquisition-channel hypotheses to drive user acquisition.
  - Shorter: Ran data-backed outreach campaigns for a student audience to test acquisition channels.
- Mapped user journeys and analyzed drop-off to diagnose activation friction and inform which features got built first.
  - Shorter: Mapped user journeys and analyzed drop-off to diagnose activation friction.

### ArenaX Labs (AI Arena): AI Operations & Automation Analyst

Remote | Dec 2022 - Sep 2023

**Facts**

- Dec 2022 to Sep 2023, remote, part-time. AI Arena is a live competitive crypto-gaming platform where players train AI agents through imitation learning.
- SQL exception monitoring over transaction and authentication data. Removed 2,300+ fraudulent accounts and safeguarded $100K+ in user assets.
- Replaced manual reporting with Python pipelines, cutting operational overhead 70% (12+ hours a week).

**Resume bullets** (strongest first)

- Ran SQL exception monitoring over transaction and authentication data on a live crypto-gaming platform, removing 2,300+ fraudulent accounts and safeguarding $100K+ in user assets.
  - Shorter: Ran SQL exception monitoring that removed 2,300+ fraudulent accounts and safeguarded $100K+ in user assets.
- Replaced manual reporting with Python pipelines, cutting operational overhead 70% (12+ hours a week).

## Leadership and investing

### Waterloo Blockchain and Dorm (backed by Collab+Currency): Director of Finance; Head of Investments, $130K AUM

Waterloo, ON | Jan 2026 - Present

**Facts**

- Waterloo Blockchain, Director of Finance, Jan 2026 to present. Treasury and financial operations across fiat and digital assets for one of Canada's largest student blockchain organizations.
- Dorm, Head of Investments, $130K AUM, Jan 2026 to present, part-time. Student fund backed by Collab+Currency, a venture firm with $550M+ under management.
- Sources deals, runs diligence, sizes positions, writes the investment memos and defends each to a committee. Pitched the fund's highest-gaining assets and most of its current holdings.

**Resume bullets** (strongest first)

- Allocate capital for a $130K student fund backed by a $550M+ venture firm: pitched its highest-gaining assets and most of its current holdings, write the investment memos, and lead treasury across fiat and digital assets.
- Turn developments in payments, stablecoins, and tokenization into briefings for one of Canada's largest student blockchain organizations.
  - Shorter: Turn developments in payments, stablecoins, and tokenization into briefings for members.

### Laurier Private Capital: Equity Research Analyst

Waterloo, ON | Aug 2024 - Feb 2025

**Facts**

- Aug 2024 to Feb 2025. Built DCF and comparable-company models with sensitivity analysis. Defended buy, hold and sell views to a 20+ member investment committee.

**Resume bullets** (strongest first)

- Built DCF and comparable-company models with sensitivity analysis and defended theses to a 20+ member committee.
  - Shorter: Built DCF and comparable-company models and defended theses to a 20+ member committee.

## Projects

Off resumes by default. Use only where he can explain them out loud.

- **LayerZero Sybil Detection** (Nov 2026 - Present). Building an onchain ontology in SQL to detect sybil accounts on LayerZero, scored against about 803K flagged addresses.
- **flightops** (2026). Built a delay-propagation app over 1.17M US flight records (FastAPI, DuckDB, Next.js, 154 tests) and published that 44% of large delays propagate nothing downstream.
- **triage** (2026). Built an LLM agent over 396,952 CFPB complaints that decides close or escalate, and published that a plain baseline beat it.
- **probe** (2026). Ran adversarial testing of his own LLM agents: injections arriving through data fell from 100% to 0% after hardening, while user-message injections stayed at 96%.
- **Service Network Optimization** (Feb 2026). Built a geospatial model of Tesla service coverage in Ontario and found a top-5 market 90+ km from service.

## Education

- Wilfrid Laurier University (Lazaridis School of Business and Economics), Waterloo, ON. Started Sep 2023.
- GPA: ${APPLICANT_GPA} / 12 cumulative. Leave it off resumes. Enter it only when a form requires it.
- Courses taken: Business Decision Models (Optimization), Managerial Statistics, Operations Management, Strategic Management, Applied Marketing, Financial Management I and II, Managerial Accounting, Financial Accounting, Business Law, Organizational Behaviour I and II, Human Resources Management, Microeconomics, Macroeconomics, Microeconomic Analysis, Calculus for Business.
- Do not list (not on the transcript): Data Structures, Business Analytics, Operations Research, Applied Statistics, Advanced Analytics.
- Awards: 1st Place, Waymo x Uber Market Expansion Case; Xlerate Case Competition Finalist; BU111 Live Case Finalist.
- Certifications: SQL (TestDome), Google Analytics, Blue Prism RPA Professional, TCPS 2 Research Ethics.

## Skills lines

- **Product**: PRDs, user stories, acceptance criteria, success metrics, roadmaps, prioritization, A/B testing
- **Strategy and Operations**: Market sizing, opportunity scoring, process mapping, launch operations, A/B testing
- **Data and Tools**: SQL (Databricks), Excel (Power Query, PivotTables), Python, Looker, Tableau, Datadog, Figma
- **AI**: Claude Code and Cursor daily for analysis and reporting; built an LLM research tool for Uber sales teams
- **Finance**: Financial modeling (DCF, comparable companies, sensitivity analysis), forecasting, P&L and KPI reporting
- **Risk**: Recovery and collections strategy, fraud exception monitoring, policy with Legal and Compliance
- **Go-to-Market**: Lead-generation tooling, pipeline scoring, launch coordination, campaign experiments, benchmarking
- **Markets**: Exchange product mechanics (rewards, ledgers, recovery), prediction markets, stablecoins, onchain data
- **Certifications**: SQL (TestDome), Google Analytics, Blue Prism RPA Professional
- **Interests**: Onchain markets and 24/7 equities, prediction markets, venture investing, long-distance running

## Kept for the record, not on resumes

- Digital Asset Investment Club, Wilfrid Laurier University, Founder and President, Sep 2023 to Sep 2025. Grew it from 0 to 50+ members with analyst tracks and a speaker series. Left off resumes.
- Personal portfolio since 2019. A 4.76x blended realized multiple appears on earlier resumes. Have the underlying numbers ready or leave it off.
- Other campus involvement: Laurier Consulting Club, Laurier Ambassador.
