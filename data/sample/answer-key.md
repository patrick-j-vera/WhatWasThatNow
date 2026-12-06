# Answer key

Human-readable companion to `answer-key.json`. Both files are generated
by `scripts/generate_sample.py` from the same source of truth as the
corpus, so the key cannot drift from the emails. The key, like the
corpus, is invented.

## Files

| file | kind | demonstrations | description |
|------|------|----------------|-------------|
| `thread-launch-schedule.pdf` | thread | thread-member, late-added-recipient | A four-email thread in one PDF about the Porter launch schedule; each later email quotes the earlier one. |
| `email-01-fieldstone-redlines.pdf` | single | - | Single email: counsel sends redlines on the supplier agreement. |
| `email-02-re-redlines.pdf` | single | - | Single reply email quoting the redlines message. |
| `email-03-launch-review-draft.pdf` | single | - | Single email: the outside reviewer sends a draft. |
| `email-04-launch-budget-overage.pdf` | single | - | Single email: finance flags a battery budget overage. |
| `email-05-battery-shipment-confirmation.pdf` | single | - | Single email: the supplier confirms the battery shipment. |
| `email-06-re-battery-shipment.pdf` | single | - | Single reply email quoting the shipment confirmation. |
| `email-07-battery-inspection-plan.pdf` | single | - | Single email: the inspection plan for the battery packs. |
| `email-08-pilot-new-date.pdf` | single | - | Single email: the pilot date is announced. |
| `email-09-retainer-invoice.pdf` | single | - | Single email: counsel sends the November invoice. |
| `email-10-re-retainer-invoice.pdf` | single | - | Single reply email quoting the invoice message. |
| `email-11-launch-review-final-notes.pdf` | single | - | Single email: the outside reviewer sends final notes. |
| `email-12-battery-test-results.pdf` | single | - | Single email: the battery test results are reported. |
| `email-13-status-call-agenda-a.pdf` | single | duplicate-copy | First copy of the genuine duplicate: identical to email-13-status-call-agenda-b.pdf. |
| `email-13-status-call-agenda-b.pdf` | single | duplicate-copy | Second copy of the genuine duplicate: identical to email-13-status-call-agenda-a.pdf. |
| `email-14-forward-shipment-a.pdf` | single | altered-copy | First copy of the altered quote: the quoted shipment text is accurate. |
| `email-14-forward-shipment-b.pdf` | single | altered-copy | Second copy of the altered quote: the same forward with changed wording inside the quoted text. |
| `scan-launch-readiness-note.pdf` | scan | scanned-page | A scanned readiness note rendered as an image-only page with no text layer; only OCR can recover its words. |

## Emails

| id | file | page | subject | author | to | cc | sent date | quotes | unknown |
|----|------|------|---------|--------|----|----|-----------|--------|---------|
| thread-launch-schedule.pdf#1 | thread-launch-schedule.pdf | 1 | Porter launch schedule - battery status | priya.nandakumar@example.com | mara.chen-fernandez@example.com, tomas.okonkwo@example.com | - | Thu, 12 Nov 2026 09:14:00 -0500 | - | bcc |
| thread-launch-schedule.pdf#2 | thread-launch-schedule.pdf | 2 | Re: Porter launch schedule - battery status | mara.chen-fernandez@example.com | priya.nandakumar@example.com | tomas.okonkwo@example.com | Thu, 12 Nov 2026 10:02:00 -0500 | thread-launch-schedule.pdf#1 | bcc |
| thread-launch-schedule.pdf#3 | thread-launch-schedule.pdf | 3 | Re: Porter launch schedule - battery status | tomas.okonkwo@example.com | priya.nandakumar@example.com, mara.chen-fernandez@example.com | - | Thu, 12 Nov 2026 11:45:00 -0500 | thread-launch-schedule.pdf#2 | bcc |
| thread-launch-schedule.pdf#4 | thread-launch-schedule.pdf | 4 | Re: Porter launch schedule - battery status | priya.nandakumar@example.com | mara.chen-fernandez@example.com, tomas.okonkwo@example.com | amara.diallo@example.com | Thu, 12 Nov 2026 13:20:00 -0500 | thread-launch-schedule.pdf#3 | bcc |
| email-01-fieldstone-redlines.pdf#1 | email-01-fieldstone-redlines.pdf | 1 | Fieldstone supply agreement - redlines | lena.ruiz@example.com | priya.nandakumar@example.com | - | Wed, 11 Nov 2026 16:05:00 -0500 | - | bcc |
| email-02-re-redlines.pdf#1 | email-02-re-redlines.pdf | 1 | Re: Fieldstone supply agreement - redlines | priya.nandakumar@example.com | lena.ruiz@example.com | - | Thu, 12 Nov 2026 08:31:00 -0500 | email-01-fieldstone-redlines.pdf#1 | bcc |
| email-03-launch-review-draft.pdf#1 | email-03-launch-review-draft.pdf | 1 | Launch review draft | sam.whitfield@example.net | priya.nandakumar@example.net | - | Fri, 13 Nov 2026 09:22:00 -0500 | - | bcc |
| email-04-launch-budget-overage.pdf#1 | email-04-launch-budget-overage.pdf | 1 | Launch budget - battery overage | amara.diallo@example.com | priya.nandakumar@example.net | - | Mon, 16 Nov 2026 10:11:00 -0500 | - | bcc |
| email-05-battery-shipment-confirmation.pdf#1 | email-05-battery-shipment-confirmation.pdf | 1 | Battery shipment confirmation | diego.santos@example.org | tomas.okonkwo@example.com | - | Mon, 16 Nov 2026 11:03:00 -0500 | - | bcc |
| email-06-re-battery-shipment.pdf#1 | email-06-re-battery-shipment.pdf | 1 | Re: Battery shipment confirmation | tomas.okonkwo@example.com | diego.santos@example.org | - | Mon, 16 Nov 2026 11:47:00 -0500 | email-05-battery-shipment-confirmation.pdf#1 | bcc |
| email-07-battery-inspection-plan.pdf#1 | email-07-battery-inspection-plan.pdf | 1 | Battery pack inspection - Monday | mara.chen-fernandez@example.com | tomas.okonkwo@example.com, priya.nandakumar@example.com | - | Mon, 16 Nov 2026 12:30:00 -0500 | - | bcc |
| email-08-pilot-new-date.pdf#1 | email-08-pilot-new-date.pdf | 1 | Porter pilot - new date | priya.nandakumar@example.com | mara.chen-fernandez@example.com, tomas.okonkwo@example.com | amara.diallo@example.com, lena.ruiz@example.com | Tue, 17 Nov 2026 09:05:00 -0500 | - | bcc |
| email-09-retainer-invoice.pdf#1 | email-09-retainer-invoice.pdf | 1 | Retainer invoice - November | lena.ruiz@example.com | amara.diallo@example.com | - | Tue, 17 Nov 2026 14:20:00 -0500 | - | bcc |
| email-10-re-retainer-invoice.pdf#1 | email-10-re-retainer-invoice.pdf | 1 | Re: Retainer invoice - November | amara.diallo@example.com | lena.ruiz@example.com | - | Wed, 18 Nov 2026 09:00:00 -0500 | email-09-retainer-invoice.pdf#1 | bcc |
| email-11-launch-review-final-notes.pdf#1 | email-11-launch-review-final-notes.pdf | 1 | Launch review - final notes | sam.whitfield@example.net | priya.nandakumar@example.com | - | Wed, 18 Nov 2026 15:45:00 -0500 | - | bcc |
| email-12-battery-test-results.pdf#1 | email-12-battery-test-results.pdf | 1 | Battery pack test results | mara.chen-fernandez@example.com | priya.nandakumar@example.com | - | Thu, 19 Nov 2026 10:10:00 -0500 | - | bcc |
| email-13-status-call-agenda-a.pdf#1 | email-13-status-call-agenda-a.pdf | 1 | Friday status call | priya.nandakumar@example.com | lena.ruiz@example.com | - | Thu, 19 Nov 2026 16:30:00 -0500 | - | bcc |
| email-13-status-call-agenda-b.pdf#1 | email-13-status-call-agenda-b.pdf | 1 | Friday status call | priya.nandakumar@example.com | lena.ruiz@example.com | - | Thu, 19 Nov 2026 16:30:00 -0500 | - | bcc |
| email-14-forward-shipment-a.pdf#1 | email-14-forward-shipment-a.pdf | 1 | Fwd: Battery shipment confirmation | tomas.okonkwo@example.com | amara.diallo@example.com | - | Mon, 16 Nov 2026 13:05:00 -0500 | email-05-battery-shipment-confirmation.pdf#1 | bcc |
| email-14-forward-shipment-b.pdf#1 | email-14-forward-shipment-b.pdf | 1 | Fwd: Battery shipment confirmation | tomas.okonkwo@example.com | amara.diallo@example.com | - | Mon, 16 Nov 2026 13:05:00 -0500 | email-05-battery-shipment-confirmation.pdf#1 | bcc |

## Participants

### Two-address person

- Priya Nandakumar holds:
  - email: priya.nandakumar@example.com
  - email: priya.nandakumar@example.net
  - phone: +1 555 010 0182
  - priya.nandakumar@example.com appears in: thread-launch-schedule.pdf#1, thread-launch-schedule.pdf#2, thread-launch-schedule.pdf#3, thread-launch-schedule.pdf#4, email-01-fieldstone-redlines.pdf#1, email-02-re-redlines.pdf#1, email-07-battery-inspection-plan.pdf#1, email-08-pilot-new-date.pdf#1, email-11-launch-review-final-notes.pdf#1, email-12-battery-test-results.pdf#1, email-13-status-call-agenda-a.pdf#1, email-13-status-call-agenda-b.pdf#1
  - priya.nandakumar@example.net appears in: email-03-launch-review-draft.pdf#1, email-04-launch-budget-overage.pdf#1
  - +1 555 010 0182 appears in: email-08-pilot-new-date.pdf#1

### Late-added recipient

- Amara Diallo (amara.diallo@example.com) first appears as Cc on thread-launch-schedule.pdf#4; absent from: thread-launch-schedule.pdf#1, thread-launch-schedule.pdf#2, thread-launch-schedule.pdf#3.

### Duplicate pair

- `email-13-status-call-agenda-a.pdf` and `email-13-status-call-agenda-b.pdf` are byte-identical. `email-13-status-call-agenda-a.pdf` is authoritative; the message counts once.

### Altered pair

- `email-14-forward-shipment-a.pdf` carries the accurate quote; `email-14-forward-shipment-b.pdf` is altered.
- The altered copy changes 'today' to 'on Monday' and 'fifteen minutes out' to 'an hour out' inside the quoted shipment text; the author's own words are unchanged.
  - Accurate: > Confirmed: the truck with the forty battery packs will reach your dock today by 14:00., > The driver will call your receiving line when he is fifteen minutes out.
  - Altered: > Confirmed: the truck with the forty battery packs will reach your dock on Monday by 14:00., > The driver will call your receiving line when he is an hour out.

### Scanned page

- `scan-launch-readiness-note.pdf` exists only as an image (no text layer) and can only be read by OCR. Not an email: it has a document date but no sent date, sender address or recipients. Its words exist only as pixels in an image, so only OCR can recover them.
- Unknown values: sent_date, sender, recipients.

## Ten test searches

### 1. battery pack inspection

- Expected: `email-07-battery-inspection-plan.pdf` page 1 (`email-07-battery-inspection-plan.pdf#1`).
- Kind: keyword-friendly.
- Why: The subject and body are the Monday battery pack inspection plan; the query terms appear verbatim in the subject.

### 2. pack 27 charge cycle

- Expected: `email-12-battery-test-results.pdf` page 1 (`email-12-battery-test-results.pdf#1`).
- Kind: keyword-friendly.
- Why: Reports that pack 27 failed the charge cycle and is quarantined.

### 3. battery overage

- Expected: `email-04-launch-budget-overage.pdf` page 1 (`email-04-launch-budget-overage.pdf#1`).
- Kind: keyword-friendly.
- Why: Finance flags the battery line over budget because of the expedited truck.

### 4. late-delivery remedy

- Expected: `email-01-fieldstone-redlines.pdf` page 1 (`email-01-fieldstone-redlines.pdf#1`).
- Kind: keyword-friendly.
- Why: Counsel flags the weak late-delivery remedy in clause 7.

### 5. November retainer invoice

- Expected: `email-09-retainer-invoice.pdf` page 1 (`email-09-retainer-invoice.pdf#1`).
- Kind: keyword-friendly.
- Why: Counsel sends the November retainer invoice and its total.

### 6. forty battery packs

- Expected: `email-05-battery-shipment-confirmation.pdf` page 1 (`email-05-battery-shipment-confirmation.pdf#1`).
- Kind: keyword-friendly.
- Why: The supplier confirms the truck with the forty battery packs arrives today.

### 7. clause 12 inspection rights

- Expected: `email-02-re-redlines.pdf` page 1 (`email-02-re-redlines.pdf#1`).
- Kind: keyword-friendly.
- Why: Priya asks counsel to check clause 12 on inspection rights.

### 8. packs passed the bench check

- Expected: `email-12-battery-test-results.pdf` page 1 (`email-12-battery-test-results.pdf#1`).
- Kind: keyword-friendly.
- Why: Reports that thirty-nine of forty packs passed the bench check; the query terms appear in the body.

### 9. When will the real test begin?

- Expected: `email-08-pilot-new-date.pdf` page 1 (`email-08-pilot-new-date.pdf#1`).
- Kind: meaning-only.
- Why: The pilot (the real test) is set for Monday 23 November in the new-date email. This is the only deliberately meaning-only search.

### 10. What was the weather forecast for launch day?

- Expected: nothing found in the corpus.
- Kind: no-match.
- Why: Nothing in the corpus mentions weather or a forecast; the honest answer is that nothing was found.

