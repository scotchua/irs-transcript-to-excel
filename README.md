# IRS Transcript to Excel

Turns an IRS Wage and Income transcript into an Excel workpaper.

> **I made this for fun and I'm sharing it in case it helps someone.** I have no affiliation with
> the IRS, Microsoft, or Thomson Reuters (UltraTax CS). None of them made, reviewed, or
> endorsed it. It is free, it comes with no warranty, and I can't promise support.

## What it does

- Reads the transcript PDF and puts every W-2, 1099 and other form on one summary.
- Totals stock and digital asset sales by broker, holding period and Form 8949 box.
- Compares the transcript with the tax return transcript, if you give it both.
- Flags dollar amounts it could not place, so you can work them by hand.
- Keeps your transcripts on your computer. It goes online only to set itself up the first time,
  and when you double-click "check for updates" or "report a problem".

## What it does not do

- **It does not replace your review.** The workbook is a draft. Check it against the transcript
  before you rely on it. It is not tax advice.
- **It does not know every line the IRS prints.** The IRS does not publish the list, and the
  wording changes. [Some forms](reference/coverage.md) have been checked against real
  transcripts. Others are my best reading of the IRS field names.
- **It can be wrong.** It is tested on made-up transcripts, and it is built to flag what it can't
  read, but I can't promise it catches everything.
- **It does not read scans.** The PDF needs real text in it, like the ones the IRS provides.
- **The tax return comparison is newer.** Its line names come from an older transcript format and
  have not been checked against a current one.
- **The UltraTax CS import sheets are untested in UltraTax CS.** They are off unless you turn them on.
- **It does not prepare or file anything.**

## Start

1. **[Download the newest version](https://github.com/scotchua/irs-transcript-to-excel/releases/latest)**.
   Pick the file that ends in `Windows.zip` or `Mac.zip`.
2. Unzip it and put the folder where you want to keep it. On Windows, right-click the zip and
   choose **Extract All** first. Do not run it from inside the zip.
3. Double-click **run_windows.bat** or **run_mac.command**.

The first run takes a minute or two to set up, asks where to keep exception reports, and adds a
shortcut to your desktop. After that, double-click the shortcut and pick a transcript. The
workbook appears next to it. No admin rights needed.

**If your computer warns you** (it does this for any small tool downloaded from the internet):

- **Windows:** choose **More info**, then **Run anyway**.
- **Mac:** open **System Settings**, then **Privacy & Security**, scroll down, and choose
  **Open Anyway**.

## Exception reports

When something on a transcript needs a look, it is listed on the workbook's Exceptions sheet, and
a small exception report is saved too. The report is built to leave out client details such as
names, ID numbers, and amounts, but no automatic check is perfect, so look it over before you
share it. It goes in the **Exceptions** folder inside the tool's folder, unless you
chose another place on the first run. To change it later, delete `reference/report-folder.txt` and
the tool asks again.

## Report a problem

Double-click **report_a_problem**. It opens your Exceptions folder and a short form. Drag in the
exception report and say what happened. You need a free GitHub account.

**The form is public.** Never post a transcript, a workbook, a screenshot, or anything about a
client.

## Update

Double-click **check_for_updates**. If there is a newer version, it asks first, keeps your
settings, and keeps the old version in a "Previous version" folder in case you want it back.

## More

- [The full guide](GUIDE.md) covers what the tool checks, comparing with the tax return,
  scanned transcripts, shared office copies, and overnight runs.
- Free to use, change and share under the [MIT License](LICENSE).
- IRS, Excel, and UltraTax CS are named only to say what the tool works with. The names belong
  to their owners.
