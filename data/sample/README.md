# data/sample

Invented sample documents for WhatWasThatNow. Everything in this
directory is fictional: the people, organizations, product names, dates
and events are invented, and no real name, address, phone number,
account number or case detail appears here. Email addresses use the
reserved example domains example.com, example.org and example.net, and
the phone number below uses the fictional 555 range.

Regenerate the corpus with:

    python3 scripts/generate_sample.py

The generator uses only the Python standard library and is fully
deterministic: running it twice on a clean tree produces byte-identical
files.

## People

- Priya Nandakumar uses two email addresses, priya.nandakumar@example.com and priya.nandakumar@example.net, and the phone number +1 555 010 0182. The two addresses appear in different emails, never in the same header.
- Amara Diallo (amara.diallo@example.com) is the recipient added late to the four-email thread: they are not a To or Cc recipient of the first message, and join as a Cc on the fourth message of thread-launch-schedule.pdf.

## Files

- `thread-launch-schedule.pdf` - A four-email thread in one PDF about the Porter launch schedule; each later email quotes the earlier one.
- `email-01-fieldstone-redlines.pdf` - Single email: counsel sends redlines on the supplier agreement.
- `email-02-re-redlines.pdf` - Single reply email quoting the redlines message.
- `email-03-launch-review-draft.pdf` - Single email: the outside reviewer sends a draft.
- `email-04-launch-budget-overage.pdf` - Single email: finance flags a battery budget overage.
- `email-05-battery-shipment-confirmation.pdf` - Single email: the supplier confirms the battery shipment.
- `email-06-re-battery-shipment.pdf` - Single reply email quoting the shipment confirmation.
- `email-07-battery-inspection-plan.pdf` - Single email: the inspection plan for the battery packs.
- `email-08-pilot-new-date.pdf` - Single email: the pilot date is announced.
- `email-09-retainer-invoice.pdf` - Single email: counsel sends the November invoice.
- `email-10-re-retainer-invoice.pdf` - Single reply email quoting the invoice message.
- `email-11-launch-review-final-notes.pdf` - Single email: the outside reviewer sends final notes.
- `email-12-battery-test-results.pdf` - Single email: the battery test results are reported.
- `email-13-status-call-agenda-a.pdf` - First copy of the genuine duplicate: identical to email-13-status-call-agenda-b.pdf.
- `email-13-status-call-agenda-b.pdf` - Second copy of the genuine duplicate: identical to email-13-status-call-agenda-a.pdf.
- `email-14-forward-shipment-a.pdf` - First copy of the altered quote: the quoted shipment text is accurate.
- `email-14-forward-shipment-b.pdf` - Second copy of the altered quote: the same forward with changed wording inside the quoted text.
- `scan-launch-readiness-note.pdf` - A scanned readiness note rendered as an image-only page with no text layer; only OCR can recover its words.
