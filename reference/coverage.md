# Form coverage

Every form header the tool recognizes, how its labels were sourced, and what it feeds.
**Verified** means the label text was seen on a real or public sample transcript.
**Inferred** means it comes from IRS field names or the form itself and has not yet been
seen on a transcript. An inferred label that prints differently is caught by the safety net
and shows up in the exception report.

| Form | Title | Labels | Label source |
|---|---|---|---|
| 1042-S | Foreign Person's U.S. Source Income | 8 | Inferred: IRM 3.24.8 element names and the form |
| 1097-BTC | Bond Tax Credit | 5 | Inferred: IRM 3.24.8 element names and the form |
| 1098 | Mortgage Interest | 23 | Verified: real 2025 transcript; public sample TY2011 |
| 1098-C | Contributions of Motor Vehicles, Boats, and Airplanes | 11 | Inferred: IRM 3.24.8 element names and the form |
| 1098-E | Student Loan Interest | 8 | Inferred: IRM 3.24.8 element names and the form |
| 1098-F | Fines, Penalties, and Other Amounts | 13 | Inferred: IRM 3.24.8 element names and the form |
| 1098-Q | Qualifying Longevity Annuity Contract | 14 | Inferred: IRM 3.24.8 element names and the form |
| 1098-T | Tuition Statement | 17 | Inferred: IRM 3.24.8 element names and the form |
| 1099-A | Acquisition or Abandonment of Property | 5 | Inferred: IRM 3.24.8 element names and the form |
| 1099-B | Broker and Barter Exchange Proceeds | 62 | Verified: real 2025 transcripts (both layouts); public samples TY2020-2023 |
| 1099-C | Cancellation of Debt | 9 | Inferred: IRM 3.24.8 element names and the form |
| 1099-CAP | Changes in Corporate Control and Capital Structure | 6 | Inferred: IRM 3.24.8 element names and the form |
| 1099-DA | Digital Asset Proceeds From Broker Transactions | 72 | Partly verified: label names from a real 2025 transcript; box amounts inferred from the form |
| 1099-DIV | Dividends and Distributions | 37 | Partly verified: four labels from real 2025 transcripts; rest from IRM 3.24.8 |
| 1099-G | Government Payments | 21 | Verified: public sample TY2011 (dummy data) |
| 1099-H | Health Coverage Tax Credit Advance Payments | 2 | Inferred: IRM 3.24.8 element names and the form |
| 1099-INT | Interest Income | 27 | Verified: real 2025 transcripts; public sample TY2024 |
| 1099-K | Payment Card and Third Party Network | 61 | Verified: public sample TY2024; monthly boxes inferred |
| 1099-LS | Reportable Life Insurance Sale | 3 | Inferred: IRM 3.24.8 element names and the form |
| 1099-LTC | Long-Term Care and Accelerated Death Benefits | 10 | Inferred: IRM 3.24.8 element names and the form |
| 1099-MISC | Miscellaneous Information | 23 | Inferred: IRM 3.24.8 element names |
| 1099-NEC | Nonemployee Compensation | 14 | Verified: real 2025 transcript; public sample TY2024 |
| 1099-OID | Original Issue Discount | 15 | Inferred: IRM 3.24.8 element names and the form |
| 1099-PATR | Patronage Dividends | 17 | Inferred: IRM 3.24.8 element names and the form |
| 1099-Q | Education Program Distributions | 7 | Inferred: IRM 3.24.8 element names and the form |
| 1099-QA | Distributions From ABLE Accounts | 5 | Inferred: IRM 3.24.8 element names and the form |
| 1099-R | Retirement Distributions | 38 | Partly verified: real 2025 transcripts; IRM 3.24.8 for the rest |
| 1099-S | Real Estate Transactions | 10 | Verified: real 2025 transcript; public sample TY2011 |
| 1099-SA | HSA and MSA Distributions | 8 | Inferred: IRM 3.24.8 element names and the form |
| 1099-SB | Seller's Investment in Life Insurance Contract | 2 | Inferred: IRM 3.24.8 element names and the form |
| 3921 | Exercise of an Incentive Stock Option | 6 | Inferred: IRM 3.24.8 element names and the form |
| 3922 | Transfer of Stock Acquired Through an ESPP | 8 | Inferred: IRM 3.24.8 element names and the form |
| 5498 | IRA Contribution Information | 26 | Verified: real 2025 transcripts; public sample TY2011 |
| 5498-ESA | Coverdell ESA Contribution Information | 2 | Inferred: IRM 3.24.8 element names and the form |
| 5498-QA | ABLE Account Contribution Information | 4 | Inferred: IRM 3.24.8 element names and the form |
| 5498-SA | HSA and MSA Contributions | 5 | Inferred: IRM 3.24.8 element names and the form |
| K-1 | Schedule K-1 Pass-Through | 54 | Partly verified: 1120-S public sample TY2011; 1065 labels from a real transcript; 1041 inferred |
| RRB-1099 | Railroad Retirement Social Security Equivalent Benefits | 5 | Inferred: IRM 3.24.8 element names and the form |
| RRB-1099-R | Railroad Retirement Annuities and Pensions | 5 | Inferred: IRM 3.24.8 element names and the form |
| SSA-1099 | Social Security Benefits | 10 | Inferred: IRM 3.24.8 element names and the form |
| W-2 | Wage and Tax Statement | 34 | Verified: real 2025 transcripts; public samples TY2006, TY2011, TY2020 |
| W-2G | Certain Gambling Winnings | 16 | Inferred: IRM 3.24.8 element names and the form |

Territorial W-2s (W-2GU, W-2AS, W-2VI, W-2CM) are read as W-2 and flagged.
Any other `Form ...` header on a Wage & Income transcript opens its own record and raises
the red banner instead of merging into the form above it.

## Things the IRS does that the tool now handles

- Labels padded with dot leaders (`Wages........$52,000.00`), with or without the colon.
- Labels wrapped onto two lines, including long W-2 box 12 code descriptions.
- Both legacy and newer wording for the same box, for example `Tax Withheld` and
  `Federal Income Tax Withheld`, `Non-Employee Compensation` and `Nonemployee`,
  `Outstanding Mortgage Principle` (sic), `Account Number (Optional)`.
- Party labels for every party type: payer, recipient, employer, employee, trustee,
  participant, filer, transferor, lender and borrower (including the 1098's reversed
  `Recipient/Lender` and `Payer/Borrower`), corporation, shareholder, partnership, partner,
  estate or trust, beneficiary, creditor, debtor, donee, donor, insured.
- Masked IDs (`XXXXX1234`, `XXX-XX-1234`) and invalid TINs with a trailing asterisk.
- Words printed under a dollar label (1099-B box 6 `Gross Proceeds: Net Proceeds`) are kept
  as an indicator instead of raising a parse error.
- IRS messages: `No record of return filed`, size-limit messages, and identity-theft holds
  are surfaced as warnings on the Source Log and in the run window.
- The 2020-2021 IRS display error that shows 0% stock ownership on 1120-S K-1s is flagged.
- W&I transcripts never show state or local withholding; the Income Summary says so.

## Sources

- IRM 3.24.8, Information Returns Processing (rev. Sept. 12, 2025, effective Jan. 1, 2026):
  the list of information returns the IRS captures and each box's data element name.
  https://www.irs.gov/irm/part3/irm_03-024-008
- IRM 21.2.3, Transcripts (transmittal Sept. 16, 2026): masking, limits (about 85 documents
  online, 999 through TDS), invalid-TIN asterisk, "No record of return filed", no state
  withholding on transcripts, the 2020-2021 zero stock percentage display error, and TDS
  modernization (mixed case). https://www.irs.gov/irm/part21/irm_21-002-003r
- Public sample W&I transcripts with dummy or redacted data: W-2 (TY2006), an e-Services
  training handout covering W-2, 1099-G, 1099-S, 1098, 5498, and an 1120-S K-1 (TY2011), and
  redacted 1099-B, 1099-INT, 1099-K, 1099-NEC, and W-2 excerpts (TY2020-TY2024).
- Real 2025 transcripts processed by this tool (two layouts), reduced to label names only.
- Publication 1220 and the 2025 and 2026 forms and instructions for inferred labels, including
  the 2026 W-2 codes TA, TP, TT and the 2026 1099-R boxes 7a-7d.

The IRS publishes no dictionary of the labels it prints on a Wage & Income transcript, so no
source can make this list complete. The unmapped-money safety net and the exception report exist
for that reason.


## Tax Return Transcript lines (Return Match)

The Return Match reads the Tax Return Transcript (and the return section of a Record of
Account) through `return_map.yaml`. Every label there comes from the legacy return
transcript format (capital letters, dot leaders, one "LABEL: $amount" per line). None has
yet been checked against a real return transcript from the current IRS system. A label that
prints differently does not break anything: the item shows "Not found on return transcript"
in yellow, and the exception report lists which check missed, with no client data.

| Section | Keys | Return Match keys |
|---|---|---|
| main | 30 | `wages`, `taxable_interest`, `tax_exempt_interest`, `ordinary_dividends`, `qualified_dividends`, `state_refunds`, `business_income`, `capital_gain`, `other_gains`, `ira_total`, `ira_taxable`, `pension_total`, `pension_taxable`, `ira_pension_combined`, `ira_pension_combined_taxable`, `schedule_e`, `farm_income`, `unemployment`, `social_security_total`, `social_security_taxable`, `other_income`, `total_income`, `agi`, `early_withdrawal_penalty`, `student_loan_interest`, `hsa_deduction`, `fed_withheld`, `estimated_payments`, `total_tax`, `amount_owed` |
| schedule_a | 5 | `mortgage_interest_financial`, `real_estate_taxes`, `deductible_points`, `mortgage_insurance_premiums`, `total_itemized` |
| schedule_c | 2 | `sch_c_gross_receipts`, `sch_c_other_income` |
| schedule_e | 2 | `sch_e_total_rents`, `sch_e_total_royalties` |
| schedule_f | 1 | `sch_f_gross_income` |

21 checks in `reconciliation.yaml` use these keys. "PER COMPUTER" and "VERIFIED" lines
are IRS recomputations and are never matched.
