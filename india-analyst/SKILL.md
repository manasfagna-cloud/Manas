---
name: india-analyst
description: >-
  Earnings Analyst for NSE companies. Reads the quarterly results a company
  filed with NSE (the XBRL in each results filing, consolidated by default)
  and sums up what changed. Covers revenue, EBITDA and margin, profit
  attributable to owners and diluted EPS, quarter by quarter, each against the
  same quarter a year earlier (Indian April-to-March fiscal year: Q3 FY26 is
  October to December 2025), with the last four quarters. Flags one-offs and
  gives the next results date from the board-meeting notice. Use when the user
  says "how were Reliance's results", "analyse TCS's quarter", "what changed
  this quarter", "is revenue growing", "compare margins", "when are INFY's
  results", or before trading a stock around its results.
argument-hint: "[symbols]"
---

# india-analyst

Results move Indian stocks more than anything else on the calendar, and the
press release puts the best number first. This skill reads the numbers the
company actually filed with the exchange, lines them up quarter by quarter, and
says plainly what changed. For a day trader it answers two questions: what did
the last results say, and do the next ones fall inside this trade?

```bash
python3 "${CLAUDE_SKILL_DIR}/facts.py" RELIANCE
python3 "${CLAUDE_SKILL_DIR}/facts.py" TCS INFY --quarters 8
python3 "${CLAUDE_SKILL_DIR}/facts.py" HDFCBANK --basis standalone
python3 "${CLAUDE_SKILL_DIR}/facts.py" RELIANCE TCS --metrics trader-india/metrics.json
```

## What it reads

1. **The results filings list.** Results for quarters from March 2025 on are
   NSE "Integrated Filing - Financials"; older ones are NSE's financial
   results. Each row says consolidated or standalone, audited or not, and
   links the XBRL.
2. **The XBRL of the newest filings.** Each filing has the quarter, the one
   before, and the same quarter a year earlier. Line items are matched by
   name, segment columns and year-to-date columns are ignored, and a period
   filed twice takes the newer filing.
3. **A fallback when the XBRL route fails:** NSE's results comparison (five
   quarters). It doesn't say standalone or consolidated, and the report says so.
4. **The next results date:** the board meeting "to consider financial results".

Money prints in rupees crore. EPS is in rupees and diluted where filed.

## The rules

- **Filed numbers first.** The table comes from what the company filed. Use
  the results PDF and the investor presentation for context, such as segment
  colour and management commentary, and say which numbers came from where.
- **Consolidated vs standalone.** For a group (Reliance, Tata Motors, Bajaj
  Finserv), consolidated is the business. Standalone can look very different.
  Always say which one is shown.
- **Compare like with like.** Growth is against the same quarter a year
  earlier. Quarter-on-quarter is shown too, but many Indian businesses are
  seasonal: festive quarters, monsoon, and year-end March.
- **Say what is derived.** EBITDA = profit before tax + finance costs − other
  income + depreciation. It is not a filed number.
- **Flag one-offs.** Flags cover exceptional items, other income at 25% or more
  of profit before tax, profit after tax above profit before tax, and losses.
- **Banks and NBFCs.** Revenue is interest earned, and EBITDA and margins stay
  blank. For a bank, read NII, NIM and asset quality (GNPA/NNPA) from the
  results PDF.
- **Earnings calls.** The tool doesn't fetch transcripts. If the user pastes
  one, or the company's investor page has it, read it and sum up what changed:
  guidance, margins, demand, and anything management declined to answer.

## Steps

1. Run it for the companies in question.
2. Open the latest results PDF (the link is printed) when the numbers need context.
3. Write the summary in four lines: the quarter (revenue, profit, EPS,
   growth), margins, anything unusual, and the links. Use plain words and real
   numbers, with no adjectives the numbers don't support.
4. If the next results date falls inside the planned trade, say so before
   `/india-exit` sets the stop. A stop does not protect against a gap.

NSE's website refuses scripts at times. If both routes fail, the tool says so.
Read the company's results on nseindia.in in a browser instead.

## Safety

This skill only reads filings, and it is not financial advice. It never says a
stock is cheap, expensive, a buy or a sell. Nothing in this pack places an
order: if the user trades, they do it themselves in their broker's app.
