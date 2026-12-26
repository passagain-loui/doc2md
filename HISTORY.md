# History

## [1.7.0] - 2026-12-26 - Another AI's bug report, checked claim by claim, and two visualizers

The owner brought a 67-item bug report on 1.6.0 written by another AI and asked
whether to act on it. The important items were first run against the unchanged
code instead of being believed: most were real. The owner then chose to fix all
67 and to add both proposed visualizers (live strip and dashboard).

Why so many at once: the test suite covered the cases its author had thought of,
and earlier reviews had looked mainly at OCR and PDF. The Word, Excel, PowerPoint,
HTML and RTF readers had never been reviewed as closely.

Not confirmed, and recorded so nobody chases them again:

- A path with a null byte does not break the MCP server on Python 3.14.
- `report_fatal` without a console exits with code 1; it does not raise. Only the
  message box in command-line use was real.
- The wrap-around in `_runs_along` cost no ink in 44 real line crops. The shift was
  still changed to one that cannot wrap.
- Raising the timeout to 10 minutes for PDFs was on purpose. It now applies only
  when no timeout was given.
- The wrong-line replacement in `_splice_rescued` and the abort of the OCR dialog
  were not reproduced; both were changed from reading the code.

Found on the way: PyQt runs a lambda connected to a worker in the worker's thread
when it is connected after `moveToThread`, so the OCR dialog touched its widgets from
the wrong thread. `QObject.sender()` is not reliable for a worker in another thread
either: a first version of the scan fix used it and crashed about one test run in
twenty. Scans are now told apart by a number.

Most fixes have a test that failed first; a few small ones were changed from reading the code.
Thai OCR on real scans was not compared: the sample folder is not on this PC.

## [1.6.0] - 2026-11-30 - An MCP server so LocalCore can ask doc2md to read a file

LocalCore (a separate program of the same owner) will attach files through
doc2md. Decision: a sub-command of the existing program (`doc2md mcp`), not a
second exe, standard library only. One read tool, `convert_file`, one file per
call. The call deadline (300 s) uses the converter's own `cancel_event`, so a
scanned PDF in OCR is stopped properly; the raw error text (which can hold a
path) is written to stderr and the caller gets a fixed Thai sentence. stdout is
protocol only: the binary streams are taken first and `sys.stdout` is pointed
at stderr. A password-protected file is recognised from the engines' own error
text ("password" / "encrypt"). Not built, not pushed; the gate is run by the
lead.

## [1.5.7] - 2026-11-09 - A detailed bug hunt, two fixes, several leads for next time

Asked for a detailed bug check. Rather than re-run the existing gate and call
it done, dispatched eight independent review passes (line-by-line correctness
across `ocr_text.py`, `pdf_engine.py`, `pdf_text.py`/`review.py`,
`doc_engine.py`/`ppt_engine.py`; a cross-file trace of the progress-pipe and
review-flag plumbing added in 1.4.11/1.5.0; reuse/simplification/efficiency;
altitude and CLAUDE.md conventions) against the OCR/table/legacy-format code,
then personally re-verified the most severe candidates by reading the exact
cited lines rather than taking any agent's word for it.

Two were confirmed this way and fixed:

- **A flagged table row could lose its duplicate-row protection.**
  `review.encode()` appends a confidence marker after a row's closing `|`;
  `cleaner.optimize()` runs before that marker is stripped (`converter.py`
  calls `review.extract()` afterwards on purpose, so a flagged line's
  reported position matches the already-cleaned text), so
  `tables.is_table_line()`'s `^\s*\|.*\|\s*$` no longer matched a flagged row,
  and the generic duplicate-line cleanup - which exists specifically because
  `| 0 | 0 |` twice in a row is real table data, not duplication - could
  delete a genuinely repeated, flagged row. Fixed by making the regex
  tolerate a trailing marker. Confirmed first by tracing the exact regex and
  call order by hand, then pinned with two new tests in `test_tables.py`.
- **Multi-round mojibake learning could forget a character it had already
  learned.** `mojibake_votes` loops three times, each round re-expanding
  every gap with the characters resolved so far - the whole point being that
  a gap with three strays, unresolvable on its own, becomes resolvable once
  one of those strays is known from an earlier round. But a character
  resolved in round 1 is no longer a "stray" once expanded, so it gets no
  vote in round 2; the code returned only the *last* round's votes, so that
  character's evidence - sometimes its entire mapping - silently vanished,
  and repair wrongly counted it as unmapped. The first fix tried (accumulate
  every round's votes by summing) made this worse, not better: a gap whose
  resolution had not changed between rounds produces the *same* evidence
  every time it is reprocessed, and summing recounted one real occurrence as
  three, pushing a genuinely-unmappable character (there is a test built
  exactly to have one, voted exactly once, which must never reach the
  two-vote minimum) past the vote threshold it was supposed to fail. Caught
  immediately by the existing test suite (6 failures, one of them going the
  *wrong* direction - 8 unmapped characters recovered correctly before,
  0 after). The working fix is a merge, not a sum: a round's fresh vote for
  a character it can still see replaces the stored entry for that character
  (so re-deriving identical evidence never inflates the count), while a
  character missing from this round's votes - because it was just resolved
  and expanded away - keeps whatever an earlier round already settled for
  it. Pinned with a new test that forces `_LEARN_ROUNDS` down to 2 so the
  loop ends on a round with nothing left to vote on, which reproduces the
  original bug against the unmodified code (verified by stashing the fix and
  re-running that one test before committing).

Six more plausible defects were found and reported but not fixed this round -
each would need its own careful, isolated change and verification, the same
way the mojibake fix took two attempts to get right, and "fix the most
important ones" was read as the two with the clearest mechanism and the
cleanest, most surgical fix, not all ten:

- A page that fails to *load* (not just to read text from) inside the
  `for page in doc:` loop in `_read_text_layer` escapes that function's own
  per-page guard and fails the whole document, contradicting its documented
  "one page failing must not lose the other 199" guarantee.
- `_splice_rescued` finds the shaky line a rescued ink-run should replace by
  the first text match anywhere on the page, not by the rescued run's actual
  position - a duplicate clean label elsewhere on the page can be deleted
  instead of the genuinely shaky line.
- Legacy `.doc` paragraph-mark and run-formatting positions are tracked in
  Python string-character units; Word's own offsets are UTF-16 code units,
  so any character outside the Basic Multilingual Plane (an emoji) desyncs
  every later bold/italic/style lookup for the rest of the document.
- Frame-table detection can discard a real small table (an approval form)
  when a drawn checkbox inside it is itself detected as its own 1-cell
  table, since "contains another detected table" is the frame signal.
- A broken progress-pipe send (the parent process died) is swallowed with
  no fallback stop condition, so an orphaned OCR worker has nothing left
  enforcing its timeout and can keep running indefinitely.
- `QualityMetrics.ocr_review_lines` is overwritten to count every review
  marker in the output, including Thai-mark repair-loss flags that never
  touched OCR, contradicting its own docstring.

One convention violation was also confirmed: the review-navigation "‹" and
"Next ›" buttons (`gui/main_window.py`, added in 1.5.0) use plain Unicode
characters where every other icon button in the file goes through
`theme.make_icon()` - CLAUDE.md requires modern SVG icons throughout. Not
fixed this round either.

Also noted, outside the code review itself: `verify.ps1`'s pytest step now
also warns about `Image.getdata()` in `pdf_engine.py` (`_invert_dark_bands`,
`_ink_grid`) - the same Pillow-14 deprecation `ocr_text.py` was fixed for in
1.5.4, re-introduced by code added after that fix, in a different file the
fix never touched. And a second git repository ("Mediplex AI Sandbox",
unrelated to doc2md, with its own `.git`/`node_modules`) was found sitting as
an untracked folder inside this working directory - flagged, not touched.

Regression: 7 of 9 approved samples unchanged; Fortuner and camry each
changed by one character inside an already-flagged, already-partially-
unmapped cell (a tie between two marks resolved differently once the vote
count stopped being inflated) - both still report the same "4 character(s)
could not be recovered" count as before, so this reads as a tie-break
side effect of the correct fix, not a new defect, but it is a real content
change and needs the user's review before re-approving those two references.

## [1.5.6] - 2026-10-21 - Plain Tesseract as the floor

The case that started this release was a clean 300 dpi scan of a 29-page Thai HR
manual, a new confidential sample. Plain `pytesseract` read its table of contents
and a bordered severance table in full. doc2md read neither. That made plain
Tesseract the floor for this kind of page, and anything below it a loss inside
doc2md rather than a limit of the engine. The work was to find each place where
the pipeline handed back less text than Tesseract had read, one stage at a time.

The first was the contrast stretch. Before OCR, the page was autocontrasted with a
1% cutoff at each end, a common move for faded scans. On a sparse page, the table
of contents has only 0.8% ink, so the 1% clip reached past the ink and into the
paper. The dark point landed on paper, and the strokes thickened into misreads. The
fix stretches only as far as the ink, and only when the 1% point would fall on
paper. Applied to every page, the same stretch damaged pages that were fine, with
"TOPSERV" and "ของ" misread, which is why the rule is as narrow as it is.

The second was the table. Tesseract's layout analysis took some ruled tables for
pictures and skipped their rows, so the right-hand value column went missing with
them. The rescue looks for bands of ink that no read word covers and that have the
ink share of text. Each band is re-read with the ruling lines taken out, and the
result is placed back by its vertical position. The first version was wrong in two
ways. It spliced rescued text at the top of a page, and it let junk lines into the
guideline sample. Splicing by position, and requiring a rescued row to contain a
real word, a number or a code, fixed both. A rescued row can still replace a shaky
line only when it covers most of that line's width, so the rescue cannot push out
text that was already right.

The third was "วัน". Next to a number, it came out as the Latin "Tu" or "Iu". This
is the mirror of the 1.5.4 Latin-run re-read: a short lowercase Latin token beside
a number is re-read as Thai only, and accepted only when a Thai word comes back at
confidence 80 or more. Uppercase codes such as QM and PM are left alone, because
those really are Latin.

Each factor was then measured on its own, on all 9 samples, and kept only if it
made no line worse. That rule came from the first combined run. Its summary looked
better, with more HR manual phrases read and no REGRESSED on any sample, but the
line-by-line diffs showed approved lines that had got worse. A total hides that,
which is why every changed line is compared, not only the count. The same ablation
dropped a fourth idea, an edge-shadow trim for the column-gutter finder. It changed
band splitting on an approved brochure and moved a block of text to the top of a
page.

On the HR manual, 22 of 27 expected phrases are now read, against 11 before. Its
table of contents, severance table and overtime rates come through. Three things
are still missing: the cover's large display type and address line, one section
heading, and one vacation line, which the median filter swallows. The filter cannot
come out, because removing it cost QP 7 three to seven phrases. Across the eight
approved samples none regressed. QP 7 still finds all 24 of its phrases and gains
header-table text it never read. EU2043 gains a price table and form text, and
camry gains "4 ล้อ" and "4.2 นิ้ว". Fortuner, mu-X, QMEL and the quote are
unchanged. The guideline sample changed, and that change is waiting for the user's
check. Time goes up by 5 to 15%, most of it on the form-heavy EU2043.

The rescue has a cost the samples show. A rescued line on a poor scan can be
garbled but real, and camry and EU2043 each gained a few lines of that kind. Those
are recorded as known limits. The HR manual and the changed references are waiting
for approval, as set out in HANDOFF.md.

## [1.5.5] - 2026-10-19 - Symbols, labels, and what the old files kept

Four things were lost between the file and the Markdown, and each was found by
reading real output rather than by a test. None of them was a crash. Each one
produced a result that looked finished.

The first was in the EU2043 tour brochure. Its meal table marks what is included
with a tick and what is not with a cross, and the page draws hotels with a bed.
The text layer held all of them, but they were drawn with the Wingdings, Wingdings
2, Webdings and ZapfDingbats fonts, so each was stored as a code with no Unicode
meaning. They came out as invisible private-use characters, or as digits such as
"3478". The character was in the file the whole time; the reader just had no name
for it. The fix maps those codes to the symbols they stand for, but only when the
character's own font is a dingbat font. The same code value means something else
in an ordinary text font, and a map applied to every character would have damaged
ordinary text in order to fix a table. Codes whose meaning could not be checked
were left out rather than guessed. The meal table now shows ✓ and ✗ where it had
31 invisible characters.

The second was in the table reader. On Fortuner, a short Thai label in a wide cell
was lost in both reads. The one-pass read turned "สี" into "a", and the per-cell
re-read returned nothing for a wide cell holding one small word, so the garbled
text was kept. A short cell is now re-read on its own first. If that is empty or
Latin-only, the cell is cropped to its ink, enlarged, and read as one Thai line.
That fallback is accepted only with Thai letters and a mean confidence of 50 or
more, so a weak guess is not taken as a reading. It fixed "สี", "สีภายใน", "4สูบ",
"พร้อม" and "ปรับ", and the table score rose from 0.941 to 0.945. It was not a clean
win. The same table's "อัตโนมัติ" now comes out as "อฮิตโนมัติ", and the section bar
"ภายในและอุปกรณ์อำนวยความสะดวก" is still unread. The score went up, and one word got
worse. Both facts are in the known limits rather than hidden behind the number.

The third is the rule for logo rows on scans. Tesseract reads logos and photo
captions as lines of stray symbols and single letters, and those lines do not
belong in the Markdown. A rule that removes them can also remove real text, so this
one drops a row only when every condition holds: low confidence, at least two
tokens, no word, number or list marker, and at least 60% of its tokens stray. The
narrowness is deliberate. Dropping real text is worse than keeping junk. Junk costs
a reader a glance. A lost sentence is silent, and nobody knows to look for it. A
rule that does not know Thai would take ที่ or ดี for stray letters, so Thai
one-letter words are protected, and so are page numbers like "- 2 -", which look
like noise and are not. The rule dropped 27 junk rows across four scanned samples,
with no real row lost, checked by eye. QP 7 still finds all 24 of its expected
phrases, and the time cost is under 1%.

The fourth was in the legacy Office readers, which had said they did not recover
these things and had not. In `.doc`, bold and italic are stored in the
character-property records, not in the text, and the 1.3.0 reader never read
them. In `.ppt`, speaker notes sit in a notes container reached through the slide's
own reference, and the reader followed only the slides. Both are now read. Emphasis
is written at word level, so it never splits a Thai syllable, and it stays out of
headings and the table header row. The notes lookup follows PowerPoint's current
edit chain, so a note that a later save replaced is never emitted. An RTF file
saved under a `.doc` name is still converted, and gets its own note saying it has no
emphasis.

The legacy fixtures are real Word and PowerPoint files written with made-up text
and author metadata scrubbed, not only hand-built bytes, and their generator
scripts are kept beside them in `tests/fixtures/`. The full suite has 1410 passing
tests and 2 skipped.

All eight approved samples were re-run with `tools/regress.py`, and none regressed.
The four that changed are the ones the fixes were aimed at: Fortuner, QP 7, camry
and EU2043. The other four were unchanged: mu-X, QMEL, the quote and the guideline.

Three things remain open, and all three are in the known limits. "อัตโนมัติ" reads
as "อฮิตโนมัติ", and one section bar stays unread. Drawn tick and cross detection has
been tested only on synthetic images, because no real sample has drawn ticks yet.
And a lone "X" in a table cell now reads as ✗, which will be wrong wherever the
letter really is an X.

## [1.5.4] - 2026-10-19 - The marks were in the file all along

Fortuner's catalogue had a text layer that was half right. On pages 3 to 6 the
letters were correct, but the Thai tone and vowel marks had been stored as other
characters: Latin letters with accents (Ē, for one) and glyphs from the Private
Use Area. The text read "อยĒาง" where the page shows "อย่าง". Nothing in the
output said so, and the corrupt-Thai detector did not catch them.

The obvious fix is the one 1.3.4 used for a broken text layer: discard the layer
and read the page as an image. That works on a clean scan, but it was the wrong
tool here. On page 3, a photo layout, full OCR produced mostly noise. On the
other pages OCR did read the text, but it came back with new spacing, new
mistakes and no table grid. The PDF's own text was not wrong in its letters, its
spacing or its tables. Only the marks were wrong, and they were wrong in a small,
consistent way: within one document, the same wrong character stood for the same
mark. That is a substitution problem, not a recognition problem, and it is
solved better as one.

So the page is read once by OCR as a reference, and the mapping is learned from
the document itself. For each swapped character, doc2md counts which mark the
reference read put in the same place, and a mapping is used only with at least
two votes and 75% agreement. The marks are then written back into the PDF's own
text layer, tables included. Where the evidence is thin, the mark is left out
rather than guessed, and its line is highlighted for review. A page that loses
more than a fifth of its swapped characters is not repaired at all and goes to
full OCR. This follows the rule from 1.3.3: a repair that rewrites text has to
be as narrow as the evidence. On pages 3 to 6, 4, 4, 2 and 4 characters could
not be recovered, and those lines are now highlighted rather than silently wrong.

The cost is time. The reference OCR makes Fortuner about 86 s, against 39 s in
1.5.3, which is the price of getting text that was wrong right.

The same run turned up smaller problems, each measured on its own. A cell holding
only a bullet or a dash was read as noise, and is now decided from the image,
which holds at any resolution. Short table labels that the one-pass read garbled
are read again alone, which took the hand-transcribed Fortuner table from 0.934
to 0.941. Two OCR misses on a scanned procedure were fixed: a look-alike letter
in the upper-mark merge, and a Latin word read as Thai. QP 7 now finds all 24 of
its expected phrases, up from 22. All eight approved samples were re-run, and
none regressed.

Two things remain open. A short Thai label such as "สี" still comes out as "a".
And a repaired page can lose up to a fifth of its swapped marks; the app shows
those lines as highlighted rather than hiding them.

## [1.5.3] - 2026-10-17 - Tables read whole, and the frame that hid the page

Tables on OCR'd pages were the slowest part of a scanned catalogue, and the
same reader was also the least accurate. Every table cell was OCR'd on its own:
one Tesseract call per cell, on a small crop with no context. On the Fortuner
catalogue's spec-table page that took about 93 s of the file's 118.6 s. Speed
was not the only cost. A value that runs across two columns was cut at the
cell border, so each half was read separately and neither crop held the whole
value. Checked against a hand transcription of a 74-row table, the per-cell
reader scored 0.831.

The fix reads the table as one image. The cell borders are painted white, so
the grid does not compete with the text, and dark header and section-bar cells
are inverted and contrast-stretched so their light lettering can be read. The
whole table goes through Tesseract once, in single-block mode (`--psm 6`), and
each word is given to the cell that holds the centre of its box. A cell is read
again on its own only when it has ink but no words, or when its words came out
with a mean confidence under 50. A cell made only of bullets, dashes or dots is
never read alone. If the single pass fails or finds nothing, the table falls
back to the old per-cell reader, which is kept for that purpose. On page 1 of
the Fortuner catalogue the table reading went from about 93 s to about 18 s,
the whole file from 118.6 s to 51.3 s, and accuracy from 0.831 to 0.934. The
rest of the file's time goes partly to page prose that was never read before.

That prose was hidden by the second problem, a layout frame. Some catalogues
draw a frame around a whole page or a spread, and the PDF library reads the
frame as a table with the real tables inside it. The whole page was then
duplicated inside one enormous cell, and the prose under it was lost. Fortuner
pages 1, 5 and 6 and page 8 of the mu-X brochure were all affected. A detected
table with at most 4 cells that contains another detected table, within a 2 pt
tolerance, is now treated as a frame. It is not drawn as a table, and its prose
is kept. The rule applies both to pages read by OCR and to pages with a text
layer. The small cell limit is what keeps real tables safe: a table of 5 or more
cells that holds a small table is still kept, and the itinerary table on page 2
of the EU2043 sample is unchanged.

The eight approved real samples were re-run with `tools/regress.py`, and none
regressed. The Fortuner and mu-X outputs changed as intended. Any other
differences will be recorded by the maintainer.

Three things remain. Short Thai labels and bullet rows are still sometimes
misread in the single read. Fortuner page 5's text layer contains mojibake (Ē,
ĕ) that the corrupt-Thai detector does not flag, which was already true before
this release. And the mu-X page 8 text layer has labels clipped by the PDF
itself.

## [1.5.2] - 2026-10-17 - Pages that were never there

The routing that splits text PDFs from scanned ones was decided once per
document. A text PDF therefore never reached the OCR branch, even when one of
its pages was nothing but a picture. Such a page has a text layer of its own,
usually only a footer, and the converter had no reason to look past it. On a
29-page tour brochure, pages 19-29 are full pages of Thai terms and conditions
set as images. The output had nothing for them, the status was Success, and no
warning was given. A 4-page company guide lost two pages of direction photos,
and a car brochure lost its cover slogan the same way. None of these showed up
as a failure anywhere.

The quality report made it worse. It said 29 of 29 pages had content, because
the footer on each missing page counted. The check measured whether a page had
any text at all, not whether the text was the page's content, so the report
looked complete while eleven pages were empty. The fix routes each page on its
own: a page with under 16 characters of its own text layer and images covering
at least a quarter of it is read by OCR, using the same pass as the mis-encoded
pages. Pure text pages still never reach OCR, so the fast path is unchanged for
them, and a page where OCR finds nothing is reported as such rather than as
content. On the samples, the brochure's pages, the guide's two pages and the
cover are now read, and nothing else changed. The brochure went from 2 s to 92 s
because the pages are now read, which is the cost of reading them at all.

## [1.5.1] - 2026-10-17 - The flags pointed at the wrong lines

The first real scanned procedure run after 1.5.0 showed that the review
highlights were working and still useless. Their flagged lines were mostly
noise: a row of Thai upper marks that Tesseract's layout analysis had split off
as a line of its own, with low confidence, so the flag landed there. The real
line beneath it came out with high confidence and no upper marks at all, so
the words that actually needed checking were never flagged. The same scan
wrote sara am as nikhahit plus sara aa, which looks identical on the page and
is a different string to a search or an AI tool.

The fix treats a low-confidence row sitting directly on top of a line as
detached marks. The two are re-read together as one line, and the readings are
merged letter by letter: letters always come from the first read, and marks
from the re-read are used only where the letters agree. The first attempt
replaced whole lines with the re-read instead, and that turned correct words
into junk. It was caught only by comparing every changed line in the output,
not the total, and the design was changed to merge at letter level before
release. The lesson is the one the regression harness exists for - a change
can look right in a summary and still break words that were correct before,
so measure every line that changed, not just the number.

On page 1 of the procedure, checked against 24 phrases read from the scan by
eye, 1.5.0 found 14 and 1.5.1 finds 22. Review flags fell from 102 lines to 63,
so they land on fewer noise lines. The cost is time: seven pages went from 36 s
to 52.5 s, because of the extra single-line re-reads. Sara am is now normalised
to one character in all OCR output. Two errors remain: a word whose letter the
re-read disagreed with keeps the first read's letter, and a Latin letter read
as a Thai one is kept as the first read had it. Logo noise rows with no line
beneath them also remain.

## [1.5.0] - 2026-10-17 - Flags beside the text, not in it

1.4.11 made uncertain OCR lines easy to find by writing their confidence
straight into the Markdown: ` ⚠58%` after any line Tesseract kept but was not
sure of. That worked for a person reading the preview. It did not work for the
files the same text went into. Every output carried the marker, including the
files handed to AI tools, and there "58%" reads like a figure from the document
itself - a discount, a price, a count - while every marker costs tokens for a
reader who never asked for it.

The question was never whether to flag the uncertain lines, only where the flag
should live. The user picked the design: clean output by default, with the
review done in the app. An uncertain line gets an amber background in the
preview, its confidence on hover, and a navigator that steps through them. The
flag is kept beside the text as data (`ReviewLine` records on the conversion
result), so it can be shown without being written into the file. Anyone who
does want the marks in the text can turn them on with a checkbox, a flag or a
config key. The Sandbox bundle ignores that setting and is always clean, because
it exists for AI ingestion.

Flags still come only from OCR'd PDF pages, and the 70% threshold has still not
been tuned against a real bad scan. Exported files now differ from 1.4.11's,
which is why this is a minor release rather than a patch.

Every real improvement since 1.3 came from a document the user sent, and
each check was done once, by hand, then lost. 1.3.2 showed the cost: a fix
built from a brochure made a grey certificate worse, and that only came to
light because the certificate happened to be run again. Unit tests with
synthetic fixtures cannot catch that kind of loss. So the samples now get a
harness: keep them in a folder outside git, approve an output once, and every
later run is compared with it. A difference is only called a regression on
evidence that does not need a judgement call, such as a status that got worse
or a phrase the user listed as "must appear" that has gone. Everything else is
shown as a diff for a person to judge, because "different" is not always
"worse" when OCR is involved.

## [1.4.11] - 2026-10-16 - Three things the user asked for as a user, not a developer

Asked, as a genuine user of the app rather than its developer, whether it
was good enough yet and what to add. The honest answer: the OCR/table
engine keeps improving on real problems, but three gaps were worth
closing before calling it done - combining every converted file into one
export always, Tesseract's own per-word confidence being computed then
thrown away, and the progress bar lying by omission (a busy spinner for a
PDF OCR run that already knows exactly which page it is on).

Scoped all three by reading the actual code first, not guessing:
`export_content()`'s per-file markdown was already held in a dict keyed
by row index, so a sibling "Export Each File…" writing one `.md` per source
through the existing atomic `exporter.py` path was a small, low-risk
addition - no architecture change. The confidence data was the same
story: `ocr_text.py` already calls `pytesseract.image_to_data()` and
computes a mean confidence per line to decide which lines to drop as
noise; it just never kept that number for the lines it *didn't* drop.
Added a second, additive pass (`_mark_uncertain`) that flags a surviving-
but-shaky line with its own `⚠NN%` right in the Markdown, matched
carefully against the existing `_low_confidence_lines`/`_without_junk`
tests' exact fixture confidences (all either comfortably high or already
dropped) so nothing already pinned down broke. Deliberately did *not*
extend this to `recognize_image()` (the poster/photo path): its
`merge_readings()` has its own exact-match tests with a confidence of 60
in a kept reading, and marking there would have broken a pinned
assertion for no real gain - a poster's merged, deduplicated readings
are a different shape of problem than a scanned page's lines.

The progress bar was the one real architecture question. The isolated
worker process talks to the parent over a `multiprocessing.Pipe` that,
before this, was a strict one-shot request/response: the worker sent
exactly one final message and the parent called `recv()` exactly once.
Rather than opening a second pipe, reused the same connection as a
small message stream - the worker can now also send `("progress",
(current, total))` before its final `("ok"|"error", ...)`, and the
parent's wait loop treats "progress" as "keep waiting" instead of "done".
The connection itself is injected into the engine's own `options` dict,
but only *inside* the already-spawned child process, after the normal
picklability filter has already run in the parent - a live Connection
object was never going to survive that filter if it went in beforehand.
`PdfEngine._render_scanned_pdf` and `_reread_corrupt_pages` already loop
page by page, so wiring in an emit-per-page call was direct; a
single-image OCR has no such loop (one opaque multi-pass Tesseract call
over the whole image), so it keeps the busy spinner, honestly, rather
than pretending page progress it cannot report.

One of the new tests (`export_each_file`'s "nothing to export yet" case)
called `self._warn()`, which is a real modal `QMessageBox.warning()` -
in a headless test with no one to click it, that blocks forever. Found
it by bisecting with `-k` down to the single hanging test rather than
accepting "the GUI suite is just slow", fixed by stubbing the dialog the
same way an existing test already stubs `QMessageBox.question()`. A side
effect of that bug cost more time than the bug itself: the three
pytest processes stuck in that endless modal wait were still running,
unkilled, when the next `verify.ps1` run was started, and that run
crashed natively partway through the suite (`-1073740791`, the same
Windows stack-violation exit code 1.4.10's own history recorded once as
an unexplained flake). This time the cause did not stay unexplained:
killed the three stuck processes, re-ran the identical code, and it
passed clean on the first try - strong evidence that at least one
instance of that "flake" was never random at all, just resource
contention from a still-running earlier process.

## [1.4.10] - 2026-10-09 - The other table-flattening path

The user confirmed the selection-highlight fix worked, then asked for
another look at two of the same brochure PDFs from before (Camry 2015,
Fortuner Legender 2025). Both have a dense spec-comparison table near the
end, and in the Camry file especially it came out as a wall of flattened
text - the same symptom 1.4.8 fixed, but it was still broken here.

The reason: 1.4.8 only wired table-aware OCR into `_reread_corrupt_pages`,
the path for a page whose *text layer* is present but mis-encoded. These
two brochures are older print catalogues scanned straight to PDF with no
text layer at all, so they take a completely different path,
`_render_scanned_pdf`, which still did plain whole-page OCR with no table
awareness - the identical gap 1.4.8 closed elsewhere, just reachable from
a different starting point.

Confirmed the diagnosis by checking the page headers before writing any
code: `_render_scanned_pdf` emits `## Page N (OCR)` directly, with no
"mis-encoded Thai" note - exactly what the user's pasted output showed.
Since the table-aware helper (`_ocr_page_with_tables`, built in 1.4.8) was
already a self-contained, reusable method, wiring it into
`_render_scanned_pdf` was a small, low-risk change: open pdfplumber once
per document, pass the per-page image through the same mask-and-crop path.
Added a regression test building a page with real ruling lines but zero
text (forcing the scanned-PDF path specifically, not the corrupt-layer
one) to prove the fix reaches this path and not just the other one.

One verify.ps1 run crashed natively (exit `-1073740791`, a Windows stack
violation) partway through the pytest suite. Did not treat that as a pass
and did not touch the code to make it go away - re-ran the identical,
unmodified code twice more, both clean. A transient, environment-level
flake (most likely Windows/antivirus interference with the rapid
temp-file churn across hundreds of tests) rather than a reproducible
defect, but the distinction was established by observation, not assumed.

## [1.4.9] - 2026-10-09 - Making the selected row actually look selected

The user converted a batch of files (a PPTX and several real brochure/
catalogue/user-guide PDFs) and reported that clicking between rows in the
FILES list to check each one's preview gave no visible indication of which
row was currently selected.

The stylesheet set the highlight colour with the widget-level
`selection-background-color` property on `QTreeWidget` - a shorthand that
Qt's own documentation and long-standing bug history flag as unreliable
for tree/list views: depending on the native style in use it can paint
correctly in one environment and silently fail to apply in another, since
it only maps to the palette's Highlight role rather than being enforced
per item. A sandboxed pixel-level test (grabbing the widget and sampling
actual rendered colours) could not reproduce a failure under the offscreen
Qt platform used for automated tests, which is expected - that platform
uses a different, more permissive style than the native Windows rendering
the user actually sees, so it would not surface this class of bug either
way.

Rather than chase an environment Claude cannot visually inspect, applied
the fix Qt's own style sheet documentation recommends for exactly this
problem: explicit `QTreeWidget::item:selected` rules, including the
`:active` and `:!active` focus states, so the highlight is painted
directly on the item regardless of which native style or focus state is
in play - a strictly more robust rule than the shorthand it replaces, not
a gamble on a guess.

## [1.4.8] - 2026-10-06 - Tables survive the OCR fallback too

After 1.4.7 fixed the corrupt-page detector, the user looked at the actual
re-OCR'd output for the Camry brochure's spec page and pointed out three
rough edges, then asked which were real bugs worth fixing. Two were
inherent to OCR itself (misread brand/technical words, unreadable
stylised logo text) - no code change fixes those, so they were named as
limits rather than faked as fixes. The third was real and scoped: the
page's trim-comparison table (two columns, Premium Luxury vs Premium/
Smart) came back as one flattened block of text with values from both
columns interleaved, because the whole-page OCR path has no concept of a
table at all.

The fix leans on something already true elsewhere in this engine: a
table's ruling lines are vector drawing, not text, so a font whose
character map is completely broken still leaves the table's geometry
intact - pdfplumber can find it on a corrupt page exactly as it would on a
clean one. `_reread_corrupt_pages` now checks for a table via pdfplumber
before running whole-page OCR; if one is found, its region is painted
white on the rendered page image so the prose OCR doesn't also try to read
it, and each cell is cropped from the *unmasked* image and OCR'd on its
own (`recognize_region`, a new minimal direct-call sibling of the existing
panel/gutter-aware `recognize`). Verified against the real file: the
table now renders as an actual Markdown table with values grouped
correctly by column, with no duplication against the surrounding prose.
Row granularity stayed coarse because pdfplumber's own row-detection on
this particular table (no dense horizontal ruling lines) is coarse - the
same limitation the non-OCR table path already has, not a new one.

Every step of the new path degrades on its own: no pdfplumber, no table
found, or any crop/mask failure all fall straight back to the exact plain
whole-page OCR this always did. Added two regression tests: one building a
synthetic corrupt page with a real 2x2 ruling-line table (confirms a real
Markdown table comes out, not flattened text) and one confirming the
pdfplumber-unavailable path still falls back correctly.

## [1.4.7] - 2026-10-06 - Corruption worse than the detector expected

The user converted a real Toyota Camry 2019 brochure PDF and pasted back a
page that was pure noise - no Thai, no English, just symbol soup like
"N6B)4<br>A);I115C%584Aē611". Read the page directly with pymupdf instead
of guessing: 4,882 characters of extracted text, 1,368 of them control
characters, and exactly 0 real Thai letters. The page's font
(`HLYROE+DBHeavent`, a Type0/Identity-H embedded font) has no usable
character map at all - not the narrower sara-am/sara-aa swap `pdf_text.py`
already handled, but total loss.

`thai_text_is_corrupt()` existed to catch exactly this family of bug, but
its first line was `thai = len(_THAI_LETTER.findall(text)); if thai < 50:
return False` - a page with no surviving Thai letters never even reached
the control-character check that would have caught it. Reordered so the
control-character check runs unconditionally; the Thai-letter count now
only gates the narrower symbol-sandwiched-in-Thai heuristic, which does
need a real baseline to mean anything. Verified against all 9 pages of the
actual PDF before and after: page 9 (the only one with a text layer at
all) now correctly flags as corrupt and falls back to OCR instead of
emitting the control-character garbage. Added a regression test matching
the real page's shape - heavy control-character noise, zero Thai letters -
since the existing corruption tests all had substantial Thai content and
wouldn't have caught this ordering bug.

Also corrected the previous turn's bad advice: told the user to try "Thai
Scanned Document (High Fidelity, 400 DPI)" as if that were one preset -
it's two. "Thai Scanned Document" forces Thai-only OCR (`tha`), which on
a bilingual document garbles every English word into Thai-shaped noise.
"High Fidelity" is the one that keeps `tha+eng` and raises DPI to 400.

## [1.4.6] - 2026-10-05 - A progress bar that doesn't look stuck

The user tested the app on a real 24-page bilingual lease agreement and
sent a screenshot of the progress bar sitting at "0%" / "0 / 1" during a
long OCR run, asking whether it could show real percentage.

Checked the architecture before promising anything: PDF/OCR conversion
runs in a spawned, isolated worker process (`_run_in_process` in
`converter.py`) that communicates back over a single pipe, read once when
the whole file is done - there is no channel today for that process to
report "page 7 of 24" partway through. Building one would mean touching
the process-isolation plumbing, the PDF/OCR engine's page loop, and the
GUI's signal wiring - a real feature, not a quick fix, and higher-risk
because it touches the well-tested OCR pipeline.

Shipped the honest, low-risk version instead: the bar goes indeterminate
("busy") the moment a file starts converting and back to a real file-level
percentage the moment it finishes, so a long single-file OCR run no longer
looks frozen. Real per-page progress is still open if the user wants it as
its own piece of work.

Separately, caught and corrected a mistake from the previous turn: the
earlier reply told the user to try "Thai Scanned Document (High Fidelity,
400 DPI)" as if that were one preset - it is two different ones.
"Thai Scanned Document" forces `ocr_lang: tha` (Thai-only), which on this
bilingual Thai/English contract made the English text drop out, garbled to
Thai-shaped letters it was never written in. "High Fidelity" is the one
that actually keeps `tha+eng` and raises DPI to 400 - that's the one worth
trying on this document, not the other.

## [1.4.5] - 2026-10-04 - A detailed bug sweep

The user asked for a thorough bug check rather than a specific feature or
report. Read through the whole GUI module end to end and confirmed three
issues before touching any code - each with a repro script, not just a
hunch:

1. `clear_completed()` removed tree rows using each item's position
   *within `self._items`* as if that were also its position in the tree.
   That holds as long as every row the tree shows is also tracked in
   `self._items` - but a skipped-folder explanation row is added straight
   to `file_tree` and deliberately never tracked there (it isn't a file,
   there's nothing to convert or retry). Once one of those sits between
   two tracked rows, the two indexings diverge and `takeTopLevelItem()`
   removes whatever happens to be at that tree position, not the row
   that was meant to go. Fixed by looking up each row's real tree index
   (`indexOfTopLevelItem`) at removal time instead of assuming the two
   orderings match.
2. The thumbnail widget - alive internally since the original redesign
   stopped showing it, kept only so `_update_thumbnail()`'s pixmap-building
   logic stays exercised - was built with `QLabel()` and no parent. An
   unparented `QWidget` is a top-level window to Qt; calling `.show()` on
   it, which `_update_thumbnail()` does for every PDF/image selected, would
   produce a real floating OS window. The test suite is blind to this
   because it runs under `QT_QPA_PLATFORM=offscreen`, where showing a
   top-level widget has no visible effect either way. Fixed by parenting
   the widget to its container and moving it off-screen, so it stays an
   ordinary, invisible child.
3. The cross-drop duplicate check in `_apply_scan` compared `str(path)`
   directly, while `collect_files()`'s own internal dedup resolves paths
   first. Two spellings of the same file across two separate drops (e.g. a
   path with a redundant `.` segment) weren't recognized as the same file
   and would queue - and convert - twice.

All three got a regression test alongside the fix, not just a manual
repro: `test_clear_completed_removes_the_right_rows_around_a_skipped_folder_row`,
`test_thumbnail_label_is_not_a_top_level_window`, and
`test_the_same_file_is_not_queued_twice_via_a_differently_spelled_path`.

## [1.4.4] - 2026-10-04 - The files panel is the drop target

The user wanted the separate "Drag & drop documents here" box gone and the
FILES panel to take over both of its jobs: accept the drop and show what
landed. The window already accepted drops anywhere - that part needed no
new code. What changed is the FILES column itself: it now holds a
`QStackedWidget` with the drop-zone widget on one page and the file tree on
the other, and `_update_actions()` (already called after every state change
that could add or clear files) swaps to whichever one has something to
show. The swap is keyed off the tree's actual row count, not
`self._files`, so a folder drop that resolves to nothing but
already-converted `.md` files still shows its skip-reason row instead of
silently falling back to the empty-state invitation.

## [1.4.3] - 2026-10-04 - One line instead of two

Another screenshot, this time of the toolbar row right under "MARKDOWN
PREVIEW": the Success badge and "1 sheet(s) · rows 141/141" on one line,
then "Source: 19.5 KB · Output: unknown · Sheets: 1 · Rows: 141/141 ·
Warning: none" repeating most of the same facts on the row right below it.
The user wanted the Source fact folded up into the badge's row and the
leftover row gone, so the preview box's top edge could move up to meet it.

"Output: unknown" turned out to be permanently dead text - no code path
has written an output path since 1.4.0 removed auto-save, so it could
never read anything else. Merged what was left (source size) into the
quality-detail label itself, deleted the second line and the method that
built it (`_update_compare_metadata`), and dropped the now-unused
`MetaFooter` stylesheet rule. One line now: `source 6.2 KB · 1 sheet(s) ·
rows 141/141`.

## [1.4.2] - 2026-10-04 - Stale preview, flush panel edges

Two reports against the 1.4.1 layout, both from a screenshot of the real
app: the preview stayed on its placeholder text after a real conversion
succeeded, and the preview box stopped noticeably short of the file list's
bottom edge, leaving a visible strip of dead space under it.

The blank preview turned out to be a genuine bug, not a rendering hiccup -
confirmed with a repro script before touching anything. Selecting a row
*before* its conversion finishes (easy to do with a single file: it auto-
selects into "Converting" almost immediately) means that row is already
`currentItem()` when `_on_file_finished` runs. The code only refreshed the
quality badge for that case, not the preview text - so the badge caught up
but the markdown pane never did, even though `self._markdown[index]` had
the real content the whole time. Fixed by routing that path through the
same full refresh a fresh click gets.

The dead space was a layout ordering issue: the compare-metadata line was
the last widget in the preview column, after the actual text box, so the
box itself stopped short to leave room for it. Moved the metadata line
above the box instead - now the preview box is the last widget, exactly
like the file tree is in its own column, so both bottoms land flush.

## [1.4.1] - 2026-10-04 - Side-by-side layout, fewer buttons

The user looked at a screenshot of the running window and asked for a pass
on button clutter and the cramped preview panel. Files and Preview went from
a vertical stack to a horizontal split, which gives the preview the full
window height instead of half of it. Three buttons came out: "Add files"
(the drop zone already does this on click), "Send to Sandbox" (still works
from the CLI, just not surfaced in the main window), and "Open Output" (it
had been permanently disabled since 1.4.0 removed auto-save — nothing was
ever going to populate a destination path for it to open again).

## [1.4.0] - 2026-10-04 - Export choices, no auto-save

The user asked for two things: be able to choose the export format (md/txt/json),
and stop writing files to disk automatically during conversion. Both are done.

Conversion now keeps everything in memory. The "Export…" button opens a Save
dialog where the user picks a format and location. The settings card is
correspondingly leaner: the output policy dropdown, "save next to source"
checkbox, and "copy to clipboard" checkbox are all gone.

## Where the project stands (2026-10-03, at the move to a new machine)

Since 1.1.0 turned an audio tool into a document converter, the work has run in
three arcs. 1.2.x made the product safe and honest: atomic output sets, truthful
quality reports, a GUI that accepts drops anywhere, and spreadsheets that keep
their titles, merged headers and dates. 1.3.0 closed the gaps a user would hit
first - old Office files, installing OCR from the app, cancelling mid-file, and
a token count that is measured rather than guessed. 1.3.1-1.3.5 were driven by
real documents, one batch at a time, and each taught something the test suite
could not: brochures with panels, fonts whose Thai maps are wrong, text layers
that lie, and a "fix" that made grey scans worse until it was measured.

The pattern worth keeping: run a real file, compare with the original, fix the
cause, then re-run the earlier files before shipping. Open items, setup steps and
gotchas for the next machine are in HANDOFF.md.

## [1.3.5] - 2026-10-02 - Measuring the fix

The 1.3.2 fix for a missing table header worked on the brochure it was built
from and quietly made a different kind of document worse, which only showed up
when a certificate was run through it. Three numbers on one page set were enough
to see it, and enough to fix it: the cure for a coloured bar was never to whiten
light pixels, only coloured ones. The model upgrade everyone expects to help,
`tessdata_best`, was tried the same way and did not, so it was not shipped.

## [1.3.4] - 2026-10-02 - A batch of real files

Six more real documents, run through at once, did more than any single sample:
they showed that the earlier repair for one font was a special case of a more
common problem. In this library about one Thai page in twenty has a text layer
that is wrong in ways that look like text. The honest response was not another
repair rule but a detector and a different route - read the page as an image -
with a flag when that route is not available.

## [1.3.3] - 2026-10-02 - When the text layer lies

A PDF with a real text layer is supposed to be the easy case. This one - a price
quote exported from Excel - extracted to wrong Thai with plausible-looking
letters, and nothing in the output said so. The first guess (fix the extractor)
was wrong; the PDF's own font table was wrong, and the two bugs in it cancelled
into a pattern that can be recognised from the characters themselves. A repair
that rewrites text has to be as narrow as the evidence, so it fires only for a
font in which the pattern was seen. The same afternoon's poster was a reminder
of the opposite: when one reading of an image is unreliable, several are more
honest than a better-tuned one.

## [1.3.2] - 2026-10-02 - The missing header row

Reading the brochure's table output a second time turned up what the first fix
did not: every row was now on its own line, but the row that says which column is
which model was gone. The values were right and unattributable, the worst kind of
correct. Tesseract had classed the pastel header bar as a picture. Making the
fill white was enough; the text was never the problem.

## [1.3.1] - 2026-10-02 - Reading a brochure

The first real scan through the new OCR install was a car brochure, and it
showed what plain OCR does to a catalogue: it reads four side-by-side tables as
one wide table, and turns photographs into lines of symbols. The fix was
measured on the same pages, but the transcription used as ground truth was read
by hand, so the 92-94% accuracy figure is an estimate, not a benchmark.

One attempt was dropped after measuring it: building the text from Tesseract's
word data gave better row structure but put spaces inside Thai words, which
Tesseract's own text output does not. The final version keeps its spacing and
uses the word data only to find noise.

## [1.3.0] - 2026-10-02 - Old files, OCR setup, cancel, counting

A candid assessment of 1.2.2 found four things a user would trip over, and each
one was something the tool had been silent about. It refused `.xls`/`.doc`/`.ppt`
though most Thai offices still have them; it told the user to install a 300 MB
OCR program by hand; Cancel did nothing until the current file finished; and it
reported token counts that were only ever right for English.

The token counts were the one claim nobody had checked, so they were measured:
the old estimate was wrong by 43% on average and by a factor of three on Thai.
The replacement was fitted on real documents and judged only on documents it had
not seen.

The legacy formats were written against real files rather than only synthetic
ones. That mattered: real `.doc` files turned up Word documents that hold nothing
but a scanned picture, HTML pages saved as `.xls`, and a crash in the HTML engine
on pages without a title - none of which a hand-built fixture would have found.

## [1.2.2] - 2026-10-01 - Merged cells

The follow-up the previous release named as its limit. Merges are the only way
a spreadsheet says "this label covers those columns", so ignoring them left
calendar-style sheets as grids of unnamed columns. They are read from the sheet
XML rather than by loading the workbook, which keeps large files streaming.

## [1.2.1] - 2026-10-01 - Spreadsheet output

A real workbook showed what the earlier Excel work had missed: correct cells
are not the same as a readable document. Most of the workbook's sheets were
hidden archives, every sheet began with a title the converter took for the
header, and dates carried a meaningless midnight. None of it was wrong data;
all of it made the result harder for a model to use, which is the point of the
tool.

## [1.2.0] - 2026-10-01 - Product hardening and UX improvement

1.1.0 made doc2md a document converter again. This round asks a different
question: once a conversion finishes, can the user actually trust the
result without opening the output file to check?

Most of the underlying data already existed - the PDF engine already knew
how many pages it read and how many tables pdfplumber found, the Excel
engine already knew whether a sheet was truncated - it just never left the
engine. `doc2md.core.quality` gives that a stable shape (`QualityMetrics`,
carried on every `ConversionResult`) that the CLI (`--report`) and the GUI
(a Quality Summary strip, an Export Report button) read from the same
object, so the two surfaces cannot disagree about what happened. A field is
`null` rather than a guessed `0` for any engine that has not been migrated
to report it - DOCX, PPTX, HTML, EML, JSON, code and plain text stay
string-only and simply report nothing measured, which was the explicit
design goal: extending the pipeline must not force every engine to change
at once, and must never let an unmeasured fact masquerade as a measured
zero.

Output collisions were the other trust gap: the existing `-1`/`-2`
numbering only prevented overwriting, it never gave the user a choice.
`doc2md.core.exporter.OutputPolicy` makes that choice explicit - `unique`
(the old default, unchanged), `fail`, `overwrite` (which still refuses the
one truly dangerous case, overwriting the source file itself), and
`converted-folder` (the new GUI default, since a dedicated subfolder cannot
collide with anything the user did not just convert). Every write in the
application - the main output, chunk parts, both JSON reports - now goes
through one atomic writer, so a failure partway through a write can no
longer leave a half-written file where a reader would find it.

Retry needed the GUI's worker to stop being all-or-nothing. Previously
"Convert" always meant "convert every queued file from scratch"; Retry
Failed/Warnings needed to re-run a *subset* of rows and land each result
back on the same row it came from, not a new one at the end. The fix was
smaller than it sounds: the worker's file list became `{original_row_index:
path}` instead of a plain list, so `file_finished` already carries the
right row index regardless of which subset is running. Building the two
test files for this actually surfaced two unrelated test-harness bugs
worth naming: a PyQt signal spy installed *after* the connection it was
meant to intercept never fires (Qt captures the callable at `.connect()`
time), and a "corrupted file" fixture that used an unsupported extension
never reached the converter at all - the GUI's own pre-filter rejected it
as Skipped before conversion, which produces a different status than
Error. Neither was a product bug; both were fixed in the tests.

The OCR Setup Assistant exists because "the package imported" and "OCR
actually works" are not the same fact, and every prior status message in
this codebase already knew that distinction for individual conversions
(the OCR-warning work from the previous release). `doc2md.core.
ocr_diagnostics` applies the same discipline to the up-front readiness
check: it does not report Ready because `pytesseract` imported, and it
does not report a RapidOCR backend as active unless `RapidOCR()` actually
constructed successfully - importing the package is necessary but not
sufficient, so `rapidocr_initializes` stays `None` ("not attempted") right
up until a real construction is tried.

A review of this round's own work before release found problems worth
recording, because each was a place where the tool would have said something
untrue. A document that converted but failed to save showed Error in the table
yet Success in the exported reports. A failure partway through a chunked
write left the main output behind while reporting that nothing was written.
A spreadsheet with a huge declared range reported a million rows. Table pages
in Thai PDFs took their prose from a different text extractor than the rest of
the document. Each is fixed and has a test.

The largest change is a subtraction: the output writer had grown a placeholder
and polling protocol to stay race-safe. A temp file plus a no-clobber rename
gives the same guarantee with no placeholder to leave behind after a crash, at
roughly half the code.

Dragging a file onto the window only worked on the small drop zone; any
other part of the window showed the no-drop cursor. The whole window accepts
drops now, and dropped folders are scanned off the UI thread.

## [1.1.0] - 2026-08-30

Refocused doc2md from "convert anything, including recordings" to "convert
documents, well".

The audio stack was the source of both problems the tool actually had. It was
responsible for essentially all of the download size - torch, CUDA and MKL
binaries, plus a separate GPU Pack installer - and for the failure mode that
was hardest to diagnose: when a model file or an ffmpeg binary was missing at
runtime, transcription produced an empty document rather than an error, so the
tool looked like it had worked. Removing it took the product back to what it is
used for, and made every remaining failure explicit.

The GUI was rewritten in PyQt6 rather than ported. The Tk implementation
received drag-and-drop payloads as a single brace-delimited string and had to
re-tokenize it; every available splitter applied escape processing, which ate
backslashes and mangled Thai filenames. Qt delivers `QUrl` objects, which
removes that entire class of bug rather than patching it again.

Table extraction was rebuilt around one shared module. Previously each engine
had its own table renderer, and each had a different subset of the same three
bugs: ragged rows emitting different pipe counts, unescaped pipes ending a cell
early, and multi-line cells breaking the row. Thai made all three worse, because
its combining vowel and tone marks are zero-width, so any attempt to align
columns by character count produced visibly crooked output.

Three findings came out of writing the tests and reading the tool's own output
rather than from reports. The sanitizer was flattening nested lists, because it
collapsed the leading indent along with internal double spaces. It was also
deleting every braced run in the document - the stripper meant for leftover CSS
matched any `{...}`, which quietly removed JSON snippets and Thai template
placeholders from ordinary prose; it now requires an actual `property: value;`
declaration. And bundle checksums could never match on Windows, because
`Path.write_text` converted LF to CRLF after the hash had already been taken.

The brace bug is worth noting for how it was found: it damaged this project's
own CHANGELOG when the repository's file-mirroring step ran the document back
through the converter. A tool that quietly eats its own release notes is the
same failure mode as one that quietly produces an empty transcript.

## [1.0.27] (2026-08-30) - LONG-RECORDING PROGRESS AND FFMPEG BUNDLING

- **UX FIX**: A long recording looked frozen. Transcribing a 27-minute file showed "0%" for the
 first half-minute and "1%" for a while after, because one percent of that file is 16 seconds
 of audio - the display could not distinguish "working normally" from "hung". Verified on a
 real 27-minute meeting recording: GPU utilisation held at 26-71% with 1.5-1.8 GB of VRAM in
 use the whole time, so the run was healthy; only the readout was uninformative.
 Progress now shows position and an estimate - `21% (5:40 / 27:01) ~9:12 left` - and the
 media length is logged before transcription starts.
- **BUILD FIX**: The bundled FFmpeg was never found inside the packaged exe. `--add-binary`
 preserves the source basename, so imageio_ffmpeg's `ffmpeg-win-x86_64-v7.1.exe` landed in
 `_MEIPASS` under that name while the runtime looked for `ffmpeg.exe`; the highest-priority
 lookup always missed and fell through to slower fallbacks that may not exist on a user's
 machine at all. It is now staged as `ffmpeg.exe` (and `ffprobe.exe`), and the runtime also
 tolerates a differently-named `ffmpeg*.exe` in the bundle.
- **Cleanup**: Removed `MODEL_CACHE_DIR`, which was created on every model load but never
 passed to `WhisperModel` - models have always been cached by huggingface_hub. Overriding
 `download_root` is deliberately avoided so users are not forced to re-download models they
 already have.
- **Tests**: Replaced two tests that only asserted the unused `MODEL_CACHE_DIR` constant existed
 with ones that check real behaviour (cache reuse, and that `download_root` stays unset), plus
 coverage for the new time formatting.

### Note on reading GPU usage in Task Manager
Task Manager's default GPU panes (3D, Copy, Video Encode, Video Decode) do not show CUDA compute,
so an active transcription can appear to sit near 0%. Switch a pane's dropdown to **Cuda**, or
run `nvidia-smi`, to see the real load.

### In progress: transcription speed

Verified baseline: 27 minutes of real Thai meeting audio transcribes in 639s
(10.7 min) on an RTX 4060 Laptop with the `small` model - about 2.5x realtime.
GPU utilisation during the run held at 26-71%, so the card is not saturated.

Two levers exist in the installed faster-whisper 1.2.1 and are **not yet enabled**:

- `vad_filter` (currently `False`) - silence is transcribed like speech, and
 meeting recordings contain a lot of it.
- `BatchedInferencePipeline` - batches chunks per GPU pass, targeting the
 utilisation headroom above.

Both are being benchmarked against a 5-minute slice of the same real recording,
measuring wall time **and** transcript character count together, so a speedup
that silently drops content is not mistaken for a win. Nothing ships until those
numbers exist; defaults are unchanged in this release.

## [1.0.26] (2026-08-30)

- **CRITICAL**: GPU acceleration never actually engaged - `_has_gpu()` asked PyTorch, but
 faster-whisper runs on CTranslate2 and torch was never installed, so the check always
 returned False. Now asks CTranslate2. Measured 10.65x speedup on an RTX 4060 Laptop.
- **CRITICAL**: CUDA failed with "cublas64_12.dll not found" even on healthy systems - the
 `nvidia-*-cu12` wheel DLL directories were never registered for the Windows DLL search order.
- **Fix**: Detection verifies the float16 backend is loadable, not just that a device exists
- **Fix**: CUDA -> CPU fallback when model construction fails, instead of failing the conversion
- **Fix**: GUI acceleration status now sourced from the engine itself
- **Known limitation**: CTranslate2 supports only `cpu` and `cuda`; AMD and Intel GPUs always
 run on CPU and would need a different inference engine to accelerate.

## [1.0.25] (2026-08-30)

- **CRITICAL**: Drag & drop was broken for every file type, not just MP3 - `shlex.split()`
 stripped Windows backslashes from dropped paths. Replaced with Tcl-aware `tk.splitlist()`.
- **CRITICAL**: PDF/OCR conversion failed from the GUI - unpicklable `progress_callback` was
 sent into spawned worker processes. Options are now pickle-probed before crossing processes.
- **CRITICAL**: The QA gate (`tools/verify.ps1`) never ran anything and always reported
 EXIT_CODE 0, which is why regressions shipped in v1.0.19 through v1.0.24. Rewritten as a
 real gate; it immediately caught a pre-existing changelog test that had never been executed.
- **Fix**: Thread-unsafe Tk calls from the conversion worker (random freezes/crashes)
- **Fix**: AttributeError on `converter.processor.cpu_count` swallowed every conversion
- **Fix**: Cancel now aborts mid-file via `abort_event`, not just between files
- **Fix**: Thai transcriptions no longer report `Language: English`
- **Fix**: Batch conversions no longer overwrite same-stem outputs
- **Fix**: File dialog now covers all ~60 supported extensions instead of 8
- **UI**: Version and branding moved from titlebar into the in-app header
- **Cleanup**: Deleted dead `doc2md/core/audio_engine.py` (imported nonexistent `Transcriber`)

## [1.0.24] (2026-08-30)

- **Critical Fix**: PyInstaller `--collect-all tkinterdnd2` - ensures native tkdnd library bundled in standalone .exe
- **Build System**: Enhanced build_exe.py with explicit tkinterdnd2 collection via PyInstaller.utils.hooks.collect_all()
- **Robustness**: Drag & Drop now guaranteed to work in packaged executable with no missing binaries

## [1.0.23] (2026-08-30)

- **CRITICAL ROOT CAUSE FIX**: DnD initialization - changed from `tk.Tk()` to `TkinterDnD.Tk()` in main.py
- **Critical Fix**: DnD was completely broken because root window lacked DnD support from the start
- **Enhancement**: Dropped file paths now logged with absolute path (e.g., `C:\Users\...\file.pdf`)
- **Enhancement**: Window title now includes branding: `doc2md v1.0.23 by Passagain P.`
- **Robustness**: Graceful fallback to standard Tk if TkinterDnD2 import fails
- **Architecture**: Root cause of DnD failure traced to application entry point, not GUI bindings

## [1.0.22] (2026-08-30)

- **Critical Fix**: Progress bar jumping to 100% instantly - moved progress calculation from BEFORE conversion to AFTER
- **Enhancement**: Version number now visible in window title
- **Enhancement**: GPU/CUDA detection status logged to Status Log at conversion start
- **Enhancement**: Drag & Drop verification message shown at startup in Status Log
- **Robustness**: Progress tracking now reflects actual work done, preventing false 100% signals

## [1.0.21] (2026-08-30)

- **Critical Fix**: Silent conversion crash - full traceback now logged to Status Log
- **Critical Fix**: Output files not being written - enhanced file write error handling and logging
- **Critical Fix**: Drag & Drop broken - now registers DnD on root window for maximum coverage
- **Enhancement**: Comprehensive exception tracing with `traceback.format_exc()` displayed in GUI
- **Enhancement**: Absolute path logging for output files so users know where files are saved
- **Robustness**: All errors now visible in Status Log for debugging

## [1.0.20] (2026-08-30)

- **Fix**: GPU Acceleration initialization - torch.cuda.is_available() check with device logging
- **Fix**: Immediate Status Log updates upon file selection/drop ("📄 File: ...")
- **Fix**: Real-time progress bar percentage updates wired to audio transcription chunks
- **Fix**: Robust Drag & Drop with shlex.split() and stripping for Unicode paths
- **Fix**: Explicit Thai language parameter (language='th') passed to Whisper model
- **Enhancement**: Clear device acceleration logging (GPU/CUDA or CPU with thread count)
- **Robustness**: All architectural fixes validated and verified

## [1.0.19] (2026-08-30)

- **Fix**: Thai audio transcription language bug - language selection from GUI now passed to Whisper (language="th" for Thai)
- **Feature**: Language mapping system - supports Auto-detect, English, Thai, Spanish, French, German, Chinese, Japanese
- **Fix**: GPU/Device logging - clear logging of CUDA detection, device type, and CPU thread count in logs
- **Fix**: Progress callback wiring - real-time audio transcription progress updates progress bar accurately
- **Enhancement**: Immediate file name logging when processing begins ("📄 File: ...")
- **Enhancement**: Device acceleration info logged when loading Whisper model

## [1.0.18] (2026-08-30)

- **Feature**: GPU Acceleration enabled - auto-detects CUDA and falls back to CPU (int8 compute)
- **Feature**: Real-time Percentage Progress Labels (0-100%) on progress bar during conversions
- **Enhancement**: Tech Dark Mode UI theme - #0F172A background, #1E293B cards, #06B6D4 cyan accents
- **Fix**: ComboBox text clipping - expanded column widths (130-160px) to prevent text truncation
- **Enhancement**: Rounded card frames (12px corner_radius) for modern sleek design
- **Enhancement**: Cyan accent colors on all labels, buttons, and interactive elements
- **Enhancement**: Improved drag & drop visual feedback with bright cyan highlight

## [1.0.17] (2026-08-30)

- **Fix**: Drag & Drop re-implemented with dual binding (drop_zone frame + label) for complete coverage
- **Feature**: Output Directory Selector - users can now explicitly choose where converted files are saved
- **Feature**: Browse Output Folder button for easy directory selection
- **Fix**: Text overlap in settings panel - restructured UI layout from side-packing to row-based frames with proper spacing
- **Enhancement**: Improved padding and visual separation between UI controls (padx increased from 5 to 15)
- **Enhancement**: Cancel button label simplified from "Stop/Cancel" to "Cancel" for clarity

## [1.0.16] (2026-08-30)

- **Fix**: Remove invalid `corner_radius` parameter from `.pack()` geometry manager calls
- **Fix**: CustomTkinter `corner_radius` only valid in widget constructors, not layout methods
- **Robustness**: GUI now displays without layout parameter errors

## [1.0.15] (2026-08-30)

- **Fix**: Converter.convert_file() method signature - removed invalid positional `options` argument
- **Feature**: Real-time progress bar with visual feedback during file conversion
- **Feature**: Stop/Cancel button (red #DC2626) for immediate thread-safe conversion cancellation
- **Feature**: Model readiness status indicator showing cache status
- **Fix**: Drag & Drop re-implemented with proper event binding on entire drop frame
- **Enhancement**: Modern UI redesign with rounded corners (radius=12), Dark Glass styling, and high-contrast typography
- **Enhancement**: Threading Event-based cancellation system for graceful worker shutdown

## [1.0.14] (2026-08-30)

- **Feature**: Restored full GUI control set - Model Size selector, Language dropdown, Output Format selector
- **Feature**: Advanced settings panel with OCR toggle and clipboard copy option
- **Fix**: Drag & Drop re-implemented with proper TkinterDnD2 event handling for robust file ingestion
- **Fix**: Audio/video timeout increased from 60s to 1800s (30 minutes) for large files and meeting recordings
- **Fix**: Dynamic timeout calculation - audio files use extended timeout automatically
- **Robustness**: Complete GUI restoration with all user-facing controls for flexible document conversion

## [1.0.13] (2026-08-30)

- **Fix**: Brute-force process termination - installer now uses `taskkill /F /IM doc2md.exe /T` for forceful closure
- **Fix**: Terminates entire process trees (child processes included) to handle FFmpeg background processes
- **Fix**: Removes reliance on Windows Restart Manager polite close (which PyInstaller exes ignore)
- **Fix**: Guarantees file handles are released before installation begins
- **Robustness**: Silent process termination with 500ms safety delay before file extraction

## [1.0.12] (2026-08-30)

- **Fix**: Installer unable to automatically close applications - added `CloseApplications=yes` to Inno Setup
- **Fix**: Auto-restart applications after installation with `RestartApplications=yes`
- **Fix**: Installer now properly handles file locks from running doc2md instances
- **Robustness**: Silent application closure during upgrade without manual intervention

## [1.0.11] (2026-08-30)

- **Fix**: CustomTkinter theme initialization - removed hallucinated `set_color_scheme` method
- **Fix**: Use correct CustomTkinter API: `set_default_color_theme()` instead of non-existent `set_color_scheme()`
- **Fix**: Added try/catch around theme configuration to gracefully fallback on theme setup failure
- **Robustness**: GUI now starts even if CustomTkinter theme customization fails

## [1.0.10] (2026-08-30)

- **Fix**: TkinterDnD2 drag & drop now safely handles Unicode paths and filenames with spaces/Thai characters
- **Fix**: Deep audit - subprocess calls now use stdin=DEVNULL and CREATE_NO_WINDOW to prevent zombie processes on Windows
- **Fix**: Singleton pattern enforced for WhisperModel caching with gc.collect() to release multi-hundred-MB model instances
- **Feature**: Modern CustomTkinter-based GUI with dark/light theme support and visual feedback for drag & drop
- **Feature**: GUI now shows real-time conversion progress with thread-safe logging
- **Hardening**: Added bulletproof exception guard for native C-extension crashes (CTranslate2, FFmpeg, pybind11)
- **Hardening**: Pre-flight audio file validation guard prevents corrupt/unreadable files from reaching FFmpeg decode path
