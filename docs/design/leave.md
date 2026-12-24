# Design spec: leave that runs itself, with managers (Bet 1)

Status: accepted by the founder on 2026-12-24, with every default in §14
accepted. The spec is written on that basis.
Roadmap: [`roadmap.md`](../product/roadmap.md) §4.1 Bet 1 and §5 (U2–U6).

This spec describes behaviour, rules and the data they need. It does not name
a backend language, framework or API shape, because the backend is planned to
move to Python before this is built. The frontend stays Next.js with the
existing shadcn/ui components.

Dates in examples were checked against the 2026 and 2027 calendars.

## 1. Problem, users, jobs

Leave is the only thing most people use the product for, and today it is a log
of requests. Employees can't see what they have left, HR decides everything
without context, and nobody can cancel.

| User | Job | Success looks like |
|---|---|---|
| Employee | "Can I take these days, and what will I have left?" | Sees the balance and the effect of the request before sending it. |
| Employee | "My plans changed." | Cancels without writing to HR. |
| Line manager | "Can I let this person go that week?" | Sees who else is away, pending or approved, and decides on one page. |
| HR admin, setting up | "Make the system follow our leave rules." | Enters locations, holidays and one policy per leave type, once. |
| HR admin, ongoing | "Only deal with the exceptions." | Requests go to managers. HR handles people without one, and corrections. |

"Line manager" is not a new role. Anyone, including an employee or an HR
admin, is a manager while at least one active employee reports to them.

### What happens today (read from the code)

| Area | Today |
|---|---|
| Requests | Five fixed types: sick, annual, casual, maternity, unpaid. Start date, end date, optional reason (up to 1,000 characters). Full days only. Past dates are allowed. |
| Statuses | Pending, Approved, Rejected. A decision is final. No cancellation. |
| Checks | End date is not before start date. No balance, overlap, weekend or holiday check, and no day count anywhere. |
| Approval | Any HR admin decides. Nobody decides their own request, except that a sole active HR admin may, and it is marked "Self-approved" or "Self-rejected". |
| Terminating someone | Rejects their pending requests. Approved future leave stays approved. |
| Managers, locations | Neither exists. Hire date exists but is optional. |
| Dashboard | Employees see the 5 newest notices and a banner for decisions they haven't seen. HR sees a pending count and quick actions. HR admins get no banner for decisions on their own leave. |
| Employee navigation | Dashboard, Apply for leave, Leave history. Profile is only in the user menu. Appraisals and older notices can't be reached. |
| Lists | Employees, all leave and appraisals load every row, without search or pages. |
| Email | Optional. A new request goes to every HR admin; a decision goes to the employee. The reason is never included. |

## 2. Scope

**In:** manager on employees with HR fallback; no self-approval; a policy per
leave type; balances in days or hours, with half days; projected balance;
public holidays by location; working-day counting; cancellation; overlap check;
team calendar; the balance adjustment and history view (roadmap §5.2);
navigation, self-service hub and list patterns (U2–U6).

**Out:** custom leave types, approval chains and delegates, different policies
per group, individual working patterns, carry-over expiry dates, half-day
public holidays, holiday feeds from the internet, attachments, comments on
decisions, editing a sent request, requesting leave for someone else, calendar
feeds, payroll export, kiosk and PWA screens (Bet 2), first-run wizard (Bet 3).

## 3. Main flows

### 3.1 Employee requests leave

1. Opens **My leave**, sees a balance for each tracked type, selects
   **Request leave**.
2. Chooses type and dates. The page shows the number of working days, which
   days were left out and why, the balance afterwards, and any clash.
3. Submits. The request is Pending, and the page names who will decide it.
4. Sees the decision on Home, and by email if mail is set up.

### 3.2 Employee cancels

1. Opens the request from **My leave** and selects **Cancel request** or
   **Cancel leave**.
2. Confirms. The status becomes Cancelled and the days return to the balance.
   The approver is told.
3. If the leave has started, the page says who can end it early (§5.8).

### 3.3 Manager decides

1. Home and the navigation show the number waiting.
2. Opens **Approvals**, then a request: days, balance afterwards, and the team
   calendar around those dates with pending and approved leave.
3. Approves or rejects, and confirms. The decision is final, except that
   approved leave can be cancelled.

### 3.4 HR admin

- **Set up:** add locations and holidays, give each employee a location and a
  manager, choose the leave year, then turn on a policy for each leave type.
  The Leave policies page shows what is missing. Nothing blocks requests in the
  meantime.
- **Ongoing:** decide requests from people without a manager, step in on others,
  adjust balances, end or correct leave that has started.

## 4. Terms

| Term | Meaning |
|---|---|
| Policy | The rules for one leave type (§5.3). |
| Tracked type | A leave type whose policy keeps a balance. An untracked type can be requested without limit. |
| Leave year | Twelve months starting on the first day of a chosen month. Default January. |
| Allowance | What a full-year employee gets for one leave year. |
| Accrued | The part of the allowance already credited on a date. |
| Carry-over | Unused balance brought in from the previous leave year, up to the cap. |
| Adjustment | An amount HR adds or removes, with a date and a note. |
| Approver | The person or group a pending request is waiting for (§5.1). |

## 5. Business rules

All rules hold for every way into the system, including the existing AI
assistant access. The server is always the authority. The page's preview must
come from the same calculation, not from a second copy in the browser.

### 5.1 Who decides a request

1. The approver is the employee's manager if that manager is an active employee
   with a working login. Otherwise it is HR (any HR admin).
2. The approver is worked out when needed and is not stored on the request. A
   change of manager therefore moves pending requests at once.
3. An HR admin can decide any request except their own, also when a manager is
   the approver. The request shows who decided it.
4. **Nobody decides their own request**, in any role. Today's exception for a
   sole HR admin is removed (Q1).
5. A request is decided once. If two people act together, the first wins and the
   other sees "This request has already been decided."
6. If the day count, balance result or dates changed after the approver opened
   the page, the decision is not saved. The page reloads the facts and asks
   again.

| Case | What happens |
|---|---|
| Employee has no manager | Goes to HR. The employee sees "HR will decide this." |
| Manager has no login, or it is disabled | Goes to HR. HR sees "Ken Ito can't sign in, so HR decides." |
| Manager is terminated | Direct reports are left without a manager. Their pending requests go to HR until a new manager is set. Past decisions keep the manager's name. |
| Manager changes while a request is pending | The new manager gets it and is told. The former manager loses access to the request at once. |
| A manager's own request | Goes to their own manager, or HR. Their direct reports can't decide it. |
| An HR admin's request, with a manager | Goes to that manager. Another HR admin can also decide it. |
| An HR admin's request, no manager | Goes to the other HR admins. |
| The only HR admin, no manager | Can be sent, and stays pending. The page says: "Nobody can decide this yet. Set a manager on your employee record." |
| The manager is away | HR can decide (rule 3). There are no delegates. |

**Example: the only HR admin is also the owner.** Ayesha is the only HR admin
and has no manager. She sets Ken, who has no manager, as her manager. Ken
decides Ayesha's requests, and Ken's go to HR, which is Ayesha. Nobody decides
their own.

### 5.2 Reporting line

1. An employee has zero or one manager. The manager must be an active employee.
2. Nobody can be their own manager.
3. No cycles, at any depth. If Ana reports to Ben and Ben reports to Cy, saving
   Ana as Cy's manager is refused: "Cy manages Ana, directly or through others,
   so Ana can't be Cy's manager."
4. The cycle check and the save happen as one step, so two HR admins saving at
   the same time can't create a cycle between them.
5. Being a manager gives access to **direct** reports only, never to people
   further down.
6. Only HR sets managers. Changes are in the audit log.

### 5.3 Leave policies

There is one policy for each of the five leave types. It applies to everyone.

| Setting | Values | Notes |
|---|---|---|
| Keep a balance | Yes / No | No: requests are recorded and counted, never limited. |
| Unit | Days / Hours | |
| Hours in a working day | 0.5–24, default 8 | Hours policies only. A half day is half of this. |
| Annual allowance | 0 or more, up to 2 decimals | In the policy's unit. |
| Accrual | Up front / Monthly | |
| Carry-over | None / Up to a cap / No limit | |
| If a request goes below zero | Block it / Allow it and flag it | |
| Applies from | This leave year / Next leave year | Past years keep the rules they had. |

1. A change that applies from this leave year recalculates the year from its
   first day. Before saving, HR sees how many people would end up below zero.
2. The unit of a tracked type can only change from the next leave year.
   Carry-over is converted with the hours in a working day.
3. A new policy never changes the status of an existing request.

### 5.4 Accrual and joining

1. **Up front:** the allowance is credited on the first day of the leave year.
2. **Monthly:** one twelfth is credited on the first day of each month. The
   running total is rounded to 2 decimals, never the single month, so twelve
   months always add up to the full allowance.
3. **Joining during the year:** the employee gets one twelfth for each month
   from the hire month to the end of the leave year. The hire month counts in
   full. The first credit is on the hire date.
4. **No hire date:** treated as employed for the whole year. HR sees a list of
   these people.
5. **Leaving:** monthly credits stop at termination. Credit already given stays,
   and HR can adjust it.

| Example | Result |
|---|---|
| 25 days, monthly, employed all year | 2.08 on 1 Jan, 4.17 on 1 Feb, 12.5 on 1 Jun, 25 on 1 Dec |
| 24 days, up front, hired 12 May 2027 | 24 × 8/12 = 16 days on 12 May |
| 24 days, monthly, hired 12 May 2027 | 2 on 12 May, 4 on 1 Jun, 16 on 1 Dec |
| 25 days, up front, hired 12 May 2027 | 25 × 8/12 = 16.67 days |

### 5.5 Balance and projection

One formula gives the balance on any date D in a leave year:

> carry-over + accrued by D + adjustments dated up to D
> − approved leave on days up to D − pending leave on days up to D

1. **Current balance** is D = today. **Projected balance** is any later D, with
   no limit on how far ahead. Later years assume today's policy continues.
2. Pending requests count, so the same days can't be promised twice. The page
   always shows how much of the figure is pending.
3. Leave is charged on the day it falls, not on the day it was requested.
4. **The negative check** takes the lowest projected balance from the first day
   of the request to the end of that leave year. If the employee has leave
   booked in a later leave year, the check runs to the end of that year, because
   less carry-over could leave it short. Below zero means blocked or flagged, as
   the policy says.
5. The check runs again on approval. If the policy blocks and the result is now
   below zero, approval is refused, and HR can adjust the balance first.

**Worked example.** Annual leave, 24 days, monthly, 3 days carried over. Taken:
2 in February. Pending: Wed 14 April (1 day). Approved: Mon 5 – Fri 9 July
(5 days). Today is 10 March 2027.

| Date | Carry-over | Accrued | Taken or booked | Pending | Balance |
|---|---|---|---|---|---|
| 10 Mar (today) | 3 | 6 | 2 | 0 | **7** |
| 30 Jun | 3 | 12 | 2 | 1 | **12** |
| 9 Jul | 3 | 14 | 7 | 1 | **9** |
| 31 Dec | 3 | 24 | 7 | 1 | **19** |

The employee now asks for Mon 10 – Fri 21 May (10 days). On 21 May the balance
is 3 + 10 − 2 − 1 − 10 = 0, which looks fine. On 9 July it is
3 + 14 − 7 − 1 − 10 = **−1**. The request is blocked: "This would leave you 1
day short on 9 Jul 2027, because of leave you've already booked."

### 5.6 Year end and carry-over

1. At the end of the leave year the remaining balance carries over, up to the
   cap. The rest lapses. A negative balance carries over in full.
2. Carry-over is calculated, not frozen. If December leave is cancelled in
   January, carry-over is worked out again.
3. A request across a year end is one request with one decision. Each day is
   charged to the leave year it falls in, and both years are checked.

**Example, lapse.** 19 days left on 31 December, cap 5: 5 carry over and 14
lapse. With monthly accrual the balance on 1 January is 5 + 2 = 7.

**Example, across the year end.** Mon 28 Dec 2026 – Wed 6 Jan 2027, with 1
January a public holiday. 24 days, monthly, cap 5, and 6 days left before the
request.

| Leave year | Working days | Balance |
|---|---|---|
| 2026 | 28, 29, 30, 31 Dec = 4 | 6 − 4 = 2, carried over |
| 2027 | 4, 5, 6 Jan = 3 (1 Jan is a holiday, 2–3 Jan a weekend) | 2 + 2 accrued − 3 = 1 |

With no carry-over, 2027 would be 2 − 3 = −1, so the request would be blocked or
flagged because of January.

### 5.7 Counting days, and overlaps

1. Only working days count. The location's weekend days and public holidays are
   left out.
2. An employee without a location gets a Saturday and Sunday weekend and no
   holidays. They see "No holiday calendar is set for you", and HR sees a list.
3. A one-day request is a full day, a morning, an afternoon, or, for an hours
   policy, a number of hours in steps of 0.5, below a full day.
4. A longer request can start in the afternoon and end at midday.
5. A request with no working days is refused.
6. **Overlap:** a request can't share time with the employee's own pending or
   approved request, of any type. Morning and afternoon of one day don't
   overlap. Part-day requests in hours on the same day can't add up to more than
   a working day, and a half day counts as half of it.
7. Leave of colleagues never blocks a request. It is shown to the approver.
8. Past dates stay allowed, for example to record sick leave afterwards.

| Example | Counted |
|---|---|
| Thu 13 May afternoon – Mon 17 May 2027 | 0.5 + 1 + 1 = 2.5 days |
| Hours policy, 8-hour day, 3 hours on Tuesday | 3 hours |
| Hours policy, 8-hour day, Monday – Wednesday | 24 hours |
| Hours policy, 8-hour day, one morning | 4 hours |

**When the calendar changes later.** This covers a holiday added or removed, new
weekend days, and an employee moving to another location. It applies to requests
with days from today onwards:

- Pending requests are counted again.
- Approved requests only ever get days **back**. If a change would add a day,
  the approved count stays as it was.
- HR sees the number of affected requests before saving. Affected employees are
  told. Days already in the past don't change.

**Example.** Leave is approved for 5–9 July (5 days). HR adds a holiday on Wed 7
July. The request now counts 4 days and the balance goes up by 1. If HR later
removes that holiday, the request stays at 4.

### 5.8 Cancelling and ending early

| State of the leave | Employee | Current approver | HR admin (not own) |
|---|---|---|---|
| Pending | Cancel | Reject | Reject |
| Approved, not started | Cancel, no approval needed | Cancel | Cancel |
| Approved, started, not finished | Can't. Page names who can. | End early | End early |
| Finished | Can't | Can't | Correct the last day, or cancel |

1. **End early** asks for the last day of leave taken. Later days return to the
   balance. The request stays Approved with the new end date, and the original
   dates stay visible on the request and in the audit log.
2. Cancelled and rejected requests stay in the history and never count.
3. A cancelled request can't be reopened. The employee sends a new one.
4. "Started" follows the existing rule for "today" on the server (UTC date with
   one day of tolerance, ADR-0007), so nobody is refused because of their time
   zone.
5. Nobody ends or corrects their own started leave, for the reason in §5.1.
6. **Termination:** pending requests are rejected, as today. Approved leave that
   hasn't started is cancelled, and leave in progress ends on the termination
   date (Q15).

**Example.** Leave is approved for Mon 5 – Fri 9 July. On Wednesday the employee
agrees to return on Thursday. The manager ends the leave with 7 July as the last
day: 3 days are charged and 2 return.

### 5.9 Adjustments

1. HR adds an amount, positive or negative, in the policy's unit, with an
   effective date and a required note. Opening balances and part-time
   corrections use this.
2. Adjustments can't be edited or deleted. A mistake is corrected with an
   opposite one.
3. An HR admin can't adjust their own balance while another active HR admin
   exists. A sole HR admin can, and it is marked "Own balance" (Q14).
4. An adjustment may take a balance below zero. It never changes a request.

### 5.10 State machine

```
             approve                 cancel
 PENDING ---------------> APPROVED ---------> CANCELLED
    |                      |    ^
    | reject               +----+ end early, or holiday recount
    +------> REJECTED        (stays approved)
    |
    | cancel
    +------> CANCELLED
```

Create, decide, cancel, end early, recount, adjustments, and changes to
managers, locations, holidays and policies are all in the audit log, without
the leave reason.

## 6. Navigation and self-service hub (U2, U6)

Rules: entries are destinations, not actions ("Add employee" becomes a button on
Employees). Labels drop "Manage". What a person sees depends on role and on
whether they have direct reports, decided on the server.

| Group | Entry | Path | Employee | Manager | HR admin |
|---|---|---|---|---|---|
| – | Home | `/dashboard` | Yes | Yes | Yes |
| Me | My leave | `/leave` | Yes | Yes | Yes |
| Me | My appraisals | `/profile/appraisals` | Yes | Yes | Yes |
| Me | My profile | `/profile` | Yes | Yes | Yes |
| Team | Approvals (count) | `/leave/requests` | – | Yes | Yes |
| Team | Team calendar | `/leave/calendar` | Yes | Yes | Yes |
| Company | Notices | `/notices` | Yes | Yes | Yes |
| People | Employees | `/employees` | – | – | Yes |
| People | All leave | `/leave/all` | – | – | Yes |
| People | Appraisals | `/appraisals` | – | – | Yes |
| People | Departments | `/org/departments` | – | – | Yes |
| People | Positions | `/org/positions` | – | – | Yes |
| Settings | Leave policies | `/settings/leave` | – | – | Yes |
| Settings | Locations and holidays | `/settings/locations` | – | – | Yes |
| Settings | Import and export | `/data` | – | – | Yes |
| Settings | AI assistant access | `/settings/ai-access` | – | – | Yes, if available |
| Settings | Audit log | `/audit` | – | – | Yes |

- "Add employee", "Add appraisal" and "Apply for leave" leave the navigation.
  Their pages keep their paths and open from a button on the list page.
- `/leave/history` redirects to `/leave`, because emails already sent link to
  it. `/leave/requests` keeps its path for the same reason.
- An account with no employee record sees no "Me" group.
- The count is part of the link text: "Approvals, 3 waiting". Zero shows no
  count.
- Mobile keeps the existing sheet menu with the same groups. The user menu keeps
  Profile, Change password, AI assistant access, theme and Sign out.

## 7. Screens

Shared patterns come first. States for every screen are in §8.

**List pattern (U5).** Used by Employees, All leave and Appraisals: a search
field, filters, sortable column headers, 25 rows per page, and "Showing 26–50 of
214" with Previous and Next. Search, filters, sort and page are kept in the
address, so Back works and a view can be shared. Changing a filter returns to
page 1. The internal ID column goes; Employees shows the employee number.

### S1. Home (`/dashboard`)

Purpose: what needs my attention, and my most used facts.

```
Welcome, Raj Patel                               [Request leave]
+--------------------------------------------------------------+
| (i) Your leave request has been reviewed (1)               > |
+--------------------------------------------------------------+
| My leave                    | Away in my team                |
| Annual      7 days today    | Today                          |
| Casual      3 days today    |  Mia Diaz    until 12 Mar      |
| Next: 14 Apr, Pending       | Next 7 days                    |
| [My leave]                  |  Ken Ito     15–16 Mar, Pending|
|                             | [Team calendar]                |
+-----------------------------+--------------------------------+
| Recent notices (5)                             [All notices] |
| > Office closed on Friday                         (Holiday)  |
+--------------------------------------------------------------+
```

- Everyone with an employee record gets the decision banner, including HR
  admins.
- Managers and HR also get "3 leave requests are waiting for you", linking to
  Approvals.
- HR gets three figures above the cards, each a link: active employees, away
  today, waiting for HR. These replace Quick actions.
- "Away today" means approved leave covering any part of today.

### S2. My leave (`/leave`)

Purpose: balances, a projection, and all my requests.

```
My leave                                         [Request leave]
Balance on [ 31 Dec 2027 ]  [Today] [End of leave year]
+---------------------------+  +-------------------------------+
| Annual leave              |  | Sick leave                    |
| 19 days on 31 Dec 2027    |  | No limit set                  |
| 7 days today              |  | 2 days taken this year        |
| Includes 1 day pending    |  +-------------------------------+
| > How this is worked out  |
|   Carried over         3  |
|   Accrued by 31 Dec   24  |
|   Adjustments          0  |
|   Taken               −2  |
|   Booked              −5  |
|   Pending             −1  |
|   On 31 Dec 2027      19  |
+---------------------------+
| Upcoming | Past | All                                        |
| Type     Dates             Days   Status     Decided by      |
| Annual   5 – 9 Jul 2027    5      Approved   Ken Ito         |
| Annual   14 Apr 2027       1      Pending    Waiting: Ken Ito|
+--------------------------------------------------------------+
```

| Field | Rule |
|---|---|
| Balance on | A date, today or later. Default: end of the current leave year. Error: "Choose today or a later date." |

Each row opens S4. A date in a later leave year adds the lines "Expected
carry-over" and "Lapses at year end", with the note "Based on today's policy."
Opening this page marks decisions as seen, as the history page does now.

### S3. Request leave (`/leave/apply`) (U4)

Purpose: send a correct request the first time.

```
Request leave
+-------------------------------+  +---------------------------+
| Leave type  [Annual leave  v] |  | Your request              |
| From [10 May 2027] (•) Full day|  | 8.5 days                  |
|                   ( ) Afternoon|  | Left out:                 |
| To   [21 May 2027] ( ) Full day|  |  15–16 May  Weekend       |
|                   (•) Morning  |  |  17 May     Public holiday|
| Reason (optional)             |  | Balance after             |
| [                           ] |  |  21 May 2027   1.5 days   |
| Your approver sees this.      |  |  Lowest: 0.5 days, 9 Jul  |
|                               |  | Goes to: Ken Ito          |
| [Submit request] [Cancel]     |  +---------------------------+
+-------------------------------+
```

| Field | Required | Rule and error |
|---|---|---|
| Leave type | Yes | No preselected value (today it is Sick). "Select a leave type" |
| From, To | Yes | "Start date is required", "End date is required", "End date cannot be before the start date" |
| Part of day, one-day request | Yes | Full day (default), Morning, Afternoon; for an hours policy also Hours |
| Part of day, longer request | Yes | First day: Full day or Afternoon. Last day: Full day or Morning. |
| Hours | If Hours is chosen | "Enter hours in steps of 0.5, less than {n}." |
| Reason | No | Up to 1,000 characters |

Messages from the check, shown in the summary and again on submit:

| Case | Copy | Submit |
|---|---|---|
| No working days | These dates are all weekends or public holidays. | Blocked |
| Overlap | You already have {type} on {dates} ({status}). Cancel it first or choose other dates. | Blocked |
| Below zero, policy blocks | This would leave you {n} {unit} short on {date}. | Blocked |
| Below zero, policy flags | This takes your balance to −{n} {unit} on {date}. Your approver will see this. | Allowed |
| Untracked type | No limit is set for this leave type. | Allowed |
| No holidays for that year | Public holidays for {year} haven't been added yet. The number of days may change. | Allowed |
| No location | No holiday calendar is set for you. Only weekends are left out. | Allowed |
| Nobody can decide | Nobody can decide this yet. Set a manager on your employee record. | Allowed |
| Preview unavailable | We couldn't check these dates. You can still submit; we'll check again. | Allowed |

The Submit button is never greyed out for these cases. Pressing it shows the
error and moves focus to it. After success, the employee goes to S4 with the
toast "Request sent to {approver}."

### S4. Request detail (`/leave/requests/{id}`) (U3)

Purpose: one page for the employee to follow a request and for the approver to
decide it.

```
Approvals > Raj Patel
Annual leave, 10 – 21 May 2027                        (Pending)
+--------------------------------------------------------------+
| 10 working days    Balance after: 0 days on 21 May 2027      |
| Requested 10 Mar 2027        Reason: Family visit            |
| (!) Takes the balance to −1 day on 9 Jul 2027                |
+--------------------------------------------------------------+
| Team, 3 – 28 May             [Previous] [Next] [Full calendar]|
|             3  4  5  6  7 | 10 11 12 13 14 | 17 18 19 20 21   |
| Raj Patel                 | ?  ?  ?  ?  ?  | ?  ?  ?  ?  ?    |
| Mia Diaz                  |       A  A  A  |                  |
| Ana Roy                   |                | ?  ?             |
| A Approved   ? Pending    2 others are away on these dates    |
+--------------------------------------------------------------+
| [Approve]  [Reject]                                          |
+--------------------------------------------------------------+
```

(The warning appears only when the policy flags instead of blocks.)

- **Approver:** Approve and Reject, each with a confirm dialog that repeats
  name, dates, days and balance after.
- **Employee:** no buttons to decide. "Waiting for Ken Ito" and **Cancel
  request**, or **Cancel leave** after approval. No team calendar here.
- **Approved and started:** approver and HR see **End leave early**.
- **HR, when a manager is the approver:** the note "Waiting for Ken Ito. You can
  decide it as HR."
- History at the bottom: sent, decided by whom, recounted, ended early,
  cancelled. Times use the existing local-time display.

| End leave early | Rule |
|---|---|
| Last day of leave | Required. From the first day to the day before the current last day. "Choose a day within the leave." |

If no day of the leave was taken, the dialog also offers **Cancel all of it**. The
approver can use it while the leave is in progress; after that, only HR can.

### S5. Approvals (`/leave/requests`)

Purpose: a short queue with enough context to pick the next one.

```
Approvals
[Waiting for me (3)]  [Waiting for a manager (5)]      <- HR only
+--------------------------------------------------------------+
| Raj Patel          Annual leave     10 – 21 May 2027         |
| 10 days · 0 left on 21 May · 2 others away       [Review]    |
| Reason: Family visit                                         |
|--------------------------------------------------------------|
| Mia Diaz           Sick leave       8 Mar 2027, morning      |
| 0.5 days · No limit set                          [Review]    |
+--------------------------------------------------------------+
```

- Oldest first, as today. Cards on every screen size, so the reason is visible on
  a phone.
- Decisions are made on S4 only, so the calendar is always seen first.
- HR's first tab holds direct reports and everyone who falls back to HR. A line
  says why: "No manager set."
- A person's own request never appears in their queue.

### S6. Team calendar (`/leave/calendar`)

Purpose: who is away, and who might be.

```
Team calendar                    [<] May 2027 [>]  [Today]
Show [My direct reports v]                  View (•) Month ( ) List
+--------------------------------------------------------------+
|             1  2  3  4  5  6  7  8  9 10 11 12 13 14 15 16 … |
| Raj Patel   -  -                 -  -  ?  ?  ?  ?  ?  -  -   |
| Mia Diaz    -  -                 -  -        A  A  A  -  -   |
| Ana Roy     -  -  H              -  -                 -  -   |
+--------------------------------------------------------------+
| A Approved   ? Pending   ½ Part day   H Holiday   - Weekend  |
```

| Viewer | "Show" options | Sees on an entry |
|---|---|---|
| Employee | My team: people with the same manager, and that manager | Name, dates, part day, Pending or Approved |
| Manager | My direct reports (default), My team | For direct reports also type and link to S4 |
| HR admin | Everyone (default), department, location, manager | Type and link to S4 |

- Rejected and cancelled leave is not shown. Colleagues never see type, reason or
  balance.
- Weekends and holidays follow each person's own location.
- The list view shows the same data by date: "10 – 21 May, Raj Patel, Pending".

### S7. All leave (`/leave/all`, HR admin)

The list pattern. Columns: employee, type, dates, days, status, approver or
decided by. Search by name or employee number. Filters: status, type, department,
location, and a date range that finds leave touching it. Default sort: newest
first. Rows open S4.

### S8. Leave policies (`/settings/leave`, HR admin)

Purpose: set the rules, and see what is missing.

```
Leave policies
Leave year starts in  [January v]
+--------------------------------------------------------------+
| To finish setting up                                         |
|  12 people have no manager. Their requests go to HR.  [View] |
|   4 people have no location.                          [View] |
|   7 people have no hire date.                         [View] |
|  Dhaka has no public holidays for 2027.               [Add]  |
+--------------------------------------------------------------+
| Type       Balance     Allowance   Accrual   Carry-over      |
| Annual     In days     24 days     Monthly   Up to 5  [Edit] |
| Sick       No limit    –           –         –        [Edit] |
+--------------------------------------------------------------+
```

Edit form (`/settings/leave/{type}`): the fields of §5.3. Fields that don't apply
are not shown. A live example sits beside it: "Someone hired on 12 May 2027 gets
16 days in 2027."

| Field | Rule and error |
|---|---|
| Allowance | "Enter a number from 0 to 366" (days) or "0 to 8,784" (hours), up to 2 decimals |
| Hours in a working day | "Enter a number from 0.5 to 24" |
| Carry-over cap | Required with "Up to a cap". "Enter a number above 0, or choose None." |
| Applies from | Required. "This leave year" shows: "3 people will be below zero." |
| Leave year start | A month. Locked once any type keeps a balance: "The leave year can't change after balances start." |

Save opens a confirm dialog with the effect: number of people, existing requests
counted, people below zero.

### S9. Locations and holidays (`/settings/locations`, HR admin)

```
Locations and holidays                            [Add location]
+--------------------------------------------------------------+
| Name     Weekend     Employees   Holidays 2027               |
| Berlin   Sat, Sun    84          10                   [Open] |
| Dhaka    Fri, Sat    31          None yet             [Open] |
+--------------------------------------------------------------+

Berlin                                    [Edit] [Add holiday]
Year [2027 v]
| Fri 1 Jan 2027    New Year's Day                    [Remove] |
```

| Field | Rule and error |
|---|---|
| Location name | Required, up to 100, unique ignoring case. "A location with this name already exists" |
| Weekend days | Zero to six days. Default Saturday and Sunday. "Leave at least one working day." |
| Holiday date | Required, one holiday per date and location. "{date} is already a holiday here" |
| Holiday name | Required, up to 100 |

- Adding, removing and changing weekend days show the effect first: "6 requests
  change. 4 approved requests get a day back."
- A location with employees can't be deleted, the same rule as departments.
- A notice of type Holiday stays an announcement. It has no effect on this
  calendar, and the page says so.

### S10. Employee record, Leave tab (`/employees/{id}/leave`, HR admin)

Purpose: explain a balance, and correct it.

```
Mia Diaz      [Details]  [Leave]                [Adjust balance]
Annual leave   Year [2027 v]
| Date     What                        Amount   Balance        |
| 1 Jan    Carried over from 2026        +3       3            |
| 1 Jan    Monthly accrual               +2       5            |
| 1 Feb    Monthly accrual               +2       7            |
| 8 Feb    Annual leave, 8–9 Feb         −2       5            |
| 1 Mar    Monthly accrual               +2       7            |
| 3 Mar    Adjustment by Admin User      +1       8            |
|          "Worked on 27 Feb"                                  |
```

| Adjust balance | Rule and error |
|---|---|
| Leave type | Required, tracked types only |
| Add or remove | Required |
| Amount | Required, above 0, up to 2 decimals |
| Effective date | Required, in this or the next leave year. Default today. |
| Note | Required, up to 500. The employee sees it, and the form says so. |

The employee sees the same history, read only, from "How this is worked out" on
S2.

### S11. Employee form and list (U5)

- The Job section gains **Manager** (optional, searchable, active employees only)
  and **Location** (optional). Hint under Manager: "Leave requests go to this
  person. Leave empty to send them to HR."
- If the chosen manager has no login: "This person can't sign in, so HR will
  decide requests." It can still be saved.
- The terminate dialog adds: "leave {n} people without a manager; their requests
  go to HR" and "cancel approved leave that hasn't started".
- The Employees list uses the list pattern. Search: name, employee number, email.
  Filters: status, department, location, manager, including "No manager", "No
  location" and "No hire date", which S8 links to.

### S12. Notices (`/notices`) (U2)

Everyone can read all notices, newest first, 25 per page, using the same
expandable rows as Home. HR admins also get **Post a notice** and **Delete**.
The form stays as it is, behind the button. Home links here with "All notices".

### S13. My appraisals (`/profile/appraisals`) (U2)

Read only: project, period, rating as "4/5 Good" text, using the existing rating
labels. Newest first. Appraisals recorded before this ships are not listed (Q13).

### S14. My profile (`/profile`)

The existing page plus **Manager** and **Location**, or "No manager. HR decides
your requests." HR still makes corrections.

## 8. States

| Screen | Empty | Loading | Error | Mobile (375px) |
|---|---|---|---|---|
| S1 Home | No upcoming leave. / Nobody in your team is away in the next 7 days. / You're not in a team yet. | Existing page skeleton | A failed card shows "Couldn't load this. Try again." and the others still work | One column: banners, leave, team, notices |
| S2 My leave | You haven't requested any leave yet. [Request leave] | Skeleton; changing the date keeps the old figure, marked "Updating…" | Balance fails: "Balance unavailable" and the request list still shows | Balance cards stack, requests become cards, Request leave is full width |
| S3 Request | Summary: "Choose dates to see the number of days." | "Checking…" in the summary, fields stay usable | §7 S3 table; a failed submit keeps every value | Summary sits between the dates and the reason |
| S4 Detail | No one else in this team is away on these dates. | Skeleton; buttons show "Approving…" | Already decided, or changed: message, fresh facts, focus on it | Team calendar becomes a list of clashes. Approve and Reject stay at the bottom. |
| S5 Approvals | Nothing is waiting for you. | Skeleton cards | Page error with reference, as today | Same cards, Review full width |
| S6 Calendar | Nobody is away in {month}. | Grid skeleton, controls stay usable | "Couldn't load the calendar. Try again." | List view is the default; month view scrolls inside its card |
| S7 All leave | No leave requests yet. / Nothing matches these filters. [Clear filters] | Table skeleton | Page error with reference | Cards: name, type, dates, status |
| S8 Policies | All five types always show, as "No limit" | Skeleton | Save fails: form error, values kept | Table becomes cards, live example under the form |
| S9 Locations | No locations yet. Add one to leave public holidays out of leave. | Skeleton | Save fails: error in the dialog, nothing changed | Cards |
| S10 Leave tab | This leave type has no balance. / No entries in {year}. | Skeleton | "Couldn't load the balance history. Try again." | Rows stack: what, then amount and balance |
| S11 Employees | Existing copy. / Nothing matches these filters. | Table skeleton | Existing form errors | Cards: name, position, status |
| S12 Notices | No notices yet | Skeleton | Page error with reference | Already works |
| S13 Appraisals | No appraisals yet. | Skeleton | Page error with reference | Cards |
| S14 Profile | Existing "No employee record" page | Skeleton | Page error with reference | Already works |

No permission: an HR page opened by someone else shows the existing forbidden
page. A request the viewer may not see shows "not found", so its existence isn't
revealed. An account without an employee record gets the existing "No employee
record" message on every "Me" page.

## 9. Accessibility acceptance criteria

1. One `<h1>` per page; cards and sections have an `<h2>`.
2. The request summary is a polite live region. It announces one short sentence
   after the dates settle, for example "8.5 days. Balance after: 1.5 days."
3. Part-of-day choices are a labelled radio group that names the day: "First day,
   10 May".
4. A blocked submit moves focus to the field, or to the summary message when no
   single field is wrong. Errors are linked with `aria-describedby`.
5. The month calendar is a table with a caption, people as row headers and dates
   as column headers. Each cell has text such as "Raj Patel, 10 May, pending",
   not only a symbol or colour. The list view is a full equivalent.
6. Pending and approved differ by symbol and pattern as well as colour, in light
   and dark themes.
7. Approve and Reject have names that include the person and the dates. Confirm
   dialogs trap focus, close with Escape and return focus to the button.
8. Filters are a labelled form. After filtering or changing page, the result
   count is announced and focus stays put.
9. Negative balances use a minus sign and the words "below zero", not only red.
10. Everything works by keyboard and at 375px without the page scrolling
    sideways. Touch targets are at least 36px.
11. The searchable manager field works by keyboard and announces the number of
    results.

## 10. Who can see and do what

"Own" is the person's own record. "Direct report" means the actor is that
employee's manager now. An HR admin who is also a manager has both columns. A
person can hold several columns, but the "Own" limits always win.

| # | Capability | Own | Colleague in the same team | Direct report (as manager) | Anyone (as HR admin) |
|---|---|---|---|---|---|
| 1 | Create a request | Yes | No | No | No |
| 2 | See dates and pending or approved status | Yes | Yes | Yes | Yes |
| 3 | See leave type | Yes | No | Yes | Yes |
| 4 | See reason | Yes | No | Yes | Yes |
| 5 | See rejected and cancelled requests | Yes | No | Yes | Yes |
| 6 | Approve or reject a pending request | **No** | No | Yes | Yes, never own |
| 7 | Cancel a pending request | Yes | No | No (reject) | No (reject) |
| 8 | Cancel approved leave, not started | Yes | No | Yes | Yes |
| 9 | End started leave early | No | No | Yes | Yes, never own |
| 10 | Correct or cancel finished leave | No | No | No | Yes, never own |
| 11 | See balance on a request | Yes | No | Yes | Yes |
| 12 | See full balance history | Yes | No | No | Yes |
| 13 | Adjust a balance | No, except a sole HR admin | No | No | Yes |
| 14 | See who the manager is | Yes | – | Yes | Yes |
| 15 | Set manager or location | No | No | No | Yes, including own |
| 16 | See all leave, search and filter | No | No | No | Yes |
| 17 | See policies, locations, holidays | What affects own requests | – | – | Yes |
| 18 | Edit policies, locations, holidays | – | – | – | Yes |
| 19 | Read all notices | Yes | – | – | Yes |
| 20 | Post or delete notices | – | – | – | Yes |
| 21 | See appraisals | Own, read only | No | No | Yes |

Cases the authz tests should cover as well as each row:

- A former manager, the manager's manager, and a peer: refused on rows 3–11.
- A direct report trying to decide their manager's request: refused.
- An HR admin, a manager who is an HR admin, and the only HR admin, on their own
  request: refused on row 6.
- A terminated or disabled person, or one who must change their password: refused
  everywhere, as today.
- An account without an employee record: refused on "Own" rows. An HR admin like
  this can still decide requests.
- The same results through the AI assistant tools. Their list and scopes don't
  change here: `decide_leave` stays HR only.

## 11. Data needs

Facts the system has to hold, without prescribing tables.

| Fact | Notes |
|---|---|
| Employee: manager, location | Both optional |
| Location | Name, weekend days |
| Public holiday | Location, date, name |
| Leave year start month | One for the organisation |
| Policy per type | §5.3 settings, and the leave year each version applies from |
| Request | Adds part of day for first and last day, or hours; the counted amount for **each day**; status Cancelled; who cancelled and when; the original dates if ended early |
| Adjustment | Employee, type, amount, effective date, note, who, when |

- Per-day amounts are needed because of year ends, holiday recounts and ending
  early.
- Amounts are exact decimals, never floating point.
- Balances are calculated from these facts. If a stored copy is used for speed,
  the facts win.
- Checking and saving a request happen as one step per employee. Two requests
  sent at the same moment can't both use the last day.
- Dates stay calendar dates without a time zone (ADR-0007).

### Emails

Same rules as today: optional, never the reason, never to placeholder addresses,
and never a cause of failure.

| Event | To |
|---|---|
| Request sent | The approver: the manager, or every HR admin on fallback. Today it is always every HR admin. |
| Approver changed while pending | The new approver |
| Decided | The employee, as today |
| Cancelled or ended early | The approver if the employee did it; the employee if someone else did |
| Days changed by a holiday | The employee, one email per change |

### Export

The leave export gains part of day, counted amount, unit and the Cancelled
status. Managers, locations and balances in import and export are Q12.

## 12. Existing requests when this ships

1. Every existing request keeps its status, dates, reason, decision and
   self-approved mark. None is sent back for approval.
2. All existing requests are full days. No policy is on, so nothing is limited,
   and nobody has a manager, so pending requests stay with HR as today.
3. Existing requests show a day count straight away. Until a type keeps a
   balance, its counts follow the current calendar freely. When HR turns the
   policy on, the counts are fixed, and later changes follow §5.7. So HR should
   set locations and holidays first, and the policy page says this.
4. When a policy is turned on, approved and pending requests in that leave year
   and later count against the balance. Earlier leave stays as history and never
   counts.
5. The first tracked year starts with no carry-over. Days brought in from last
   year, and leave taken this year outside the system, are entered as an
   adjustment per person.
6. Existing requests may overlap each other, since nothing prevented it. They are
   kept. A day covered twice is charged once, to the request created first, and
   the page shows "Overlaps another request".
7. Some older requests may have no dates. They count as 0, show "Dates not
   recorded", and can be rejected or cancelled but not approved.
8. Existing approved leave can be cancelled under §5.8.

**Example.** A policy of 24 days up front is turned on in March 2027 for the 2027
leave year. Raj has approved leave from 22–31 Dec 2026 and 2 days in February
2027. The December days don't count. The February days do, so the balance is 22.
HR adds +3 for days carried over on paper, and it becomes 25.

## 13. Acceptance criteria

| Roadmap criterion | Where it is met | How to check |
|---|---|---|
| 1. Current and projected balance for any future date; a request that goes negative is blocked or flagged, per policy | §5.3–5.6, S2, S3 | The §5.5 table gives 7, 12, 9 and 19. The May request is refused under "Block" and sent with a warning under "Flag". |
| 2. Requests go to the manager, or HR if there is none; nobody approves their own; the authz matrix covers it | §5.1, §5.2, §10, S4, S5 | Every row of the §5.1 case table, and every row and extra case in §10 |
| 3. Days exclude weekends and the location's holidays; half days or hours work | §5.7, S3, S9 | The §5.7 examples, the year-end example (4 + 3 days), and one Friday–Saturday weekend location |
| 4. A manager sees pending and approved leave on a team calendar before deciding | S4, S5, S6 | Decisions can only be made on S4, which shows both kinds for the dates requested |

UX items: U2 in §6, S1, S12–S14. U3 in S4 and S5. U4 in S3. U5 in the list
pattern, S7 and S11, and also Appraisals. U6 in §6 and S1.

### Existing documents that will need an update when this is built

- `contracts.md`: Leave rules 7 and 7a, Performance rule 3, Notice list access.
- ADR-0007 rule 8 (no business days, no overlap check) and ADR-0011 (who gets the
  "request sent" email).
- `csv-import.md` §4, if Q12 is accepted.

### Components

| Need | Existing | New |
|---|---|---|
| Forms, dialogs, lists | `ActionForm`, form fields, `ConfirmActionDialog`, `PageHeader`, `EmptyState`, `Card`, `Table`, `StatusPill`, `Tabs`, `NativeSelect`, `RadioGroup`, `Alert`, `Skeleton` | – |
| Dates | Native date input | – |
| List pattern | `Table`, `Input` | Pagination, sortable header, mobile card list |
| Calendar | `Table` | Team calendar (month and list) |
| Manager picker | – | Searchable select (shadcn combobox) |
| Weekend days | – | Checkbox (shadcn), if not already added |

## 14. Decisions (founder, 2026-12-24)

The founder accepted every default below on 2026-12-24, so none of these
questions is open. The first six change the data or the rules most.

| # | Question | Decision (the recommended default) | Why |
|---|---|---|---|
| 1 | Today a sole HR admin may approve their own leave (your ruling in #27). The roadmap says nobody can. Remove the exception? | **Yes, remove it.** They set a manager on their own record. | Meets criterion 2, and any two people are enough (§5.1). Past self-approvals stay marked. |
| 2 | Can HR decide a request that has a manager? | **Yes**, and it shows who decided. | Covers a manager who is away, without delegates. |
| 3 | What is the leave year? | **One for the organisation, starting in January.** HR can pick another month before balances start. | Fits most, and still allows April. Anniversary years would be more complex for everyone. |
| 4 | Is one policy per leave type enough? Part-time staff and other countries may differ. | **Yes for Bet 1.** HR corrects part-timers with a yearly adjustment. | The roadmap asks for policies per type. This is the default most likely to hurt a customer with many part-timers. |
| 5 | How does accrual work in detail? | **Credit on the 1st of the month; the hire month counts in full; exact to 2 decimals, no rounding up.** | Easy to explain, and the full allowance is usable in December. Some countries require rounding up; HR can adjust. |
| 6 | Carry-over: is a cap enough, and what about a negative balance? | **Cap only, no expiry date. A negative balance carries over in full.** | Matches the roadmap scope, and debt isn't silently forgiven. |
| 7 | What should a new policy do when a request goes below zero? | **Block**, and HR can switch it to flag. | The safer start. HR can still adjust a balance. |
| 8 | Can an employee cancel approved leave alone, before it starts? | **Yes**, and the approver is told. | Giving days back rarely needs permission. |
| 9 | After leave starts, who can change it? | **The approver or HR can end it early. Only HR can change finished leave.** | Protects the record, which may feed payroll. |
| 10 | If a holiday is added or removed after approval? | **Give days back automatically, never take any away.** | An approval is a promise. |
| 11 | Who sees what on the calendar? | **Colleagues with the same manager see names, dates and pending or approved, without the type. Managers also see type and reason for direct reports, including sick leave.** | Answers the complaint about hidden pending requests. Type can reveal health, so it stays with the approver. Check this against local privacy rules. |
| 12 | Should CSV import and export include manager (by employee number) and location? | **Yes, two optional columns.** This is outside the written Bet 1 scope. | Otherwise HR opens every record by hand to set up managers. |
| 13 | May employees see their own appraisals? Today they can't. | **Yes, but only ones recorded after this ships.** | U2 asks for it. Older ratings were written when they were private, and showing them can't be undone. |
| 14 | May an HR admin adjust their own balance? | **Only if they are the sole HR admin, and it is marked.** | Otherwise a sole HR admin could never get an opening balance. |
| 15 | On termination, what happens to approved future leave? | **Cancel it.** Today it stays approved. | It would show a former employee as away on the calendar. |
| 16 | Employees added by CSV import have no login, and the app has no screen to give them one. Fix this first? | **Yes, as a separate item before Bet 1.** Not designed here. | Without a login they can't request leave, and as managers their requests fall back to HR. |

Two smaller choices are built into the spec. Weekend days are set per location,
with Saturday and Sunday as the default, because the country list already includes
countries with other weekends. Individual working patterns are out, so someone who
works Monday to Wednesday is charged five days for a full week.
