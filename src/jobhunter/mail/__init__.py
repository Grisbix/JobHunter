"""Application statuses read in emails (step G4), read-only.

- `lecture`: the emails, from an export the user chooses (Google Takeout .mbox,
  folder of .eml files) — never a connection to a mailbox;
- `statuts`: for each email, the tracked application it concerns and the status it
  suggests (acknowledgement, interview, rejection).

Nothing is written without validation, one suggestion at a time
(`programmes.statuts_mail`, or the application's window). An email is untrusted input:
it is only read and classified, never followed (no link opened, no attachment read).
"""
