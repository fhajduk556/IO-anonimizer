Most of the spec in scope works when tested against the running server. The main problems are:

- **File removal:** there's no way to take a file back out of a job, which can block the job forever.
- **HTTP 500s:** malformed requests to two endpoints crash with a server error.
- **Negative setting accepted:** the admin settings accept a negative mask-hold time.
- **Failed render can't be retried:** a file whose render failed can be edited but never approved again.
- **Unreadable error text:** the editor sees raw English GPU stack traces.
- **Missing sub-feature:** automatic tracking of manual masks is not implemented.
- **Hard-coded text:** about 25 interface strings aren't in the translation file.

**How it was tested.** Every front-end request URL matches a real backend route, and no translation keys are missing. I ran one full job with three files: an MP4 carrying a title, GPS, device model, an extra audio track, an extra video track and subtitles; a MOV with PCM audio; and an MP3 with ID3 tags and cover art. Five more short uploads covered rejection: a 640×480 clip, a text file renamed to `.mp4`, an MPEG-4-codec clip, a 4096×2160 clip and a 31-minute clip. Several other validation jobs were created without starting analysis and then deleted.

**Things that affected the environment.**
- **GPU outage:** my first two job attempts failed. The server's GPU was in a broken state (CUDA error 999), so every analysis failed within seconds. Someone else then restarted the server and the job ran normally.
- **Setting I changed:** one of my tests accidentally set `hold_s = -5` in the live admin settings. I restored it to 1.0 straight away; both changes appear in the audit log as `settings.changed`.

## 1) Requirements

| ID | Status | Evidence | Defect |
|---|---|---|---|
| WF-09 | PARTIAL | `newjob.js:20-26` (drag & drop and "Dodaj pliki"), `:122-160` (chunked upload with retry). Test: stale offset gives 409 with `received_bytes`; a status query then continuing the upload works; a non-1 MiB chunk gives 400 | "Usuń z listy" (`newjob.js:91-94`) only removes the file in the browser. There is no endpoint to delete a file (`DELETE /api/media/{id}` returns 405). After a page reload an unfinished upload can't be resumed |
| WF-10 | OK (minor) | `media.py:68-123`. Test: fake `.mp4`, MKV renamed `.mp4`, `.mkv`, 640×480, MPEG-4, 4096×2160, 31 min, >20 GiB and MP4 renamed `.mp3` all rejected with a Polish reason; good files in the same job accepted; H.265 accepted | Exactly 20 GiB is accepted (`job_routes.py:154`, spec 7.3 says < 21 474 836 480). MP4/MOV brand and audio codec are not checked |
| WF-11 | PARTIAL | `newjob.js:11,29-58`. Test: nothing selected gives 400; MP3-only job with FACE/TXT only gives 400 | `{"txt":"x"}` gives **500** (`job_routes.py:83-86`). The retention preview is hard-coded to 24 h until the first file is added (`newjob.js:13`) |
| WF-12 | OK | Observed all statuses: przesłane, w kolejce, analiza, do przeglądu, renderowanie, gotowe, błąd, wygasłe. Progress % and ETA shown; list refreshes every 2 s (`jobs.js:36-39,76`) | — |
| WF-13 | PARTIAL | Each file is isolated (`worker.py:131-139`): during the GPU fault each file failed on its own and the worker kept going. Interrupted analysis/render is re-queued on restart (`worker.py:86-92`), checked in code only | The editor sees raw English CUDA traces (`worker.py:133`). Files stuck in `walidacja` are not recovered after a restart, which blocks the job start. A failed file can't be retried. A broken GPU context fails every job until the server restarts |
| WF-14 | OK | ffprobe with counted frames: MP4 250 = 250, MOV 200 = 200, H.264, 1280×720, same container (isom / qt). Audio AAC 48 kHz ~191 kb/s; MP3 192 kb/s CBR | Stereo becomes mono (consistent with 7.1). Encoder tag "Lavc h264_nvenc" left in the stream |
| WF-15 | OK | Output has exactly 1 video + 1 audio stream (MP3: 1 audio). Format tags are empty; no GPS, model, title, artist, ID3 or cover; a byte search of the output finds none of the planted values | MP3 keeps the "LAME/Lavf" tool tag (no personal data) |
| WF-16 | OK | Before approval: download, ranged download and ZIP give 403; anonymous request 401; admin 403. After editing an approved plan again, download gives 403 | — |
| WF-17 | OK | ZIP returned 200 with 3 files whose sizes equal the individual downloads | ZIP is written decrypted to the work directory before sending (`job_routes.py:462-478`) |
| WF-28 | OK | Peak at 1000 Hz, 100 % of energy at 1 kHz, RMS −23 dB (sine at −20 dBFS). Tone present 10–90 ms before and after the word; absent 130–250 ms away | — |
| WF-33 | OK | Proxy player, mask overlay, timeline, transcript with muted and low-confidence words (`review.js:47-120,190-205,308-348`); autosave 700 ms (`:395-420`); plan stored on the server | — |
| WF-34 | OK | Confirmation dialog (`review.js:216-222`). The audit log recorded `review.unmasked` for T-001-f. Output: the unmasked face is not black (mean pixel difference 2.2); a masked face nearby is 100 % black | The API also lets a client delete an automatic track completely; it is logged only as `track_removed` (`job_routes.py:357-359`) |
| WF-35 | OK | Manual 2-keyframe mask over 1.0–3.0 s: black at 1.0, 1.5 (interpolated), 2.0 and 2.6 s; not black after 3.0 s | — |
| WF-36 | PARTIAL | Keyframe edit works (`review.js:164-171`) | Automatic tracking of a manual mask is **missing**: `track_auto` is stored (`job_routes.py:307`) but nothing sets it or uses it |
| WF-37 | OK | Word click (`review.js:276-283`), time-range mute (`:332-341`). Output: added word and range give the tone; the restored word "Jan" has no tone | Muting a range only works via time inputs, not by selecting text |
| WF-38 | OK | `plan.py:79-98` covers uncertain faces, uncertain mutes, foreign language, low-confidence speech and reporter voice; "Przejdź" jumps (`review.js:242`) | — |
| WF-39 | PARTIAL | Approve gives 409 "Nierozwiązane pozycje do przeglądu: 31", then succeeds with confirmation; approving twice gives 409; render works from the plan applied to the original | Approve button isn't re-enabled after re-editing (`review.js:476`). A file in `błąd` can't be approved again (`job_routes.py:341` vs `:381`). Approval goes ahead even if the final save failed (`review.js:433-436`) |
| WF-58 | OK | Checkboxes "Dla pliku" / "Globalne" (`stats.js:21-25`) | — |
| WF-59 | OK | Each statistics row matches the plan: muted 6, faces 35, text 51, voices 1; RTF = 43.54/10 = 4.354; average FPS = analysed frames / analysis time; input and output sizes match the bytes; frames 250 | A range mute counts as a "word" (`plan.py:103`); 6 versus 5 real words |
| WF-60 | PARTIAL | Default 30 days. API sums equal the database exactly (8 files, 11 sessions). Rows are kept after expiry (4 rows) and after deleting the job (19 → 19) | RTF mean/median use files only (`stats_routes.py:46`); the spec says jobs and sessions (median would be 1.0 instead of 2.73). Averages divide by files + sessions together |
| WF-61 | PARTIAL | CSV exports for both scopes return 200 with UTF-8 BOM | English column names (`stats_routes.py:75`); global CSV has no averages; `days=-5` is accepted |
| WF-63 | PARTIAL | Thresholds are used in `analysis.py:100-102,167,177,180,283` and `renderer.py:68-72`; categories in `pii.py:455` | `hold_s=-5` accepted, `margin_face="abc"` and `pii_categories="x"` give **500** (`admin_routes.py:116-125`, `db.py:274`). No check that the review threshold is ≤ the mask threshold. A face review threshold below 0.25 has no effect (`vision.py:83`) |
| WF-64 | PARTIAL | All translation keys exist | Hard-coded strings in `review.js` 182, 331, 337, 343, 382; `newjob.js` 114-115; `stats.js` 36-38, 56; `admin.js` 132, 145, 157-158, 175, 188-192; `live.js` 120; `recovery.js` 33. Backend stage names and messages sit in Python code; CSV headers are English; the play button has no label |
| WF-65 | PARTIAL | Editor `review.js:426`; download toast `jobs.js:46` | No disclaimer on the ZIP download (`jobs.js:65`) |

## 2) Bugs, by priority

1. **High – no way to remove a file from a job.** "Usuń z listy" is browser-only. A file removed after upload is still processed. One removed during upload stays "przesyłanie" on the server, and every start then returns 400 (confirmed). **Fix:** add `DELETE /api/media/{mid}` (allowed before `queued_at`; deletes the encrypted file and the row) and call it from `newjob.js:93`.
2. **High – a failed render is a dead end** (`job_routes.py:341,381`). Plan edits are allowed in `błąd`, but approval requires `do przeglądu`. **Fix:** in `put_plan`, when the status is `błąd` and a plan exists, set the status back to `do przeglądu`, or allow approval from `błąd`. Also re-enable the approve button in `review.js` `save()`.
3. **High – unreadable errors and GPU wedge** (`worker.py:131-139`). **Fix:** map exceptions to Polish messages (e.g. "Błąd GPU – spróbuj ponownie"), log the trace only, and add a "Ponów" endpoint that resets the file to `w kolejce`. On CUDA error 999 the worker should rebuild its model sessions or exit so it gets restarted.
4. **Medium – HTTP 500 on malformed input.**
   - Plan saves (`job_routes.py:293,347`) crash on a missing `plan`, a keyframe without a box, or a non-numeric box. **Fix:** a Pydantic model for the plan, or wrap `_sanitize` and return 400.
   - Job config (`job_routes.py:83-86`) crashes when `txt` or `voice` isn't an object. **Fix:** treat non-dict values as `{}`.
   - Admin settings (`db.py:274`, `admin_routes.py:116-125`) crash on non-numeric values and accept bad ranges. **Fix:** validate types and ranges: margins 0–1, `hold_s` 0–5, every `*_conf_review` ≤ the matching `*_conf_mask`; return 400.
5. **Medium – approval can render an unsaved plan** (`review.js:433-436`). If the final save fails (409 or network), it approves anyway. **Fix:** have `save()` report failure and stop `approve()` when it does.
6. **Medium – uploads stuck in validation after a restart** (`worker.py:86-92`). **Fix:** in `recover()`, restart `_validate_upload` for files in `walidacja` (or mark them `odrzucony` with a reason).
7. **Medium – automatic tracking of manual masks (WF-36) is missing.** **Fix:** a checkbox in the review view that sets `track_auto`, plus a worker step that runs the tracker forward from the manual mask's keyframe and saves the resulting keyframes.
8. **Medium – interface language (WF-64).** Move the listed literals into `pl.json`. Translate stage codes in the UI (e.g. `t('stage.'+f.stage)`). Use Polish CSV headers (`stats_routes.py:70,75`). Add an `aria-label` to the play button (`review.js:54`).
9. **Low – statistics details.**
   - RTF median and mean should include sessions (`stats_routes.py:46`).
   - Count only word-level mutes as words (`plan.py:103`, where `w` is not None) or document the choice.
   - Add averages to the global CSV.
   - Clamp `days` in `export_csv`.
   - Number labels per kind (`worker.py:330`).
10. **Low – smaller items.**
    - Reject exactly 20 GiB (`job_routes.py:154`, use `>=`).
    - The retention preview should come from the server before the job exists (`newjob.js:13`).
    - Add the disclaimer to the ZIP download (`jobs.js:65`).
    - `admin.js:192` shows a hard-coded "Retencja domyślna: 24 h".
    - Stream the ZIP instead of writing decrypted files to disk (`job_routes.py:462-478`).
    - Drop the encoder tags with `-metadata:s encoder=` and `-write_xing 0` in the renderer.

I kept the test scripts in `tools/` as a regression suite; the generated media, session cookies and state file under `testdata/audit/` are deleted. `audit_files_mkmedia.py` recreates the media, then run the scripts in order:
- `audit_files_validate.py` – validation and upload tests on throwaway jobs it deletes.
- `audit_files_process1.py` – uploads the three files and runs analysis.
- `audit_files_process2.py` – review edits, approval, render and download.
- `audit_files_verify.py` – ffprobe, pixel and audio checks on the outputs.
- `audit_files_stats.py` – audit log, statistics vs a read-only database read, CSV, then deletes the test job.

`audit_files_static.py` (translation keys, hard-coded strings, front-end URLs vs routes) and `audit_files_common.py` (shared client) round out the set. All my test jobs, including the two that failed during the GPU outage, are deleted.
