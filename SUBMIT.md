# Zyrelyx submission state (updated 2026-12-25, V2)

Submitted on Devpost: https://devpost.com/software/nightshift-h7zmtj

- Video demo (V2, live screen recording of the deployed case room, 2:05, 1080p): https://youtu.be/UL7ofiT7zfI
- Try it out: https://kim006z.github.io/nightshift/
- Source: https://github.com/kim006z/nightshift
- Built with: Python, Gemini API, SQLite, GitHub Actions
- Image gallery: screenshots/01-case-room.png, 02-silence.png, 03-escalate.png
- Project story: docs/submission_v2.md (the earlier text in submission.md is kept for history)
- What changed in V2: case room fixes (finding notes, handover lines, action class labels, empty-plan wording, sticky case list on tall screens), new 1080p live demo video, new first-person story and 3-step review notes in docs/submission_v2_review.md.

## Facts to keep straight

- 8 incidents, 8/8 correct action classes (2 of them are "do nothing"; alert-004 accepts restart or rollback).
- Average 7,777 tokens and 23.8 s per case, 7.6 model calls, free-tier Gemini.
- 4 human approvals across the 8 cases; no destructive action ran unapproved.
- 32 tests without a key, CI green, 160 trace events in the case room.
