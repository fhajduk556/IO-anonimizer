I found several serious defects. The most important one: in both file and live mode, a stranger who appears where the reporter was, within the 1 s hold window (a typical camera cut to an interviewee), inherits the reporter's track and stays completely unmasked. In my test, 290 of 290 stranger frames were unmasked. In live mode I found one path that shows a partly unmasked face: under detector overload, masks lag behind moving faces. There is a second latent leak path, but the 3 s watchdog covers it at the default 10 s delay.

**How I tested.**
- Code review of every engine module plus the live routes.
- A real plan fetched through the API: test720, rendered job `c8f7229d`.
- Detector sweeps on the GPU: face sizes and occlusion, synthetic EU plates, text heights.
- A CPU simulation of `analyze_video` with mocked detectors.
- A harness that drives the real `LiveSessionRunner` threads with fake input, detector and encoder, and counts output frames where the "face" is visible.
- PII, beep and voice-parameter checks, and a probe of the RTSP output login.
- I did not start a live session and did not restart the server.
- `worker.py`, `main.py`, `gpu.py` and `media.py` were edited by someone else during the audit. I re-checked the parts I cite, but line numbers in those four files may move again.

## 1. Requirement table

| ID | Status | Evidence | Defect |
|---|---|---|---|
| WF-18 | PARTIAL | `config.py:68` (faces every 2nd frame, tracker in between). Sweep: full face 32 px scored 0.68 and 28 px scored 0.28 (masked and flagged). 1080p 32 px scored 0.43. | Occluded faces (eyes covered or lower half covered) were not detected at 40 px or below. A half-hidden face (profile stand-in) was not detected even at 120 px. At 40 px the mask covered only 86% of the face, below the 90% pass rule. |
| WF-19 | **MISSING in practice** | `vision.py:356-371` has no score cut. The model's built-in cutoff is ≤0.001. The tracker uses 0.25 to keep a detection and 0.50 to mask without review (`config.py:110-111`). | A realistic synthetic EU plate scored 0.002–0.17 at widths 40–250 px, so it is always dropped. The test720 "WA 12345" scored 0.049 and got no TABLICA track. It was masked only as TEKST-xx, so with plates enabled but "other text" disabled it would stay visible. 720p frames are never tiled (`vision.py:376`), so a 40 px plate becomes about 20 px at the model input. |
| WF-20 | OK | Sweep: text 8–40 px detected at 0.97–1.0, whole line covered (96–100% with margin). test720: the "Jan Kowalski – tel…" line is fully masked. | — |
| WF-21 | PARTIAL | Back-fill to the first visible frame works (`analysis.py:66-68`, live `live.py:313-318`; simulation: 0 missed frames for faces and text). | At 29.97 and 59.94 fps the hold is 0 of 30 (or 0 of 60) frames, and a 1 s gap leaves 29–60 frames unmasked (bug #2). In live mode, masks between detections do not move with the object (bug #4). |
| WF-22 | OK | Black fill (`renderer.py:78`, `live.py:341`). Margin is applied on each side (`plan.py:71-76`). Smoothing is a 3-frame average that never shrinks the box (`analysis.py:46-58`). | Live mode has no smoothing (minor). |
| WF-23 | PARTIAL | `plan.py:31-41`, labels drawn at `renderer.py:80`. | After review edits, faces are renumbered (OSOBA-01 becomes OSOBA-02 and so on). A face switched from reporter to masked keeps the pseudonym "REPORTER", which is then printed on its mask (bug #9). |
| WF-24 | **PARTIAL (severe)** | Thresholds 0.50 / 0.35, uncertain matches masked and flagged (`analysis.py:172-182`). test720: Lena recognised at similarity 0.92–0.93. | A stranger inherits the reporter state after a track ID switch (bug #1). A short track with only 1–2 embeddings becomes reporter on a single sample of 0.5 or more. |
| WF-25 | OK | Language detected per chunk (`analysis.py:253-269`). test720: 44 Polish and 25 English words, all with timestamps. | Chunks shorter than 2.5 s inherit the previous language. |
| WF-26 | OK | sherpa-onnx (`diarization.py`). test720: 2 speakers, 8 turns. | — |
| WF-27 | OK (minor gaps) | Rules plus spaCy (`pii.py`). 14 of 16 synthetic cases passed, including the spoken plate "K R jeden…" and "ka er…". In test720 all 23 PII words were muted. | "Floriańskiej 3": the house number is not muted. ID card series letters "A B C" are not muted. |
| WF-28 | OK | Measured 1000 Hz at −20.0 dBFS, 100 ms margins, correlation with the original −0.005 (`voice.py:82-101`). Beeps are applied after voice modification. | — |
| WF-29 | PARTIAL | File mode: random parameters per job and per speaker (\|pitch\| 3–6 semitones, formant 0.85–1.20) stored in the plan. | Live mode uses one parameter set for every speaker (`live.py:88`). At every boundary between speaker regions, about 15 ms of original voice is blended in (correlation with the original 0.76–0.90; `voice.py:74-77`). Intelligibility (NF-10) was not measured. |
| WF-30 | PARTIAL | `analysis.py:308-318`; MP3 has no face tracks, so only the editor can choose. | Overlapping reporter-presence intervals are not merged, so overlap is double-counted and the score can exceed 1. Presence spans first to last keyframe. In test720 the reporter is always on screen, so the choice was effectively arbitrary (S1). The proposed speaker is set as reporter (unmodified) before the editor confirms (`worker.py:306-310`). |
| WF-31 | PARTIAL | Foreign language flagged only if a chunk is 2.5 s or longer and its dominant language has probability ≥0.5 (`analysis.py:258-263`). Words with confidence <0.5 are flagged. Voice is still modified (`voice.py:114`). | A German phrase inside a longer same-speaker chunk (merged up to 28 s) is not flagged. Live mode has no flag at all. |
| WF-32 | PARTIAL | `renderer.py:137-179` | Only faces are re-checked, sampled at 1 frame/s. Plates and text are not re-checked. The muted-word re-check always runs ASR in Polish, because mute entries have no `lang` field (`pii.py:467-470` vs `renderer.py:175`). |
| WF-40 | OK | `live_routes.py:117-160`: credentials URL-encoded, one session at a time (409), 30 min cap (`live.py:585`). | — |
| WF-41 | PARTIAL | PyAV decodes H.264/H.265. RTSP output login confirmed: 401 without credentials, 404 with the read user and no session. | The shipped default passwords work. The passwords are hard-coded in `deploy/mediamtx.yml:16-27` and repeated as defaults in `config.py:80-83` and `docker-compose.yml`. Plain RTSP, no RTSPS. `main.py:83-85` assumes any process on port 8554 is the configured MediaMTX. |
| WF-42 | OK | `status()` reports latency, fps, GPU (NVML), masks and alarms. | The preview is the analysed frame, not the delayed output (`live.py:329`). |
| WF-43 | OK | Harness: first black frame queued 31 ms after the click. | The encoder queue (up to 3 s) is not flushed on blackout. |
| WF-44 | **PARTIAL** | Harness: a transient detector exception kills the video thread. Fail-closed starts after 3 s and stays on to the end of the session (0 resumes). | No thread restart, so no auto-resume (bug #5). Audio processing lag is not monitored (bug #7). NF-22 / T-23 require blackout within 1 s, but the watchdog waits 3 s (`live.py:538`). Losing the source ends the session instead of resuming. |
| WF-45 | PARTIAL | `live.py:151-163`, 1.5 s chunks compared against the voice profile at cosine ≥0.5 (`live.py:427-439`). | The profile is built from the last 4 s of *input*. If the editor is listening to the output, which runs about 10 s behind, they capture the wrong speaker. |
| WF-46 | OK | `live.py:143-149, 342-344`; applied at output time. | — |
| WF-47 | OK | anon.mp4 recorded via tee, original saved in 60 s segments, encrypted in `_finalize`. | Originals are only stored if anon.mp4 exists (`live_routes.py:76`). Plaintext segments sit in the work dir during the session. |
| WF-48 | OK | `live_routes.py:61-114`: stream closed, statistics row saved. | — |
| NF-01 | PARTIAL / unverified | See WF-18. | Occluded and small faces missed; 40 px coverage 86%. |
| NF-02 | **FAIL (likely)** | See WF-19. | — |
| NF-03 | OK on synthetic data | See WF-20. | — |
| NF-04 / NF-10 | Not measured | The test720 transcript looks near-perfect. | — |
| NF-05 | PARTIAL | File mode: 23 of 23 PII words muted. | Live mode: the first half of a number spoken across a window boundary is not muted (bug #6). |
| NF-06 | Not assessable | 51 face tracks in test720, mostly crowd faces in the Messi photo. | — |
| NF-07 | PARTIAL | — | Bug #1 breaks the ≤0.5% false-accept target in cut scenarios. |
| NF-08 | OK | Opaque black fill everywhere, no blur. | — |
| NF-09 | Not measured | Parameters within spec. | One parameter set per live session. |
| NF-11 | Not measured | Laptop throttled. | — |
| NF-12 | OK by design | Delay = 5 + 3 + 2 = 10 s, plus the encoder. | Audio leads video by about 0.6 s (bug #8). |

## 2. Bugs by priority

1. **CRITICAL – a stranger can take over the reporter track and stay unmasked.**
   - **Where:** `tracking.py:106` matches on centre distance below 0.6 even with no box overlap, and keeps tracks alive for 1 s. File mode samples at most 15 embeddings, all taken early in the track (`analysis.py:144`), and one decision applies to the whole track (`analysis.py:176-179`). Live mode stops sampling after 9 embeddings (`live.py:295`), so `reporter_ids` is never re-evaluated after that.
   - **Reproduced:** in `audit_eng_tracking.py` scenario C, a reporter leaves and a stranger appears 0.4 s later at the same spot. The stranger is masked in 0 of 290 frames.
   - **Fix:** keep sampling embeddings at a regular interval for the whole track (for example every N frames) and split the track or drop the reporter state when similarity falls below the review threshold. Decide per stretch of the track, not per track. Treat an appearance change as a new track. Require at least 3 samples before accepting a face as the reporter.

2. **HIGH – mask hold and gap filling vanish at 29.97 and 59.94 fps.**
   - **Where:** `analysis.py:96` sets `hold = round(1.0 * 29.97) = 30` frames, which is 1.001 s. `plan.py:65` then rejects any gap longer than `hold_s + 1e-6`. As a result the whole hold segment and every gap of about 1 s return no box, including the final real detection frame.
   - **Reproduced:** 0 of 30 hold frames masked; 29–60 unmasked frames inside a 1 s gap.
   - **Fix:** in `box_at`, allow a gap up to `hold_s + 1.5/fps`, or compute hold as `floor(hold_s * fps)`. Better still, compare frame counts instead of rounded seconds.

3. **HIGH – plates are effectively never detected (WF-19, NF-02).**
   - **Where:** model scores on plausible plates are 0.17 or below, while the tracker discards anything under 0.25. 720p frames are not tiled (`vision.py:376`).
   - **Fix:** validate the model on real plate footage (the ZT-W test set). Calibrate a plate-specific review threshold. Tile or upscale 720p frames. As a fallback when plates are on, use text detections with plate-like shape and a plate regex to create TABLICA tracks. Most importantly, never let "plates on, other text off" leave a plate visible.

4. **HIGH – live masks don't move between detections, and the gap gets worse under load.**
   - **Where:** `live.py:310` uses `track.kf.box`, but `predict()` only runs inside `update()` on detection frames. The mask stays at the last detection position. Under overload the detection interval grows to as much as 16 frames (`live.py:281`).
   - **Reproduced:** with a 120 ms detector, 63 leaked frames at 20 px/frame and 56 leaked frames at 8 px/frame. At the normal interval of 2 frames, 0 leaks up to 16 px/frame.
   - **Fix:** extrapolate per frame using the Kalman velocity (`x[:4] + x[4:] * (i - last_frame)`), widen the margin in proportion to speed × frames since the last detection, and cap the interval for faces at 3 (WF-18 requires k ≤ 3).

5. **HIGH – a module crash kills its thread and the stream never resumes (WF-44).**
   - **Where:** `_guard` (`live.py:120-130`) only raises an alarm for the video and audio threads. Unguarded calls that can kill the video thread: `fe.embed` (`live.py:296`, unlike the try/except at `analysis.py:145`) and `futs[typ].result()` (`live.py:290`).
   - **Reproduced:** fail-closed stays on until the session ends.
   - **Fix:** wrap each frame's processing in try/except (leave the frame black and count the error), and have `_guard` restart the video and audio workers with backoff. Lower the video heartbeat threshold to 1 s or less to meet NF-22.
   - **Latent leak:** frames between detections are marked done before the back-fill from the next detection frame has run (`live.py:319-326`). In the harness with a 2 s delay, this leaked one frame with the face fully visible. At the default 10 s delay the 3 s watchdog hides it. Fix: mark frames done only after the next detection frame has been processed.

6. **HIGH – live PII split across a 5 s window is half unmuted (NF-05).**
   - **Where:** `live.py:370-425` processes each window with 1 s of past context only. The previous window's output is already final.
   - **Reproduced:** "telefonu to sześćset dwanaście trzysta czterdzieści | pięć…": window N mutes nothing, and window N+1 mutes the first half only inside its context, which is then thrown away (`out[pre:]`).
   - **Fix:** use look-ahead. Process window N together with the first second or two of N+1 before releasing it (the 10 s delay leaves room), or hold back the last numeric/name run at the end of a window until the next window has been processed.

7. **MEDIUM – live audio backlog is unbounded and invisible.**
   - **Where:** `self.next_window = we` (`live.py:385`) never skips ahead, and the audio heartbeat (`live.py:372`) only shows the thread is alive. If ASR is slower than real time (throttled GPU, or file ASR holding the shared lock at `asr.py:50,64`), the output is silent forever with no fail-closed alarm and no recovery.
   - **Fix:** measure the age of the window being processed. Past the threshold, trigger fail-closed and jump to the newest window. Give the live session its own ASR instance, or pause file ASR while live is running (rule 7.9, NF-14). Today the only yield is a 10 ms sleep per frame in `analysis.py:134-135`.

8. **MEDIUM – audio leads video by about 0.6 s in live.**
   - **Where:** `vstream.thread_type = "AUTO"` (`live.py:174`) gives 17 frames of decoder delay on this 16-core machine (measured 680 ms vs 80 ms with slice threading). Video is timestamped when it leaves the decoder (`live.py:191`) but audio at arrival (`live.py:211`). Audio clock drift is only corrected beyond 0.3 s (`live.py:575`). `audio_raw` concatenation also copies the 60 s buffer for every audio frame while holding the lock (`live.py:212-217`).
   - **Fix:** schedule both streams from their presentation timestamps, not wall-clock arrival. Use slice threading (or account for the decoder delay). Replace the concatenation with a ring buffer.

9. **MEDIUM – pseudonym problems after review edits.**
   - **Where:** `plan.py:37` skips "REPORTER" because it doesn't match the prefixes, and the function renumbers all auto tracks on every save (called from `job_routes.py:334`).
   - **Fix:** assign pseudonyms once at analysis and store them. When a track leaves the reporter state, give it a fresh OSOBA-nn.

10. **MEDIUM – WF-32 verification is incomplete.** Run the plate and text detectors on the output as well, sample more often than 1 frame/s around masked tracks, and add `lang` to mute entries (`pii.py:467-470`).

11. **MEDIUM – WF-30 overlap is double-counted.** At `analysis.py:315`, merge the presence intervals before computing overlap, use the actual detection times instead of the first-to-last span, and leave a speaker as "other" until the editor confirms.

12. **MEDIUM – RTSP output hardening.** Remove the hard-coded passwords from `deploy/mediamtx.yml`, generate both config files from secrets, and refuse to start with the default passwords. Have `start_mediamtx` verify that the server on port 8554 actually requires the configured login. Consider RTSPS.

13. **LOW**
    - Unlocked `self.analysis_q[0]` at `live.py:535` (check, then index from another thread). I could not reproduce an error in 3 million iterations, but it should be read under `self.lock`.
    - `status()` iterates `manual_masks.items()` while the API thread may be changing it (`live.py:676`).
    - 15 ms of original voice in each crossfade (`voice.py:74-77`); fade between modified segments instead.
    - The encoder queue is not flushed on blackout.
    - `_finalize` drops the original recording when anon.mp4 is missing.

**Kept as regression tests** in `tools/`, each runnable on its own:
- `audit_eng_tracking.py`: bugs #1 and #2, CPU only.
- `audit_eng_live.py`: live leak, crash and blackout harness for bugs #4 and #5; scenarios `base`, `crash`, `slow[:speed]`, `blackout`, `embcrash`, `race`.
- `audit_eng_pii_audio.py`: 7.8 categories, bug #6, beep and voice-parameter checks.
- `audit_eng_vision.py` and `audit_eng_plate_real.py`: GPU sweeps for faces, plates and text.

All other scratch scripts and media are deleted, including the decrypted plan that contained PII.

I'm putting together the final report now: a compact table first, then the prioritized bugs, kept precise and easy to read. I also need to note that worker.py, main.py, gpu.py, and media.py were changed by someone else during the audit, so their line numbers may be out of date.


