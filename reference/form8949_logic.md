# Grouping, box assignment, and Schedule D crosswalk

This file covers Form 1099-B only. Every other form on the transcript is mapped
in `field_map.yaml` and rolled up by `income_rollup.yaml`; 1099-B is the one that
needs judgment, which is why it gets its own document.

## Why grouping is the whole job

A Wage & Income transcript prints every 1099-B transaction as its own form block,
with the payer name and TIN repeated each time. A taxpayer with four brokers and
300 sales gets 300 blocks. The transcript never subtotals. Everything below is the
subtotaling logic the workbook applies.

## Grouping key

`payer TIN | term | 8949 box`

Payer TIN, not payer name, because the same broker can print under variant name
strings across blocks. Name is carried for display only. When the TIN is absent
the name is used as the fallback key, and the record is flagged.

## Term (short-term vs long-term)

Resolved in this order, and the source is written to the Detail sheet so a
reviewer can see which rule fired:

1. `Type of Gain or Loss` on the transcript.
2. Derived from the 8949 box, if the box is stated. A–C are short-term, D–F long-term.
3. Derived from the 8949 checkbox prose.
4. Derived from holding period, when both dates are real dates. Long-term means held more than
   one year, counting from the day after purchase, so a sale on the one-year anniversary is
   short-term, also across a leap day (bought 02-01-2024: sold 02-01-2025 is short-term, sold
   02-02-2025 is long-term). Rule confirmed by a licensed reviewer, 12-24-2026.
5. `UNKNOWN`, flagged for manual assignment, shown on its own Income Summary line, and named in
   the warning on the first sheet.

Rule 4 rarely fires in practice. On a real transcript brokers routinely report
`Date acquired: 00-00-0000`, meaning not provided, so holding period cannot be computed at
all. Every such row is flagged. Term almost always comes from rule 1 or rule 3.

Rule 4 is the weakest. It ignores wash sale holding period tacking, inherited
property, gifted basis carryover, constructive sale rules, and section 1256
contracts. Treat any row sourced to rule 3 as unreviewed.

## Form 8949 box

A real TDS transcript does not print a letter in this field. It prints prose that wraps
across several lines, for example:

> Long term transaction for which the cost or other basis is being reported to the IRS

The parser reassembles the wrapped value and classifies it. Only a complete, known IRS
sentence (for Form 1099-B or 1099-DA) yields the box directly, and the Detail sheet
records the source as "8949 checkbox prose on transcript". Partial or unfamiliar wording
on the term, box, basis-reported, or noncovered lines (such as a cut-off sentence or
"Not long-term") never sets the box and is flagged for review. Partial text on the box line
that plainly names one term can still supply the term. Unclear text that mentions ordinary
income gives `UNKNOWN` and box `?` unless the box line settles the term.

An answer for one of these lines may print below its label, wrap, cross a page break, or repeat.
It is read all the same. When a line repeats with different answers, both are kept and the row
is flagged.
When a complete answer is followed by text that is not part of one, the answer is used and the
row is flagged, unless that text names another term or ordinary income.

Only when the field genuinely holds a bare letter does the parser read it as one ("N/A" is not
box A). When the
prose is absent or unreadable, the box is derived:

| Term | Basis reported to IRS | Box derived |
|---|---|---|
| Short | yes | A |
| Short | no, or noncovered | B |
| Long | yes | D |
| Long | no, or noncovered | E |

When the transcript shows a basis but does not say whether it was reported to the IRS, the box
assumes it was, the source reads "assumed, basis status not stated", and the row is flagged. A
zero basis, a noncovered security, or a digital asset is assumed not reported. Rule
confirmed by a licensed reviewer, 12-24-2026.

The tool does not choose when the transcript contradicts itself. A term that disagrees with the
box gives `UNKNOWN` and box `?`, with a flag. So does a sale marked ordinary, or with both terms at
once, when no box settles the term. A sale marked ordinary is always flagged.

Boxes C and F cover transactions not reported on any 1099-B. Those do not appear
on a transcript, so the tool never derives them. If the taxpayer has such sales,
they must be added outside this workbook.

## Schedule D crosswalk

| 8949 box | Schedule D line |
|---|---|
| A | Part I, line 1b |
| B | Part I, line 2 |
| C | Part I, line 3 |
| D | Part II, line 8b |
| E | Part II, line 9 |
| F | Part II, line 10 |

## Gain and loss columns, and what the workbook deliberately does not decide

- `Realized Gain/(Loss)` = proceeds less cost or other basis. Blank when either input is blank.
- `Adjusted Gain/(Loss)` = realized plus wash sale loss disallowed. Wash sale disallowed
  reduces a loss, so adding it is correct, and it carries 8949 column (f) code W.
- `Accrued Market Discount` is reported and totaled but **not** folded into either gain
  column. Accrued market discount is ordinary income under IRC 1276 and its 8949
  treatment (code D, with an offsetting adjustment) depends on facts the transcript
  does not carry. Deciding it silently would put a wrong number on a return.
- Section 1256 contracts (`Aggregate Profit or (Loss)`) go on Form 6781, not 8949.
  If the transcript carries those fields, they land in the Other Forms sheet, and
  the field map needs extending before they will total anywhere.

## Known limits of transcript data

- Transcripts post on the IRS payer schedule. A late or corrected 1099-B may not be present.
- Corrected returns appear as additional blocks with `Submission Type: Corrected`.
  A correction replaces its original only when there is exactly one of each with the same payer,
  account, security, dates, and quantity, and both the account number and a real sale date are
  printed. Otherwise both stay in the totals, with a warning. Check the
  Other Forms and Detail sheets for duplicate CUSIP and date pairs before filing.
- Aggregate-reported proceeds with no per-lot detail appear as a single block with
  blank basis. Those become Box B or E rows requiring taxpayer records. A group whose
  cost column reads zero is not a zero-basis group; check the Txns Missing Basis
  column on the Capital Gains sheet before drawing any conclusion from a total.
- Wash sale amounts on a transcript reflect what one broker computed. Cross-broker
  wash sales are not captured by any 1099-B.

## Digital assets, Form 1099-DA

Form 1099-DA is new for tax year 2025 and runs through the same logic as 1099-B, with one
difference: the 2025 Form 8949 gives digital assets their own boxes, and they must never go
in A through F.

| Term | Basis reported to IRS | Stock box | Digital asset box |
|---|---|---|---|
| Short | yes | A | G |
| Short | no | B | H |
| Short | not on a 1099 | C | I |
| Long | yes | D | J |
| Long | no | E | K |
| Long | not on a 1099 | F | L |

G, H, and I go to Schedule D Part I; J, K, and L to Part II. Most 2025 digital asset sales
will land in H or K, because broker basis reporting only starts with assets acquired in 2026.

The 1099-DA field map is a draft that reuses the 1099-B labels. Confirm it against the
Unmapped Fields sheet on the first real transcript that carries a 1099-DA.

## Form types the tool does not know

A form type with no entry in `field_map.yaml` is still read, but none of its amounts reach
any total. When that happens the Income Summary and Capital Gains sheets carry a red
"NOT IN ANY TOTAL" banner and the console prints a warning. Never deliver a workbook with
that banner without working the missing forms from the PDF.

## Transcript layouts

The IRS prints at least two layouts for the same Wage & Income data:

- **FIN layout**: "Payer's Federal Identification Number (FIN): 41-..." followed by the payer
  name on unlabeled lines.
- **Labeled-party layout**: each party block carries "Name:", "Name (cont.):", "Street
  Address:", "City, State and Zip Code:", and a TIN line, repeated identically for the payer
  and the recipient.

For the second layout the parser tracks which block it is in, using the "Payer:" and
"Recipient:" markers when present and print order when not, because the payer block always
comes first. Addresses are discarded. The recipient's name and TIN never reach any sheet.

If every record on a run is flagged "Payer TIN not captured", the transcript is in a layout
the parser does not yet recognise. Check the Unmapped Fields sheet first.

## How groups are joined

Each broker, term, and box group gets a plain number, shown as "Group #" on 8949 Detail and used
by every Capital Gains formula. An earlier version joined on the payer TIN text, but Excel treats
`~`, `*`, and `?` inside SUMIFS criteria as escape and wildcard characters, and masked TINs
(`XX-XXX1234`) and IRS-invalid TINs (`12-3456789*`) contain them. A masked TIN is also paired
with the payer name, so two brokers that share the same last four digits stay separate.

## K-1 headers and unfamiliar headers

K-1s print as "Schedule K-1 1065" (or 1120-S, 1041), sometimes preceded by a "Form 1065" or
"Form 1120-S" line. Either one opens a K-1 record; when both appear, they are treated as one
K-1. On a Wage & Income transcript any other unfamiliar "Form ..." header opens its own record
and raises the red banner, rather than letting its lines fall into the previous record.


## UltraTax import sheets

`scripts/ultratax_import.py` writes one sheet per broker for the UltraTax CS 8949 detail
statement import. Brokers group on the same party key as Capital Gains, so name variants of
one broker stay on one sheet. 1099-DA brokers get their own "UT-DA" sheets.

| Column | Source | Rule |
|---|---|---|
| 8949 Box | resolved box | A or D = 1, B or E = 2, C or F = 3. Blank for 1099-DA (2025 boxes G to L): set in UltraTax |
| Description | description | when the transcript has none: "CUSIP" plus the number, with a note |
| Date Acq'd | date acquired | VARIOUS stays VARIOUS; blank when not provided, and Force carries the term |
| Date Sold | date sold | blank with a note when missing |
| Sales Price | proceeds | |
| Cost/Basis | basis | blank with a note when not reported |
| Adj Code | wash sale | W when a wash sale amount exists |
| Adj to G/L | wash sale amount | as reported |
| Force | resolved term | 1 short-term, 2 long-term, blank with a note when undetermined |
| Fed W/H | federal withholding | |

Not carried: market discount (code D), loss not allowed (code L), and Section 1256
contracts. Each affected row says so in the review note column. Sheets are values only with
no totals; the Source Log ties the sum of every UT sheet's proceeds to 8949 Detail.
