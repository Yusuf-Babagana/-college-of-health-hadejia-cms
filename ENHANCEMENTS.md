# CMS enhancements: delivery report

Branch `feat/cms-enhancements`, merged into `main`. Not yet deployed.

## 1. Status

**Implemented and covered by automated tests** (287 tests pass; `check` clean; no missing migrations)

| Module | What changed |
|---|---|
| A. Score comments | Optional comment per student, shown on entry, review, collation, approved list, broadsheet PDF and CSV. Score calculations unchanged. |
| B. HOD review | One score sheet per course offering: view, then approve or reject the whole sheet. Rejection needs a reason, which the lecturer sees. Each decision is recorded. A repeated or stale decision is refused. |
| C. Transcript | Removed from students, including direct URLs. |
| D. Exam cards | Exam Officer only. Filter by session, semester, programme, department, level; eligibility shown; preview; bulk print in batches of 50. |
| F. Password reset | ICT Admin search by name or matric number. Temporary password shown once, change forced, reset logged. |
| G. Registration approval | Search, filters, tick boxes, bulk approval limited to the filtered rows. |
| H. Academic calendar | Activities per session, optionally by semester, programme, department, level. List and calendar views. Duplicates refused. |
| I. Attendance | New module (there was none, only a "Soon" label). Class list, whole-class marking, report, CSV. |
| J. General Studies | One class list across programmes and departments, with search and filters. |
| K. GnS e-books | On the student dashboard for registered GnS courses. |
| L. View / download | Lecturers read page images inside the app and get 403 on download. Students view and download. |
| M, N. E-Books | Renamed; search and filters limited to what the user may see. |
| O. Deletion | System administrator only, logged. |

**Implemented but not fully tested**

- **E. ID card.** Checked by looking at rendered images, and the existing card tests pass. Not test-printed on card stock.
- **Appearance and browser behaviour** of all new pages: confirmation dialogs, "All present", responsive layout. Nothing was opened in a real browser.
- **Production database engine.** Migrations and tests ran on SQLite only.
- **Real data volume.** The local database has 5 students. 150 generated exam cards took about 63 s to render, hence the batches.

**Not implemented:** nothing from the list, subject to the judgement calls in section 9.

## 2. Frontend files (templates)

Modified: `academics/calendar`, `courses/exam_card_pdf`, `courses/my_registrations`, `courses/registration_approval_queue`, `dashboard/{exam_officer,hod,ict_admin,lecturer,student,super_admin}`, `documents/library`, `partials/_sidebar`, `results/{approved_grade_list,broadsheet_pdf,class_list,grade_collation_list,grade_entry,grade_review_list,my_results,my_score_sheet}`.

Deleted: `students/id_card_pdf.html` (replaced by `apps/students/id_card.py`).

## 3. Backend files modified

- `apps/academics`: admin, forms, models/__init__, selectors, urls, views
- `apps/accounts`: services, urls, views
- `apps/core`: admin, context_processors, models, utils/helpers
- `apps/courses`: selectors, urls, views
- `apps/dashboard`: tests, views
- `apps/documents`: admin, apps, forms, models, selectors, urls, views
- `apps/results`: admin, forms, models/__init__, models/grade, selectors, services, urls, views
- `apps/students/views.py`, `config/settings/base.py`, `config/urls.py`
- `requirements.txt` (adds `pypdfium2==5.16.0`), `.env.example`, `.gitignore`

## 4. New files

- `apps/attendance/`
- `apps/academics/models/calendar_activity.py`
- `apps/core/audit.py`
- `apps/dashboard/test_enhancements.py`
- `apps/documents/{permissions,rendering,storage}.py`, `apps/documents/management/`
- `apps/results/models/score_sheet_review.py`
- `apps/students/id_card.py`
- Templates: `academics/calendar_activity_form`, `accounts/student_password_reset`, `attendance/`, `courses/{_exam_card_page,exam_card_bulk}`, `documents/viewer`, `results/{score_sheet_review,partials/}`

## 5. Migrations

All add to the schema; none removes or renames anything.

| Migration | Change | Existing rows |
|---|---|---|
| `results.0005` | `Grade.lecturer_comment`; score sheet review table | Comment set to empty |
| `academics.0008` | Calendar activity table | Unaffected |
| `core.0002` | Audit log table | Unaffected |
| `documents.0002` | Optional `Document.course`; storage and label changes | Course left empty |
| `attendance.0001` | Two attendance tables | None yet |

Rehearsed on a copy of the local SQLite database: migrate, roll back, migrate again. The contents of all 38 existing tables were identical after migrating and after rolling back (new columns excluded).

## 6. Route changes

The app has server-rendered pages, not a public API.

- **Removed:** per-student grade approve and reject (`approve_grade`, `reject_grade`), replaced by `results/review/sheet/<offering>/` with approve and reject actions.
- **Now 403:** student transcript and exam card URLs; e-book download for lecturers.
- **Added:** bulk exam card list, print and preview; password reset; bulk registration approval; calendar activity add, edit, delete; `/attendance/...`; e-book view and page.
- **Class list CSV:** `Programme` and `Department` columns appended at the end.
- Existing `/documents/` links still work.

## 7. Permission changes

| Action | Now allowed |
|---|---|
| Approve or reject a score sheet | The course department's HOD, Super Admin |
| Transcript | Exam Officer, Super Admin |
| Exam cards | Exam Officer, Super Admin |
| Student password reset | ICT Admin, Super Admin |
| Calendar editing | Registrar, Super Admin |
| Attendance | The allocated lecturer or HOD |
| E-book download | Students, HODs, Super Admin |
| E-book delete | Super Admin |

## 8. Testing

| Area | Tests |
|---|---|
| A, B | `ScoreSheetTests` |
| C | `TranscriptTests` |
| D | `ExamCardTests` |
| E | Existing ID card tests, visual check |
| F | `PasswordResetTests` |
| G | `ApprovalQueueTests` |
| H | `CalendarActivityTests` |
| I, J, K, L, N | `SharedClassTests` |
| M, O | `DocumentTests` |

Also requested every page without URL parameters as each role on a database copy. The remaining server errors are on admissions applicant pages, for a test applicant account with no applicant profile. That code was not changed.

One existing crash found this way was fixed: `/results/my-courses/` for a user with no lecturer profile.

## 9. Outstanding issues and judgement calls

Please confirm these match college policy:

- Super Admin keeps transcripts, exam cards and password reset.
- HODs can still download e-books; only lecturers are blocked.
- There is no separate "Administrator" role in the system; "system administrator" means Super Admin.
- Registration approval has approve and unapprove only. No "reject" existed, and none was added.
- Exam card lists use each student's **current** level, so printing for a past session can list the wrong cohort.
- Lecturers can still screenshot or save the page images they read. No web viewer can prevent that.
- The public home page still advertises transcript requests "without visiting the exam office".
- A password reset does not reactivate a deactivated account.

## 10. Deployment

1. Back up the database and the whole `media/` folder.
2. Pull `main` on the server.
3. `pip install -r requirements.txt`
4. `python manage.py migrate --plan`, review, then `python manage.py migrate`
5. Make sure `private_media/` (or `PRIVATE_MEDIA_ROOT`) is writable, included in backups and **not** mapped by the web server.
6. Reload the web app.
7. `python manage.py secure_documents` (dry run), then `python manage.py secure_documents --apply`
8. Check that an old `/media/documents/...` link now returns 404.

Until step 7, previously uploaded files can still be fetched by anyone who has their `/media/` link, lecturers included.

Local development: run `python manage.py migrate` before starting the server.

## 11. Rollback

Reverse the migrations **before** reverting the code. The old code cannot create grades while `lecturer_comment` exists, because the column is required.

Back up first: reversing deletes comments, review history, calendar entries, attendance, the audit log and e-book course links entered since deployment.

```
python manage.py migrate attendance zero
python manage.py migrate documents 0001
python manage.py migrate results 0004
python manage.py migrate academics 0007
python manage.py migrate core 0001
```

Then check out the previous commit. If step 7 of deployment was run, copy `private_media/documents/` back into `media/documents/`. Reload the web app.
