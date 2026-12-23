# The programs — what does what

Formerly `data/README.md`. Since 2.0, the programs live in
`src/jobhunter/programs/` (and the engine in the other packages of `src/jobhunter`);
`data/` keeps only the data. The names below are the historical file names:
`job_sources.py` is `jobhunter.sources`, `queue_io.py` is
`jobhunter.storage.queue`, `web_nav.py` is `jobhunter.navigation`, etc.
(`docs/architecture.md`).

**Daily entry point: the app (`JobHunter.pyw`).** Almost everything here is called by
it. The command line is for when a program needs the keyboard, or for batch
operations: `python JobHunter.pyw <commande>` (or `python -m jobhunter
<commande>` once installed), and any program by its name
(`python JobHunter.pyw probe_ats`).

**The file that matters: the queue** (`queue.sqlite3` since 3.77, `apply_queue.json`
before: ADR 0016). All the offers are in it — their descriptions in a table apart
(`descriptions.json` until 3.76; they weighed 64% of the file,
which 13 programs rewrote in full to modify a single offer). The separation is
invisible: `queue_io.charger()` reinjects them.

**To read or write the queue, go through `queue_io`.** Not `json.loads`: a direct read
no longer sees the descriptions, and a direct write loses the lock.

**For `applications.json`, go through `suivi_io`.** Same reason, higher stakes: a lost offer is
found again by the scan tomorrow; a lost application never comes back.

---

## The foundation — read by almost everything

| Program | Role |
|---|---|
| `web_nav.py` | Web navigation (Playwright): cookies, ATS detection, offer search, fallback to the career page. 3400 lines, the biggest piece. |
| `site_strategies.py` | Per-site strategies for the 62 sites without an account. |
| `util.py` | **Atomic** JSON writing (tmp + `os.replace`), inter-process lock (breaks that of a dead process), and the shared helpers: `chemin_de`, `url_de`, `existe`, `sans_accent`, `cle`. |
| `queue_io.py` | **The only access path to `apply_queue.json`.** `charger()` to read, `transaction()` to write (lock + fresh re-read + atomic write). Separates the descriptions into `descriptions.json`. |
| `suivi_io.py` | **The only access path to `applications.json`** — the applications, the project's least reconstructible data. Same contract as `queue_io`: `charger()`, `transaction()`, `modifier()`, `poser()`. |
| `stopping.py` | **Nothing runs on behind a closed application.** The application starts every program with `stopping.lancer` (stdin a pipe, `JH_ARRET_ENTREE=1`) and closes that pipe on « Stop » or when its window closes; Windows closes it too if the application dies. `import jobhunter` then watches the pipe: a program gets a KeyboardInterrupt (its `finally` and rolled-back transactions run), a cooperative one (`cooperer()`, the availability check) only sees `ARRET` set. Still running 90 s later: its whole tree is killed. The pipeline passes the pipe on to each step and to each profile. |
| `ats_match.py` | **The scoring.** Six weighted axes (ESG ×3, finance ×2, AI ×1.5), cap by ESG density, seniority and experience penalty. |

## Offer collection

| Program | Role |
|---|---|
| `scrape_jobs.py` | Reads the career sites of `unique_domains.txt` in a browser, by rounds (`sources.site_rounds`, state in `_career_sites_read.json`): the one read the longest ago first, not twice in 20 h, and none whose direct feed already brings offers (`--tous` reads them all). Writes `offres_fraiches.json` **and merges into the queue after each site** (`--no-merge` to abstain); `--budget` stops between two sites. Respects `robots.txt`, unless the profile sets `collecte.robots_txt` to `"indication"` (`collect_policy`). |
| `job_sources.py` | Broad scan — ATS APIs, public LinkedIn, V.I.E, FIR, Talent, France Travail, WTJ — **and merge** into the queue. Writes `offres_scan.json`. |
| `add_offer.py` | Paste an offer link → analyses the page → queue + CV/letter. |
| `probe_ats.py` | Tests candidate slugs on the 5 public ATS APIs. |
| `probe_careers.py` | **Finds the real career page** of each site and **the ATS behind it**. Reads the home page (the site itself says where it recruits), then the sitemap, then guesses — in that order. Writes `carrieres_detectees.json`. |
| `probe_workday.py` | Finds the public Workday feeds of large groups. |
| `probe_keywords.py` | Measures the **real yield** of a search keyword. |
| `setup_francetravail.py` | Installs and checks the France Travail API credentials. |

## Queue quality

| Program | Role |
|---|---|
| `scrape_desc.py` | Fetches the description from the offer page. Fails on anti-bot sites. |
| `linkedin_desc.py` | LinkedIn descriptions via the **public guest API**, where `scrape_desc` hits the login wall. Re-scores right away. |
| `linkedin_closed.py` | Removes the LinkedIn offers that no longer accept applications. Deletes only on a positive signal. |
| `enrich_homepages.py` | Finds the home page of companies without an offer URL. |
| `link_check.py` | Checks the URLs (live / dead / soft-404). Module. |
| `recheck_dead.py` | Soft-404s rendered in JavaScript (HTTP 200 but empty body). |
| `availability_audit.py` | Checks the whole queue without a browser and removes closed offers; Workday, Ashby and Greenhouse through their public API first (`ats_liveness.py`, their pages are the same JavaScript shell open or closed); waits and resumes on 429; `--duree` stops it by itself before removing. Step 4b of the pipeline: everything on Sunday; the other days Workday and a LinkedIn batch (`--linkedin 80`, the best first, stopped at the first 429). A low fit nobody touched is not checked when a retention is set: the retention archives it. `garder_ouvertes` checks the offers about to get documents, on the spot. Ctrl+C, « Stop » or closing the application stops it cleanly (`stopping.py`): state kept, the closed offers already found removed, then it exits. |
| `reposts.py` | « Signal » column: knock-out conditions first (`scoring.knockouts`: licence, nationality, right to work, clearance; profile section `eliminatoires`), an offer back under a new address on the same site (history `_offres_vues.json`, 90 days; count in `republiee`, used by the rank), and the same text under another company (64-bit SimHash, agencies and job boards). Observations only. Step 4a. Limit: two identical titles opened in parallel at one company look like a repost. |
| `archive_postings.py` | A copy of the posting of every application (PDF + .txt in `Letters/Postings/`, engine `jobhunter.postings`), written once from the queue's text, never rewritten. Also done by the app at the « postulé » click. Step 4a2. `jobhunter postings`. |
| `posting_watch.py` | Rereads the postings of the open applications (every 3 days, 120 days) and compares them with the copy kept (`jobhunter.posting_changes`: pay, remote work, contract, language, dates, experience). Field `annonce_modifiee`, shown on the sheet and the applications board. LinkedIn, V.I.E API and pages with a schema.org JobPosting only; a refusal or a 429 stops that site for the run. A copy that came from elsewhere (under 80 % of the same words) is not compared: the first reading becomes the reference. Observations only. Step 4a3. `jobhunter posting-watch`. |
| `restore.py` | Puts the queue back as it was in a backup (daily, before the audit, before the sort): `--liste`, then a name; inspection by default, `--appliquer` writes. Never restores the tracker, keeps the tracked offers, loses no description, and copies the state before so the restoration can be undone. `jobhunter restore`. |
| `queue_tools.py` | Queue maintenance. |
| `rescore_ats.py` | Recomputes `ats_pct` and `skills_match` over the whole queue. |
| `fit_components.py` | Prints, as JSON, what the fit of each offer is made of apart from the weights (`scoring.fit.Composantes`): the Profil panel reads it once, then recomputes the queue for each change of weights. |
| `export_queue_csv.py` | Readable backup as CSV. |

## Documents — CVs and letters

| Program | Role |
|---|---|
| `tailor_application.py` | **Generates** the CV and the letter tailored to an offer. Contains `titre_poste()`, the cleaning of the job title. |
| `generate_docs.py` | Batches from the queue. Selectors: `--top`, `--all`, `--sans-source`, `--objet`, `--collisions`, `--cv-generique`. |
| `rename_docs.py` | Names in the format `Camille_Exemple_CV/Lettre_<Poste>_<Entreprise>`. |
| `sync_docs.py` | Consistency enforcer: the `.docx` is the source, the PDF derives from it. |
| `refresh_letters.py` | Refreshes all the letters — date (French and English), order, subject; PDFs in batches. `dater()` dates the one letter the assisted application shows. Idempotent. |
| `fix_letters.py` | Justifies the body and turns on hyphenation in existing letters; PDFs in batches. |

## Application and tracking

| Program | Role |
|---|---|
| `ranking_evaluation.py` | The ranking against the judgements in the tracking: AUC and interval, precision of the top ones, worst errors; `--enregistrer` keeps a reference (`data/_evaluation.json`); `--analyse` splits by contract, field and zone and tries contract bonuses (`scoring.calibration`), suggesting one only if its gain's 90 % interval stays above zero. The ranking is `scoring.ranking.rang`. `python JobHunter.pyw evaluation`. Read-only. |
| `source_yield.py` | Per-source report of the collections (log `data/_rendement.jsonl`): returned, new, relevant, time, verdict (ok, nothing to take, limited, partial, refused); then the followed companies silent for 30 days (`sources.feeds.muet`: failing, empty page, nothing for the profile). `python JobHunter.pyw yield`. Read-only. |
| `check_folders.py` | Check of the application files before sending (read-only): readable PDF, one page, contact details, template filled in; prefers the up-to-date PDF over its .docx. Step 5b of the pipeline. `python JobHunter.pyw check`. |
| `apply_runner.py` | Fills in the forms, **semi-automatic**: the final click to send remains yours. Driven by the Candidatures panel of the app (`--pilote`) or by keyboard; after "envoyé" (sent), observes the page and writes the tracking with the proof (`envoi` confirmed / uncertain, screenshot in `data/_proofs/`). |
| `mail_statuses.py` | Statuses proposed from the emails received (rejection, interview, acknowledgement of receipt), **validated one by one**: `jobhunter mail-statuses --mbox …` (Google Takeout export), `--eml <dossier>`. No mailbox connection: the Gmail API reading was removed on 2026-12-13 (a read token opened the whole mailbox). The status only moves downstream; the entry keeps the quoted email (`courriel`). Window in the app: Maintenance → "Statuts depuis mes courriels…" (Statuses from my emails…). Engine: `jobhunter.mail`. |
| `follow_ups.py` | D+7 / D+10 follow-up emails per offer. `--brouillons` prepares those of all the follow-ups due, opening nothing and sending nothing: Windows task `Relances`, on Monday at 9:30, report in the vault (`Routines/Relances/`). |
| `weekly_metrics.py` | Report of the week, read-only: applications sent, to follow up, replies, pipeline merges and days without a run. Launched on Sunday at 21:00 by the Windows task `Metriques_Emploi`; output in the vault, `Routines/Metriques_Emploi/`. |
| `notify_matches.py` | Windows alert when a high-fit offer arrives. |
| `access.py` | Manages access to the sites **without ever storing a password**. |
| `test_site_access.py` | Measures which sites of the queue can be opened. |

## Tests

| Program | Coverage |
|---|---|
| `test_patterns.py` | 68 cases — form recognition, offer search, filling in. |
| `test_job_titles.py` | 38 cases — title cleaning, elision, idempotence. |
| `test_contracts.py` | 26 cases — deduction of the contract type, and its false positives. |
| `test_sources.py` | 24 cases — arbitration of duplicates between sources. |
| `test_queue_io.py` | 25 cases — exclusion between processes, no write on exception, separation of the descriptions. |
| `test_applications.py` | 9 cases — a recorded application never disappears, even if its posting closes. |
| `test_follow_ups.py` | 11 cases — D+7 then D+10 template, edited draft never overwritten, nothing is sent. |
| `test_weekly_metrics.py` | 26 cases — dates `AAAA-MM-JJ` and `jj/mm`, entries without a date, follow-up threshold, pipeline logs. |
| `test_web_nav_mock.py` | 20 cases — network and Ollama mocked. |
| `test_web_nav.py` | Synthetic tests of `web_nav`, without network. |
| `test_live_nav.py` | Real read-only test on real career sites. |

The first five run without network: `python test_patterns.py`, etc.

## The rest — pipeline, profile, maintenance

Added by the audit of 2026-11-03: 23 programs were missing from this page.

| Program | Role |
|---|---|
| `daily_pipeline.py` | **The morning scan**, one entry point: backup, collection in five merged passes, descriptions, sort, reposts and postings (4a, 4a2), availability (4b: all on Sunday, Workday + a LinkedIn batch the other days), documents, checks. |
| `sort_rejections.py` | The offers the sort removed, remembered 30 days so the collection does not take them back; keeps the excerpt that decided an « experience » removal. |
| `exclusions.py` | The offers the user set aside, and why: blocks their return, and the reasons correct the scoring. |
| `recipes.py` | Replays the cleanup recipes (`_recettes.json`) on the queue; preview by default, `--appliquer` writes under the lock. Spares tracked offers. |
| `reclassify_domains.py` | Gives each offer the domain its title calls, after the trades changed. |
| `top_offers.py` | The N offers to handle now, not the N best scores: usable link, experience, already applied, closed. |
| `search_preview.py` | Which offers a title filter keeps, as JSON — collects and changes nothing. |
| `final_site.py` | Finds a LinkedIn-only offer again on the employer's site. |
| `probe_ats_queue.py` | Which companies of the queue expose a readable ATS feed. |
| `verify_ats_slugs.py` | Does a guessed ATS feed really belong to the targeted company (lever/cic is not the CIC bank). |
| `wtj_desc.py` | Welcome to the Jungle descriptions, from the JSON the page carries. |
| `add_vie.py` | Adds a V.I.E offer (single-page site the scan cannot read) with CV and letter. |
| `regenerate_docs.py` | Redoes existing letters and CVs with the current generator; the CVs that overflow are fitted on one page in batches (`cv.cvs_une_page`). |
| `proofread_letters.py` | Re-reads the generated letters and reports what is wrong, changing nothing. |
| `check_repetitions.py` | Repetitions in the generated letters. |
| `first_launch.py` | Creates the profile from the CV (`jobhunter profile <cv>`). |
| `skills_catalog.py` | Generic skills library, all professions, searched by `first_launch`. |
| `rome_catalog.py` | France Travail's ROME 4.0 (1,900+ jobs): the job a target title names, its titles and skills, when no hand-written family of `skills_catalog` matches. Asset built by `tools/build_catalogue_rome.py`. |
| `check_profile.py` | How the profile treats offer titles, without network. |
| `profiles_cli.py` | `jobhunter profiles`: list, switch, create profiles from a terminal. |
| `migrate.py` | Moves a 2.x data folder (French names) to the 3.x layout. |
| `update.py` | Updates JobHunter (signed release or git), never touching the data; git and pip are time-bounded. |
| `shortcut.py` | Start-menu and desktop shortcut for a source or pip installation. |
| `_example_profile.py` | Imported first by the live tests: they run on the example profile, never the real one. |

## Out of scope

No account creation and no reading of a mailbox by a program: these are
actions the user does themselves.

---

## Code pitfalls, learned the hard way

**A generic « click the best candidate » ends up on the send button.** The careers-page
search scored any short button; inside a multi-screen form the best one was « Submit
application ». Clicks go through `navigation/send_guard.py`, which judges the element at the
moment of the click, whatever chose it.

**`\b` in a regex written through a shell heredoc.** It becomes either the backspace
character `\x08`, or a literal backslash. In both cases the pattern compiles, raises
nothing, and **never matches again**. Three occurrences. `job_sources.py` and
`tailor_application.py` now refuse to start if one of their patterns is corrupted.

**A selector must compare the content of the file, not the source data.** A test like
`titre_poste(brut) != brut` is permanently true: it never converges and
keeps proposing the same offers forever.

**Windows ignores the case of file names.** Two names that differ only by
case are **a single file**. Any name deduplication must group in lowercase.

**`sys.stdout.reconfigure(encoding="utf-8")` is mandatory** in any program that
prints an emoji. Without it, redirected output (pipe, log, scheduled task) falls back to
cp1252 and raises `UnicodeEncodeError` on the first line.

**A posting closes AFTER one has applied to it.** Any automatic deletion must therefore
spare the offers present in `applications.json` — otherwise it deletes first those
the user applied to, and the trace becomes orphaned.

**Check an import by loading the module, not by analysing the syntax.** `ast.parse`
passes on a missing `import`; the error only comes out at run time.

**An index must point to the object you keep, not to the one you read.**
`merge_into_queue` stored in its index the dict coming from the *scan*, whereas the queue
received a *different* dict. Any URL or description promotion arriving later in the
same batch was therefore written to an orphan: the counters announced "1 link promoted"
and the queue kept the LinkedIn link and its empty description. This is the **normal** case, not
an edge case — one `--all` chains ATS, LinkedIn, WTJ, eFC and Indeed on the same posting.

**A guard that chooses its targets by name ends up missing some.** The check of the `\b`
only looked at the globals prefixed `_RX_`: it ignored `_DOMAIN_RX`, `_HARD_NEG_RX`
and `_AI_RX`, that is exactly the patterns of `title_ok`, the filter that decides what
enters the queue. It now sweeps **every** `re.Pattern` of the module.

**Two keyword lists that must agree diverge silently.** `title_ok` requires
a word from the broad lexicon (`scrape_jobs`) **and** a job word (`_DOMAIN_RX`): a term
present in one and absent from the other makes the offer be thrown away without a word. "CSRD" was a
*search* keyword of the scan and lived in `_DOMAIN_RX`, but not in the lexicon — these offers were
requested from LinkedIn only to be thrown away on arrival. `test_sources.py` tests
the invariant.

**An empty collection has two opposite causes.** Nothing to take, or refusal of entry. Both
returned `[]` without a word, so that an entirely throttled scan looked like a quiet
day — and it was relaunched, which is exactly what must not be done facing a
quota. `job_sources.INCIDENTS` counts the refusals and `main()` prints them; an ATS 404
stays silent, though, because a dead slug is the normal case.

**Return only the lock you took.** `prendre_verrou` is reentrant, `rendre_verrou`
is not. A function that takes then returns it, when its caller held it for the whole
program (`util.garder`), removes it from the caller — and the rest of the work is done unprotected.
`util.tenu(chemin)` answers before taking.

**Writing a memory snapshot overwrites the work of others.** The app kept `applications.json`
in memory and rewrote it IN FULL on every click. A "applied" on one offer therefore erased
the follow-ups that `follow_ups.py` had just noted on others — without a word. One writes
one entry, under lock, on the state re-read inside the lock: this is what
`suivi_io.poser` does. Tested by `test_applications.py`.

**An `after` loop that only catches one specific exception dies at the first other one.**
`_drain` (the app) only saw `queue.Empty`; any other failure came out BEFORE the line that
reschedules the loop. Measured: 1 round instead of 20, and no more table reloads
after a scan. The rescheduling goes into a `finally`. In a `.pyw` there is no
console, so the trace goes nowhere: `root.report_callback_exception` now files it
in `_logs/app_erreurs.log`.

**A promise of undo must designate a file that exists.** The deletion box
said "recoverable via git"; on the day of the check, 424 offers on disk
were in no commit. The deletion now writes a timestamped copy in
`_corbeille/` before removing anything.

**Two paths to the same file are not equal.** `queue_io` only reinjected the
descriptions if the path received equalled `CHEMIN` *as is*: `Path("apply_queue.json")`,
launched from `data/`, returned the 11,710 offers without a description (the real bench saw
25,461 differences, all false), and `sauver` would have rewritten them into the queue. Paths
are now compared resolved (`_est_la_file`).

**A failed read is not an absence.** `suivi.charger` returned `{}` for a missing file
as for a truncated JSON; the transaction then wrote this `{}` plus the
new application, and all the others disappeared. A write now starts
from `_lire`, which raises `SuiviIllisible` and leaves the file as it is (audit of 19/10).

**Two atomic files do not make a transaction.** `sauver` purged the orphan
descriptions then wrote the queue: a failure between the two kept the removed offer in the queue,
without its text. Current order: additions to the annex, queue, then
purge. A failure only leaves orphans (audit of 19/10).

**A snapshot rewritten after network work erases what changed in the meantime.**
`queue_tools.mark_dead` read the queue, checked the links for minutes, then
rewrote its copy without a lock: the collection merged in the meantime was lost. The
network work is done outside the lock, and only its results are applied to the queue re-read in
`queue_io.transaction` (audit of 19/10).

**Every purge consults the tracking, the merge included.** The merge removed the "Scan"
rows whose title failed a modified filter, without looking at the tracking: an
application lost its record. The invariant of AGENTS.md held for explicit
deletions, not for this cleanup (audit of 19/10).

**A pattern spelled one way misses the page written another way.** Portals write
"n’est plus disponible" with a typographic apostrophe (U+2019) and German pages
"verfügbar": a closure pattern with a plain `'` or without the umlaut never matched,
and the offer stayed "open". `availability_audit.texte_ferme` normalises the page
first (ASCII quotes, no accents, single blanks) and every pattern is spelled in that
alphabet. Offers abroad are wanted, so closure banners exist in seven languages
(career-ops audit, 21/10).

**One weak word is not a status.** "Unfortunately we need to reschedule your interview"
was suggested as a rejection, and an acknowledgement promising "next steps" as an
interview. `mail/statuses` splits phrases in two tiers: a strong one is enough, weak
ones need a second one, and a weak interview word does not count in an
acknowledgement (21/10).

**A length floor on words drops whole names.** Company words under three letters were
discarded to skip "de", "of"…: EY, HP and 3M then had no word left and were never
matched. Short names are kept when they are all the name has, and matched as whole
words — never "hp" inside "php" (21/10).

**`urllib.robotparser` trusts what it is given.** A robots.txt starting with a UTF-8
byte-order mark glues the mark to the first `User-agent` line, the parser drops that
group, and its `Disallow` lines are ignored (measured on Python 3.14). And
`RobotFileParser.read()` calls `urlopen` without a timeout. `scrape_jobs` fetches the
file through `get_borne` and strips the mark before `parse()` (21/10).

**A page drawn by JavaScript says nothing.** Workday and Ashby send the same empty
shell, HTTP 200, for an open offer and a withdrawn one: the availability check found
304 Workday offers "OK" and not one closed, while their API said half were withdrawn
(10 of 20 sampled, each confirmed missing from the employer's job list). Ask the ATS's
API (`ats_liveness`); on Workday a withdrawn offer is a 403 whose JSON says
`errorCode: "S22"`, any other 403 proves nothing (21/10).

**A save from a form must start from the entry on disk, not from the form.** The card's
« Enregistrer » built a new entry from its three fields (status, date, note) and wrote it
whole: the proof of sending and the email the status cited, not on the form, were
erased at every save (found 22/10, fixed in 3.15). Same trap with a shallow copy: the
status history is a list, and `dict(entry)` shares it with the copy Ctrl+Z keeps —
appending to it rewrote the undo too. `historiser` builds a new list.

**A Treeview stretches only its stretchable columns, and only on resize.** The job title
had `stretch`, the company did not: at start-up the company stayed at its minimum width
and was cut, whatever the share computed for it, because that share was only applied
after a change of columns. The share is now applied on every `<Configure>` of the table,
unless the user has dragged a column edge (22/10).

**A junior test on the whole text makes every posting junior.** `experience_years`
returned 0 as soon as the text said « stage », « alternance » or « internship »
anywhere — « 2 années d'expérience minimum (stages et alternance compris) », an
« INTERNSHIP » footer tag. Seven of twenty rejected offers kept fit 10 that way. The test
reads the title; the requirement is read in the text, ranges by their lower bound, and
« years of » alone is no longer a context (« 15 years of working together ») (3.16, 22/10).


**`DETACHED_PROCESS` makes Windows PowerShell run nothing.** « Désinstaller JobHunter »,
« Effacer mes données » and the installer copy's silent update started a hidden
`powershell -Command <script>` with `CREATE_NO_WINDOW | DETACHED_PROCESS`: PowerShell 5.1
started, exited with code 0 and ran nothing — the window closed and nothing happened, from
3.82 to 3.84 (the user, 2026-11-06). `CREATE_NO_WINDOW` alone is enough: the child still
outlives the app. The CI ran the scripts with `subprocess.run`, without those flags, and
saw nothing: test a launcher by launching through it (`setup_update.apres_fermeture`, a
marker file written by a real script) (3.84.1).

**A one-page fallback must degrade step by step, not all at once.** `cv_une_page` went
from "all facts" straight to "no fact" once the lightenings were spent: on 12/12/2026 a
posting that called for five validated facts got the generic CV, on exactly the offers that
matched best (0 of 5 lines kept, two real offers out of ten tried). It now drops the facts one
by one, lowest `priorite` first, before the generic CV (`essais_une_page`). Two `ajoute_apres`
on one anchor also came out upside down (each goes right under the anchor): they are now
applied least important first.

**A big weekly block never reaches the end of LinkedIn.** The guest API takes ~70-100
checks in a row, then answers 429 for longer than a 15-minute pause: on 12/12/2026 the
weekly check stopped at 105 of 6,856 LinkedIn offers, and the next week would have
started again from the same best offers. A small daily batch, stopped at the first
429, goes further over a week than one big block; the offers about to get a CV are
checked right before (`generate_docs` → `garder_ouvertes`).

**A test that stands in for `subprocess.run` launches the real thing once the code moves
to `Popen`.** On 15/12/2026, `tous_les_profils` went from `run` to `Popen` (to stop its
child cleanly); `test_pipeline_de_chaque_profil` still replaced `run`, so the suite
started a real daily pipeline that collected from the web for 80 minutes, in the test's
temporary root. The test now replaces `Popen` and sets `run` to `None`, so a leftover
call fails at once.

**A step cut by its timer starts again from zero the next day.** Step 5a redoes every
CV when `CV/Facts.json` changes, and notes the change only once it has finished. From 13
to 16/12/2026 it never finished: the CVs that overflow one page were retried one by one,
a LibreOffice start per CV and per attempt (3.2 s each, ~700 CVs), so the 60-minute timer
cut it every morning and the next run redid the 1372 CVs. Any work over many documents
goes through `rendering.to_pdf_lot`, which converts in batches on several instances at once.

**LibreOffice on its default profile can be taken by another instance.** On 16/12/2026,
every PDF of step 5 waited its full 90 s (30 folders, cut at 90 min), while the same call
run by hand later took 1 s; the instance that held the default profile was not found.
Every conversion now runs on a private profile: `to_pdf` one per process, `to_pdf_lot`
one per instance.

**A detail call per posting costs more than the whole list, and most of it fed nothing.**
SmartRecruiters gives title and URL in its list, the text through one call per posting,
made one at a time 0.4 s apart. On 16/12/2026, 834 such calls (54 accounts in one chain)
made 13 of the 16 minutes of the ATS pass; 690 were for postings the merge then dropped
(removed by the sort, set aside by hand) or already had with their text. `_detail_utile`
now asks the merge's memory first, in the merge's own order. Workday, which waits on its
own rhythm, also runs beside the ATS instead of after them: other hosts, so no host is
asked more often.

**A 429 is not always a rate limit: read the headers.** On 16/12/2026 every Workday host
answered 429 with `cf-mitigated: challenge` and an HTML page: Cloudflare's anti-bot
challenge, a refusal. Read as a rate limit, it was waited out 15 to 60 minutes at a
time and asked again: a manual availability check slept 2 h 20 (11 s of CPU) for 1
answer out of 15, the collection spent 9 min on Workday for nothing, and 1,420 Workday
offers stayed « due at once » forever. `workday.est_refus` now closes Workday for the
process at the first challenge, `_workday_refus.json` keeps it closed for
`collecte.attente_refus_jours`, and the availability check only takes the Workday
offers at `scoring.seuil_bonnes` or more (267 of 1,420 that day).

**A 403 is not always a refusal: read the body.** From 01/12/2026 the V.I.E API answered
403 with an HTML page « Web App - Unavailable »: Business France had switched off the
old Azure host and moved the API to `api-mon-vie-via.businessfrance.fr`, named in the
site's public config next to the key. Read as a refusal, it stopped the detail step for
30 days, and the search logged « nothing to take »: about 45 V.I.E per fortnight until
November, 6 in December, for the user's main target. `sources.vie._vie_conf` now reads
the address in the config like the key, and a non-200 answer is an incident.

**A bonus the triage does not read moves nothing.** `classement.bonus_contrat` raised
V.I.E offers in the table and the notifications, but the daily triage sorted and kept
offers on the bare fit (8 or more): a V.I.E in finance scored 6, the offers the user
applies to most, never showed there. The triage and the folders follow
`ranking.niveau` (integer fit plus bonuses) and `ranking.rang` (2026-12-22).

**A careers site that answers may still bring nothing.** On 23/12/2026 the TalentBrew
reader got 15 offers a word from L'Oréal, IKEA and FDJ United, all with an empty title:
each employer has its own theme around the same link, and `fetch_autre` drops what has no
title, without an incident. A new feed is only « checked » when its titles, places and
links have been looked at, not when its count is above zero. A guessed feed address can
also point to nothing for good: only follow one that returned offers.

**A group's own search can hold more than its recruiting tool.** The Oracle account of
BPCE listed 11 offers for « ESG », the search of recrutement.bpce.fr 65: the regional
banks and the asset managers use another tool behind the same site. Compare the two
totals before choosing the reader. And read the site's robots.txt: BNP Paribas closes
`?q=` and leaves the pages of its list open, so `group_sites.bnpparibas` reads the newest
pages and never the search.
