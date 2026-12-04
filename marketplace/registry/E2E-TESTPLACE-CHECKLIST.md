# Testplace / yank end-to-end checklist (production)

The steps that check, on the production Registry and a released Navide App,
the whole Testplace path and the review outcome emails: invite, install,
yank, rollback and the emails a developer and the admin receive. They have
never been run on production.

**Approval gates.** Every step marked **[APPROVAL]** writes to production or
sends an email. Each one needs the user's approval for that run, asked through
Navide指揮; the person running the checklist does not decide them. Steps
without the mark only read. Registry deployment is approved and done
separately (through AWS指揮), together with the other Registry changes.

**What cannot be undone.** A yank cannot be undone, and published version
numbers cannot be reused. Use a test namespace and versions kept only for
this run. Nothing here deletes data.

## 0. Before the run

| # | Check | How | Pass |
|---|---|---|---|
| 0.1 | The Registry build with decision emails is deployed | AWS指揮 confirms the deployed commit contains `review_notify.notify_decision` (branch `feat/testplace-notify-0253` or later) | [ ] |
| 0.2 | Decision emails are on | Registry env has `REGISTRY_DECISION_NOTIFY=true` and the three `REGISTRY_REVIEW_NOTIFY_TO` / `_FROM` / `REGISTRY_SES_REGION`; turning it on is part of the deploy approval **[APPROVAL]** | [ ] |
| 0.3 | SES can deliver to the developer address | AWS指揮 reads the SES account status (`aws sesv2 get-account`, read only). In the sandbox only verified addresses receive mail: either the contact email of account A is verified, or production access is granted. Note which | [ ] |
| 0.4 | The instance role may send | `ses:SendEmail` on the sender identity; no access key on the host | [ ] |
| 0.5 | Two Navide Cloud accounts | **A** = developer (approved developer qualification, application contact email = an inbox the tester can read, e.g. the Navide main mailbox); **B** = tester, a different account on a second machine or VM | [ ] |
| 0.6 | A test namespace owned by A | A self-claimed namespace (for example `e2etest`) with `review_required` on; not an official one: an admin-created namespace has no owner account and gets no decision email | [ ] |
| 0.7 | A test package in two versions | `e2etest.hello` 1.0.0 and 1.0.1, frontend only, packaged and signed with A's publisher key (`navide-plugin package`, `sign`); `validate` passes for both | [ ] |
| 0.8 | Released App on both machines | Same Navide version on A's and B's machines; note the version | [ ] |

Record for the run: date, App version, Registry commit, who approved each
[APPROVAL] step and when.

## 1. Testplace publish and invite

| # | Step | Expected | Pass |
|---|---|---|---|
| 1.1 | **[APPROVAL]** A publishes 1.0.0 to Testplace: `navide-plugin publish e2etest.hello-1.0.0.vsix --channel testplace` | 201; automatic checks only; build signed with an expiry 90 days out; not in search or listings (check `/api/extensions?q=e2etest` from a signed-out browser) | [ ] |
| 1.2 | **[APPROVAL]** A creates one invite: `navide-plugin testplace invite add e2etest.hello "B (e2e)"`, or in Navide: Settings → Navide Marketplace → Developer → Testplace | One `tpi_…` token printed once | [ ] |
| 1.3 | A sends the token to B by hand (not through the Registry) | — | [ ] |
| 1.4 | **[APPROVAL]** A opens a public test code: `navide-plugin testplace code create e2etest.hello --max-testers 3` | Code is `pending` (first code of the plugin) | [ ] |
| 1.5 | Admin inbox | One "[Navide Registry] Pending review: Testplace public code e2etest.hello" email at `REGISTRY_REVIEW_NOTIFY_TO` | [ ] |

## 2. Tester joins and installs

| # | Step | Expected | Pass |
|---|---|---|---|
| 2.1 | **[APPROVAL]** B, signed in to Navide Cloud, pastes the `tpi_…` token in Navide's Testplace pane ("Invite or public test code" → Join) | "Joined the test of e2etest.hello." | [ ] |
| 2.2 | **[APPROVAL]** B installs 1.0.0 from the Testplace pane | Consent card shows the permissions; after install the plugin shows "Test build. No human review. Expires *date*" | [ ] |
| 2.3 | A signed-out browser and a third account cannot see the build | `/api/testplace/e2etest/hello` answers 404 / 401 for them | [ ] |
| 2.4 | A sees B as a tester | Testplace manager lists 1 tester | [ ] |

## 3. Review outcomes and emails

| # | Step | Expected | Pass |
|---|---|---|---|
| 3.1 | **[APPROVAL]** Admin returns the public code with a reason (`/admin/testplace`, reason "e2e: return check") | A's contact inbox gets "[Navide Registry] Returned: Testplace public code e2etest.hello" with `Reason:` and a `Details:` link to `/publisher/e2etest` on the developer host; the App's Testplace manager shows the same reason | [ ] |
| 3.2 | **[APPROVAL]** A opens a second code; admin approves it | No code has passed review yet, so it waits again; after approval A gets "Approved: Testplace public code e2etest.hello" with no `Reason:` line. A third code would open at once and send no email | [ ] |
| 3.3 | **[APPROVAL]** A promotes 1.0.0: `navide-plugin testplace promote e2etest.hello 1.0.0` | Admin gets "Pending review: Testplace promotion e2etest.hello@1.0.0" | [ ] |
| 3.4 | **[APPROVAL]** Admin approves the promotion (`/admin/testplace`) | A gets "Approved: Testplace promotion e2etest.hello@1.0.0"; 1.0.0 becomes an ordinary stable version; B keeps it without reinstalling | [ ] |
| 3.5 | **[APPROVAL]** A publishes 1.0.1 to the stable channel | Admin gets "Pending review: listing version e2etest.hello@1.0.1 …" | [ ] |
| 3.6 | **[APPROVAL]** Admin approves 1.0.1 (`/admin/review`) | A gets "Approved: listing version e2etest.hello@1.0.1"; listing shows 1.0.1 | [ ] |
| 3.7 | Emails carry nothing private | No legal name, member id or other applicant field in any email; the reason is the only free text | [ ] |
| 3.8 | A failed send changes nothing | If any email did not arrive, the decision still shows in the admin page and the App; the Registry log has `review notify failed: kind=… error=<SES code>` | [ ] |

## 4. Update, yank and rollback

| # | Step | Expected | Pass |
|---|---|---|---|
| 4.1 | **[APPROVAL]** B updates to 1.0.1 from the Marketplace | Installed version 1.0.1 | [ ] |
| 4.2 | **[APPROVAL]** B rolls back to 1.0.0 (plugin page → older version, or `marketplace_request_rollback` with B's approval on the consent card) | Installed version 1.0.0; plugin data kept | [ ] |
| 4.3 | **[APPROVAL]** A yanks 1.0.1: `navide-plugin yank e2etest.hello@1.0.1 --yes` (run without `--yes` first and record what it says) | 1.0.1 no longer offered for install or update on any target; listing falls back to 1.0.0 | [ ] |
| 4.4 | B's machine | B on 1.0.0 is not offered 1.0.1; a copy of 1.0.1 installed elsewhere stays installed (yank does not remove) | [ ] |
| 4.5 | **[APPROVAL]** A publishes a new Testplace build 1.0.2, then withdraws it: `navide-plugin testplace revoke e2etest.hello 1.0.2` (or yank with `--channel testplace`) | B, online and signed in, has 1.0.2 turned off within 15 minutes; nothing is shown to the public | [ ] |
| 4.6 | Removed page | `/removed` and `/api/removed` show the yanked versions as the Registry documents | [ ] |

## 5. Developer application email (optional, needs a third account)

| # | Step | Expected | Pass |
|---|---|---|---|
| 5.1 | **[APPROVAL]** Account C applies as developer, contact email = a test inbox | Admin gets "Pending review: developer application …" without C's personal data | [ ] |
| 5.2 | **[APPROVAL]** Admin returns it with a reason | C's contact inbox gets "Returned: developer application for your Navide Cloud account" with the reason and a `Details:` link to `/developer` | [ ] |

## 6. After the run

| # | Step | Pass |
|---|---|---|
| 6.1 | **[APPROVAL]** Yank the remaining test versions (they cannot be deleted); revoke open invites and codes | [ ] |
| 6.2 | B uninstalls `e2etest.hello` | [ ] |
| 6.3 | Write the results (each row's pass or fail, approvals, emails received with their times) into the 0.2.53 release report plan | [ ] |

A failed row is a bug for this release: stop, record what was seen, and report
it to Navide指揮 before going on.
