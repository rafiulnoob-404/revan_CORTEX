---
name: udvash-dagano-boi
description: Download Dagano Boi (দাগানো বই) PDFs from Udvash-Unmesh Online portal (online.udvash-unmesh.com) for any subject/chapter/author/edition. Load when user asks to login to Udvash, open Organized Content, or download dagano boi / notes PDFs.
---

# Udvash Dagano Boi Downloader

Site: https://online.udvash-unmesh.com/ — login with student's ID (tel) + password.
Use browser tools (browser_navigate / browser_extract / searchcontent), then `curl` via run_command for the actual PDF (signed R2 URLs expire in 3600s — download immediately).

## URL chain (verified 2026, Medical Admission Program)

1. Login page → dashboard. Menu: Organized Content = `/Content/Index?id=2`
2. Course list: `/Content/Index?id=2` → link e.g. `Medical Admission Program 2026`
   → `/Content/ContentSubject?CourseTypeId=2&masterCourseId=75`
3. Subjects: `/Content/ContentSubject?CourseTypeId=2&masterCourseId=<id>`
   - Biology 1st Paper: subjectId=92, Biology 2nd: 93, Chemistry 1st: 86, Chemistry 2nd: 87 (Medical 2026, masterCourseId=75)
   - Always re-read links from page; IDs change per course/year.
4. Chapters: `/Content/ContentChapter?masterCourseId=75&subjectId=92&masterCourseTypeId=2`
   - Chapter links: `/Content/DisplayContentType?masterCourseId=75&subjectId=92&masterChapterId=<id>&masterCourseTypeId=2`
   - Bio 1st 2026 chapterIds: Ch1=4978, Ch2=4979, Ch3=4980, Ch4=4981, Ch5=4982, Ch6=4983, Ch7=4984, Ch8=4985, Ch9=4986, Ch10=4987, Ch11=4988, Ch12=4989
5. Content types: `/Content/DisplayContentType?...&masterChapterId=<id>&...`
   - দাগানো বই (Dagano Boi) = masterContentTypeId=11
   - Card list: `/Content/DisplayContentCard?masterCourseId=75&subjectId=92&masterChapterId=<id>&masterContentTypeId=11&masterCourseTypeId=2`
   - Cards show edition: `দাগানো বই (২০২৬ সংস্করণ)` vs `(২০২৫ সংস্করণ)` — pick the edition user asked for. Order varies per chapter (2026 card is not always first) — match by edition text, not position.
6. Details: `/Content/DisplayContentCardDetails?masterCourseId=75&subjectId=92&masterChapterId=<id>&masterContentId=<id>&masterContentTypeId=11&contentButtonType=note&ln=Bn&videoId=1&masterCourseTypeId=2`
   - Page HTML contains `forceDownload('<signed R2 url>', '<author label>')` per book.
   - Authors seen: ড. মোহাম্মদ আবুল হাসান স্যার, ড. মোঃ আবদুল আলীম স্যার, প্রফেসর ড. মোঃ আজিবুর রহমান স্যার.
   - Map label → filename slug: আবুল হাসান = AbulHasan, আবদুল আলীম = AbdulAlim, আজিবুর রহমান = AziburRahman.

## Efficient extraction (avoid burning steps)

- browser_extract format=html gives a content_id; then searchcontent(content_id, keyword) — short keywords only.
- On card page: search `সংস্করণ` (edition per card) and `DisplayContentCardDetails` (masterContentId per card). Pair them in document order.
- On details page: search `forceDownload` — each match has URL + author label in one line. Unescape `&amp;` → `&` before curl.
- Do NOT use browser_extract links for chapter pages — chapter links are in HTML, not always in link list.

## Download

```bash
mkdir -p downloads
curl -sL -o "downloads/Bio1_Ch6_DaganoBoi_2026_AbulHasan.pdf" "<signed-url>"
# verify:
for f in downloads/*.pdf; do head -c 4 "$f" | grep -q "%PDF" && echo "OK $f" || echo "BAD $f"; done
ls -lh downloads/
```

Filename convention: `<Subject><Paper>_Ch<N>_DaganoBoi_<Year>_<AuthorSlug>.pdf`
e.g. `Bio1_Ch1_DaganoBoi_2026_AbulHasan.pdf`, `Bio1_Ch12_DaganoBoi_2026_AbdulAlim.pdf`

## Pitfalls

- Signed URLs expire in 1 hour — extract and curl in the same turn, never save URLs for later.
- Session may drop to about:blank between turns — re-navigate to `/` ; if logged out, login again (tel input + password input + Login button).
- Edition trap: every chapter has both 2026 and 2025 cards. Confirm edition text next to the card before opening details.
- Author order in details page varies per chapter — match by the label inside forceDownload(...), not by position.
- Some chapters' 2026 card is second (e.g. Ch12, Ch6) — always pair edition↔masterContentId by order in HTML.
- Files are large (4–50 MB each). Use `curl -sL`, timeout 300 for batches.

## Done state (2026-12-19)

Biology 1st Paper, Medical 2026, 2026 edition, Abul Hasan + Abdul Alim: all 12 chapters downloaded to `downloads/` in chat 261219-112634-49e0 (24 PDFs, ~817 MB, all verified %PDF).
