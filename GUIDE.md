# IRS Transcript to Excel: the full guide

Version: see the `VERSION` file. Every workbook also records the version on its Source Log.

> **Provided as-is, with no warranty of any kind.** Output is a draft workpaper for review by
> a qualified tax professional. It is not tax advice and not a filing-ready figure. Verify
> every total against the source documents before relying on it.

Turns an IRS transcript into a formatted Excel workpaper. Summarizes every information
return on the transcript and consolidates Form 1099-B capital gains, which the transcript
prints as one separate block per transaction.

## Nothing is uploaded

The transcript is read from your hard drive, processed in memory, and written back to your
hard drive as an .xlsx file. The code that reads it makes no network calls. You can confirm
that yourself: there is no `requests`, `urllib`, `socket`, or `subprocess` anywhere in
`scripts/`, and running the tool with your wifi off works identically.

The tool goes online in three cases, and a transcript is never part of any of them: the first
run on a new machine, when it downloads Python and three packages; when you double-click
`check_for_updates`; and when you double-click `report_a_problem`, which opens a web page. The
last two live in the `support/` folder, apart from the code that reads transcripts.
On a machine with no internet, have IT install
`pdfplumber openpyxl pyyaml` once, and reading transcripts never needs a connection.

## There is nothing to install

Double-click and go.

- **Windows**: `run_windows.bat`
- **Mac**: `run_mac.command`

The first run takes a minute or two. If the PC or Mac has no usable Python, the launcher
downloads a private copy into a hidden `.runtime` folder beside itself and installs the
three packages it needs. **No admin rights, no installer, no password, and nothing added to
your PATH or registry.** It cannot conflict with any other Python on the machine, and
deleting the `.runtime` folder undoes it completely.

Every run after the first starts immediately.

If a machine already has Python with the right packages, the launcher uses it and skips
setup entirely.

Disk space used by the private runtime, measured:

| Platform | Runtime | Plus packages |
|---|---|---|
| Windows x64 | 152 MB | about 195 MB total |
| macOS Apple Silicon | 68 MB | about 110 MB total |

### If macOS blocks the launcher

Open System Settings, then Privacy & Security, scroll down, and choose Open Anyway. On older
versions of macOS, right-click `run_mac.command` and choose Open instead.

### If a network firewall blocks the download

The runtime comes from GitHub. If that is blocked, IT stages the archive once:

1. Download the file named in the error message on any machine with access.
2. Create a folder called `runtime-cache` next to the launcher and put the archive in it.
3. Alternatively set `TRANSCRIPT_PY_ARCHIVE` to the archive's full path, which works from a
   network share and covers every machine at once.

The launcher checks both locations before it tries the internet. Packages come from
pypi.org; if that is blocked too, IT can supply a pip index URL or a local wheel folder.

## What the tool checks, and what it cannot

The IRS does not publish the label text it prints on a Wage & Income transcript, and it is
modernizing the transcript system, so new layouts and label wording will keep appearing. The
tool cannot know every label in advance, and it can be wrong. What it is built to do:

- **Unplaced amounts are flagged.** Any amount printed under a label the tool does not
  recognize is kept, listed on All Fields and Exceptions, totaled on the Income Summary under
  "Not in any total above", and announced in a red banner and in the run window.
- **Printed dollar amounts are counted.** After reading a transcript, the tool counts
  the nonzero dollar amounts on its pages and checks that each one landed in a box or was set
  aside and flagged. The Source Log shows the count. Anything missing is named in the banner.
- **A misread amount is never guessed at.** A figure like $33,07 or $5,232,51 is left out of the
  totals and flagged, so you can read it off the PDF.
- **Two amounts for one box are both shown.** The first is used. The second is set aside and
  flagged.
- **The same transcript is counted once.** If a file was saved twice or requested twice, the
  extra copy is left out and the workbook says so. If two files only partly overlap, both are
  counted and the workbook warns you.
- **Possible withholding under an unknown label is called out separately**, because missing
  withholding understates payments.
- **Close-but-not-exact labels are matched and disclosed.** Singular versus plural, a trailing
  "Code" or "Indicator", or a label cut short are matched when the answer is unambiguous, and
  each one is listed on the Source Log under "Labels matched approximately" for you to confirm.
- **Unknown form types are read, not skipped**, and trigger the same banner.

When the banner appears, work those items from the PDF. If it lists unknown labels, send the
exception report described below so the labels can be added.

## Exception reports

Whenever a workbook has something on its Exceptions sheet, the run also saves a small text file named
`exception-report-<date>-<time>` and a few random letters, and the run window says where. Send
that file with `report_a_problem` when the tool did not recognize something (the run window says
so). Do not send the workbook.

The report is built to leave out client data. It lists:

- The review notes from the Exceptions sheet, with "..." wherever a note quotes the transcript.
- Labels the tool did not recognize, how often each appeared, and what kind of value each held
  ("dollar amount", "date", "ID number"). A value is shown only when every word in it is ordinary
  form wording, such as "Box not checked". Words and numbers in a label that
  are not ordinary form wording are shown as "...". Labels in all capitals are left out, because
  they are often names or addresses.

Before saving, the tool also compares the report with what it read from the transcript and blanks
matches that are not ordinary form wording. No automatic check is perfect. A name made of ordinary
words, such as Grant or Bond, can get through, so look the report over before you share it. The
file name is generic, because transcript file names often contain the client's name.

The first time you double-click the tool, it asks where to keep these reports. The easy answer
is the Exceptions folder inside the tool's own folder. The answer is kept in
`reference/report-folder.txt`. Delete that file to be asked again. Updating the tool does not
erase it. If a report cannot be saved there, it goes next to the workbook and the run window
says so.

On a shared copy that staff cannot change, nobody is asked. Whoever maintains the tool copies
`reference/report-folder.txt.example` to `reference/report-folder.txt` and puts a shared
folder's path in it. Everyone who runs the tool needs permission to save in that folder.

To produce a report even when everything mapped, run with `--mapping-report`.

## Transcript size limits

- Transcripts from the IRS individual online account stop at roughly 85 income documents. Above
  that, the IRS will not produce one online.
- Through the practitioner Transcript Delivery System the cap is 999 documents per request, and
  postal delivery is limited to 15 double-sided pages.
- If you request forms one at a time instead of "All Forms", each file is a partial transcript.
  Put all of them in one folder and run the tool on the folder to get one combined workbook.

## Before replacing a copy other people use

Run the regression test from the tool folder:

```
python tests/run_tests.py          (Mac: python3 tests/run_tests.py)
```

It checks the reference maps for conflicts, runs every sample transcript in
`tests/fixtures`, and compares the results with the saved baseline. It then checks the
Return Match against a fabricated return transcript, the UltraTax sheets, and the batch run. "ALL PASSED" means the
update changed nothing on any known transcript. Any FAIL line names what moved. Do not
deploy until that difference is explained.

`reference/coverage.md` lists every form the tool recognizes and whether its labels have been
seen on a real transcript or are inferred from IRS field names.

## Desktop shortcut

The first time you double-click the launcher, it adds **IRS Transcript to Excel** to your
desktop with the app icon. Use that from then on.

- **Put the folder where it will live before the first run.** If you move the folder later,
  the next launch notices and fixes the shortcut, but a shortcut from Downloads that you
  then delete Downloads under will simply stop working.
- Deleted the shortcut on purpose? It stays deleted. To get it back, delete the hidden
  `.shortcut-path` file in the tool folder and launch once more.
- Don't want one at all? Put an empty file named `no-desktop-shortcut` in the tool folder.
- If the shortcut can't be created (some locked-down PCs block it), the launcher says so and
  the tool still works from its folder.

## Using it

Double-clicking opens a file picker. Choose the transcript PDF. The workbook lands next to
the transcript with the same name and an .xlsx extension.

To run the Return Match (below), pick the Wage and Income transcript and the Tax Return
Transcript for the same year together: hold Ctrl (Windows) or Cmd (Mac) while you click.

From a terminal or command prompt you get more control:

```
# Mac
python3 scripts/run_transcript.py ~/Downloads/wi-2024.pdf -o ~/Desktop/smith-2024.xlsx
python3 scripts/run_transcript.py ~/Downloads/transcripts/ -o ~/Desktop/combined.xlsx

# Windows
py scripts\run_transcript.py "C:\Users\you\Downloads\wi-2024.pdf" -o "C:\Users\you\Desktop\smith-2024.xlsx"
py scripts\run_transcript.py "C:\Users\you\Downloads\transcripts" -o "C:\Users\you\Desktop\combined.xlsx"
```

Point it at a folder and it merges every PDF and text file in that folder into one workbook.
Useful for multi-year requests.

Diagnostics, same on both platforms:

```
python3 scripts/run_transcript.py wi-2024.pdf --dump-labels
python3 scripts/run_transcript.py wi-2024.pdf --dump-text
```

## Return Match

Give the tool the client's Wage and Income transcript and the Tax Return Transcript for the
same year (select both in the file picker, or put both in one folder and run the folder).
The workbook gains two sheets:

- **Return Match**: one row per check, such as wages, interest, dividends, retirement
  distributions, 1099-NEC against Schedule C, and federal withholding. Each row shows what
  the IRS has, what the return reported, the difference, and a status. Red rows need a look.
  Yellow rows mean the return transcript has no line the tool recognizes for that item.
- **Return Transcript**: every dollar line read from the return transcript, with the key
  the Return Match used. Every Return Match figure is a formula over this sheet and All
  Fields, so you can trace or correct any of them.

| Status | Meaning |
|---|---|
| Match | Within the tolerance (default $10, set in `reference/settings.yaml`) |
| SHORT: IRS has more | The return reported less than the IRS has on file. This is what a CP2000 notice is built on |
| OVER: return claims more | The return claims more withholding or deduction than the IRS has a form for |
| MISSING: IRS shows sales, return shows none | 1099-B or 1099-DA sales, but no capital gain or loss on the return |
| MISSING: return shows only fund distributions | There are sales, but the gain on the return equals the 1099-DIV capital gain distributions alone |
| SHORT: forms share this line | Two or more kinds of form belong on one return line, and together they add up to more than the line shows |
| Shared line is short, see combined row | This form fits the line by itself, but not together with the others. Work it from the combined row |
| Covered by the rows above | The combined total is lower on the return, but the rows above already show the whole shortfall |
| Return higher, or Return lower (usually fine) | The difference runs in the safe direction, often income with no form behind it |
| Not found on return transcript | The IRS has an amount, but the tool found no matching line on the return transcript |

Know the limits:

- **A joint return needs both spouses' Wage and Income transcripts.** With only one, the
  IRS column is understated, and the sheet says so in red at the top.
- **The current year fills in over the summer.** The Taxpayer Advocate Service says Wage and
  Income transcripts may not be complete until July. Run the Return Match for the year just filed after that.
- **The $10 tolerance is a firm setting, not an IRS figure.** The IRS does not publish its
  matching thresholds.
- **A flag means look, not that the return is wrong.** Common innocent causes: income
  reported on a different line, a nominee or corrected form, or the spouse's form.

## Corrected forms, and more than one year

- **A corrected form replaces its original** only when there is one of each, from the same payer
  and account, and for sales the same security and dates. The original is left out of every total,
  listed on Exceptions, and named in a warning on the first sheet. Confirm it.
- **When it is not clear which form replaces which, both stay in the totals** and a warning says
  so. That includes any form with no account number, any sale with no actual sale date, and two
  corrections from one payer. A corrected W-2 is always left for you to decide, because it may
  show only what changed.
- **Transcripts for different years picked together** give one workbook for each year.

## UltraTax import sheets

For each broker with 1099-B or 1099-DA sales, the workbook adds a sheet such as
"UT 1 Broker name", laid out for the UltraTax CS Form 8949 detail statement. Row 1 holds the
headings and there are no totals, so an import cannot double count. The sheets are off by
default; set `ultratax_import_sheets: true` in `reference/settings.yaml` to turn them on.

To import (test on one client before relying on it):

1. Close the workbook in Excel.
2. In UltraTax CS, open the client's Income > B&D screen for that broker and open the
   "Schedule for detail" statement. Use the statement's spreadsheet import, pick the
   workbook, then the broker's UT sheet.
3. Map each column to the matching UltraTax field the first time, and save the mapping for
   reuse. Leave the three columns marked "(do not map)" unmapped. They are review notes.
4. Check the UltraTax totals against the Capital Gains sheet for that broker.

Codes on the sheet: 8949 Box 1 means box A or D (basis reported to the IRS), 2 means B or E,
3 means C or F. Force 1 is short-term, 2 is long-term. Adj Code W is a wash sale. Digital
asset (1099-DA) rows leave the box blank, because those use the newer boxes: set it in
UltraTax. Market discount, disallowed loss, and Section 1256 amounts are not carried onto
these sheets; the review note says when a row had one.

## Batch run: every client, overnight

The batch run processes a whole inbox of client folders while nobody is working and writes
a roll-up of what needs attention. Whoever maintains the tool sets it up once.

Set it up:

1. Create two folders on the server: an inbox staff can save to, and an outbox.
2. Copy `reference/batch.yaml.example` to `reference/batch.yaml` and enter both folders.
   Use network paths such as `\\server\share\Transcripts\Inbox`, not drive letters: the
   nightly task cannot see mapped drives.
3. Double-click `run_batch_windows.bat` (Mac: `run_batch_mac.command`) and check the outbox.
4. Run `install_nightly_task_windows.bat` once to process every night at 2:00 AM. It asks for
   the account's Windows password so the task can run while nobody is signed in.

Using it:

- Make one folder per client in the inbox, named the way you want it on the roll-up. Put in
  the Wage and Income transcript, the Tax Return Transcript for the same year if you have
  it, and the spouse's Wage and Income transcript for a joint return. Several tax years in
  one folder is fine; each year gets its own workbook.
- Files sitting loose in the inbox are skipped. Folders whose names start with `_` are
  ignored, so `_archive` is a safe place for finished clients.
- Each morning, open `Roll-up.xlsx` in the outbox: one row per client and year, errors
  first, then anything needing attention, then the clean ones. The last columns link to
  each client's workbook.

How it behaves:

- A client shows as OK only when nothing needs a look. Any warning about the transcripts, or a
  Return Match item that could not be compared, puts it under "Needs attention".
- A client is reprocessed only when a file in its folder changed, a file was added or
  removed, or the tool was updated. `--force` reprocesses everyone.
- Input files are never moved or changed.
- One unreadable file does not stop the run. It appears on the roll-up with the reason.
- Exception reports go to the chosen folder, or to the outbox's `_exception-reports` folder when
  none is set.
- `_batch-log.txt` in the outbox gets one line per run, so you can tell the nightly task is
  alive.
- If someone has `Roll-up.xlsx` open when the run finishes, the run saves a dated copy
  beside it instead.
- Two runs never overlap. The second one stops and says so.
- The outbox holds client tax information. Give it the same access as client files and
  no more.

## Open the result in Excel once

Excel computes the formula results. Until you open the file in Excel or LibreOffice, a
preview pane (Quick Look on a Mac, the Explorer preview on Windows) can show formula cells
as blank. Nothing is wrong with the file. Open it and everything fills in.

## Odd characters in the workbook

A black diamond with a question mark means the transcript contained a character the PDF
could not encode and the tool could not read. Real IRS transcripts do this: a NUL byte
appears where the fraction in "59 and a half" belongs on the 1099-R code T description. The
tool marks the spot rather than deleting the character, because silently dropping it would
turn "reached 59 and a half" into "reached 59" and change what the form says. Every instance
is flagged on the Exceptions sheet. Read the PDF for the exact wording.

## If the transcript is a scan

A transcript printed and rescanned has no text layer, and the tool will say so, page by
page. Fix it before rerunning:

- **Any machine with Adobe Acrobat**: Tools, Scan & OCR, Recognize Text, then save and
  rerun.
- Failing that, pull a fresh copy from e-Services rather than working from a scan. The
  original download has a proper text layer.

## What you get

| Sheet | Contents |
|---|---|
| Income Summary | Every income, withholding, and deduction item, each naming the form or schedule it feeds |
| Return Match | The return transcript compared with the IRS's records, when you include one |
| Capital Gains | 1099-B totals by broker, holding period, and Form 8949 box |
| 8949 Detail | Every 1099-B transaction, one row |
| UT sheets | One per broker, laid out for UltraTax CS import. Not yet tested in UltraTax CS |
| One per form | W-2, 1099-INT, 1099-DIV, 1099-R, 1098, 5498, and so on. Only forms present get a sheet |
| Exceptions | Everything needing resolution before the numbers move to a return |
| All Fields | Every extracted field, the table all totals point at |
| Return Transcript | Every dollar line read from the return transcript, when you include one |
| Unmapped Fields | Labels the tool read but does not yet map |
| Source Log | File, tax period, request date, counts, warnings, and a tie check on every total |

Every total is a live Excel formula. Correct a transaction on 8949 Detail and the summaries
follow.

## Ground rules

- Output is a draft workpaper for licensed review, never final authority.
- Transcript data is client return information under IRC 7216. Confirm consent before
  moving it across engagements or entities.
- Only the last four digits of the taxpayer identifier appear anywhere in the workbook.
- Every file in `tests/fixtures/` is fabricated. `real_layout_wi_transcript.txt` copies the
  label structure of a real Wage & Income transcript with every name, address, account
  number, CUSIP, EIN, and dollar figure replaced. Never replace any of them with a real
  transcript.
- Covering a taxpayer identifier with a black box does not redact a transcript. The name,
  address, and account numbers sit in the text layer untouched, and a partial identifier
  often survives beside the box. Use `--dump-text` and edit the text if you need to share
  a sample.

## Where each file came from

- `scripts/`: the tool itself. Pure Python, no network calls.
- `reference/`: the label map and income crosswalk. Edit these to extend the tool.
- `tests/fixtures/`: fabricated transcripts for the regression test. No real taxpayer data.
- `run_windows.bat`, `run_mac.command`: double-click launchers that set themselves up.
- `run_batch_windows.bat`, `run_batch_mac.command`, `install_nightly_task_windows.bat`: the
  batch run and its nightly schedule.
- `reference/settings.yaml`: tolerance, colors, the maintainer's name, UltraTax sheets on or off.
