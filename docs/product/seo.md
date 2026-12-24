# SEO plan

How people find this repository, and what is left to do. Facts are from
2026-12-24 unless a line says otherwise.

GitHub search matches a repository's name, description and topics by default,
[not its README](https://docs.github.com/en/search-github/searching-on-github/searching-for-repositories).
How much the changes below help is a guess until we recheck.

## Done

- [x] README rewritten (#87)
- [x] Banner and link-preview image made (#85)
- [x] Description set: "Self-hosted HR software (HRMS) for small and mid-sized
  teams: employees, leave, appraisals, notices, CSV import and audit log. Runs on
  Docker and PostgreSQL."
- [x] 20 topics set: audit-log, better-auth, docker, employee-management,
  employee-management-system, hr, hr-management, hr-management-system, hris, hrms,
  human-resources, leave-management, leave-management-system, nextjs, postgresql,
  prisma, self-hosted, source-available, tailwindcss, typescript. Dropped:
  notice-panel, web-application, nodejs, role-based-access.

## To do (founder), in order

- [ ] Upload `docs/images/social-preview.png` under Settings > General > Social
  preview.
- [ ] List on [AlternativeTo](https://alternativeto.net/faq/). Developers may add
  their own apps. Don't tick Open Source.
- [ ] Post on r/selfhosted. Read the live rules first: new projects may be allowed
  only in a megathread.
- [ ] Post a [Show HN](https://news.ycombinator.com/showhn.html).
- [ ] Submit to the [awesome-selfhosted](https://github.com/awesome-selfhosted/awesome-selfhosted-data)
  non-free list, not before 6 April 2027 (projects must be four months old). A
  human must submit it. It is unclear whether MITNC-1.0 is accepted.

## Wording rules

- Say "source-available", never "open source".
- Mention only features that have been released.
- No fake stars, bought links or spam.

## Recheck

- [ ] About a month after the changes (late January 2027)
- [ ] After each listing above

Run this once per query, changing the text after `q=`. It prints our position in
the top 100, or nothing if we are not there. It works in PowerShell and Git Bash;
`205821549` is this repository's GitHub id.

```sh
gh api -X GET search/repositories -f "q=self-hosted hr" -F per_page=100 --jq '.items | to_entries[] | select(.value.id == 205821549) | .key + 1'
```

"Before" and "After" are both 2026-12-24, before and after the description and
topic changes. A dash means not in the top 100.

| Query | Before | After | Date: | Date: |
| --- | --- | --- | --- | --- |
| hr management system nextjs | 1 | 1 | | |
| leave management system docker | 1 | 1 | | |
| employee management self-hosted | 2 | 2 | | |
| self-hosted hr | 12 | 12 | | |
| hr management system | 40 | 40 | | |
| self hosted hrms | – | 6 | | |
| hr software self-hosted | – | 1 | | |
| hris | – | – | | |
| Stars | 11 | 11 | | |
| Views, last 14 days | | | | |
| Unique visitors, last 14 days | | | | |

Views and visitors are under Insights > Traffic. GitHub keeps only 14 days, so
note them each time.

Web search: two generic searches didn't show the repository, and a name search
showed only the old uts58 URL. Try these again too.

## When the Python/Keycloak release ships

- [ ] Update the README, description and topics. `better-auth` and `prisma` will
  no longer apply.
