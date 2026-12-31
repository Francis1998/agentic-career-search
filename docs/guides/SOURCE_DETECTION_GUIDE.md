# Add a company by pasting its careers link

A source needs a `source_type` (which of the 119 adapters reads the board) and a `base_url` in
the form that adapter expects. `POST /source-configs/detect` works both out from a link you
already have: the company's job board, or any single job on it.

An *applicant-tracking system* (ATS) is the product a company uses to publish jobs and collect
applications, for example Greenhouse, Lever or Workday. Many of them host the board on their own
domain, so the link says which one it is.

The endpoint reads the link as text. It makes no request to it, so the answer is immediate and a
hostile link cannot make the server call anything. It creates nothing.

![Pasted links are turned into a Greenhouse source, a Workday board, a SmartRecruiters board with a warning, and two honest refusals](../../assets/demo/source-detection.gif)

## Try it without a server

```bash
uv sync --extra dev --frozen
uv run --offline --frozen python scripts/demo_source_detection.py
```

The script calls the real API routes in process, on an empty in-memory database. The
[transcript](SOURCE_DETECTION_DEMO_TRANSCRIPT.txt) and the GIF above are its output; `--render`
regenerates both.

## Add a source in two calls

Start the API (see [QUICKSTART.md](../../QUICKSTART.md)), then paste a link:

```bash
curl -sS localhost:8000/source-configs/detect -H 'content-type: application/json' \
  -d '{"url": "https://boards.greenhouse.io/acme/jobs/123?gh_src=newsletter"}' > found.json
```

```json
{
  "status": "detected",
  "message": "This board runs on Greenhouse. Send create_body to POST /source-configs.",
  "candidates": [
    {
      "source_type": "greenhouse",
      "system": "Greenhouse",
      "base_url": "https://boards.greenhouse.io/acme",
      "suggested_name": "acme",
      "decided_by": [
        {"part": "host", "value": "boards.greenhouse.io", "meaning": "board host of Greenhouse"},
        {"part": "path", "value": "acme", "meaning": "names the company"}
      ],
      "warning": null,
      "existing_sources": [],
      "create_body": {
        "name": "acme",
        "source_type": "greenhouse",
        "base_url": "https://boards.greenhouse.io/acme"
      }
    }
  ]
}
```

Check that `decided_by` names the company you meant, then send `create_body` as it is:

```bash
jq -e '.candidates[0].create_body' found.json \
  | curl -sS localhost:8000/source-configs -H 'content-type: application/json' -d @-
```

## Read the answer

| Field | Meaning |
|---|---|
| `status` | `detected`: one board. `ambiguous`: the link names more than one, choose. `not_detected`: none; `message` says why |
| `candidates[].decided_by` | The parts of the link that were used: the host, and the part of the host, path or query that names the company |
| `candidates[].suggested_name` | The company as written in the link. If a source has that name, the source type and then a number are added |
| `candidates[].warning` | What to know before you rely on the adapter, or `null`. See the last column of the [table](#recognised-systems) |
| `candidates[].existing_sources` | Sources that already read this board, with `id`, `name` and `enabled` |
| `candidates[].create_body` | Body for `POST /source-configs`; `null` if the board is already configured |

**Ambiguous links.** A Greenhouse link can name a company in its path and another one in the
`for` parameter that embedded boards use. Both are returned: the one in the path first, because
that is the page the link opens, then the `for` values in the order of the link.

**Already configured.** Two addresses of one board count as the same:
`boards.greenhouse.io/acme`, `job-boards.greenhouse.io/ACME` and
`boards.greenhouse.io/embed/job_board?for=acme`, or a Workday site with and without `/en-US`.
The EU hosts of Greenhouse and Lever are separate boards. Only sources with the same
`source_type` are compared, and each source counts as one board: the one its address opens. A
source stored as `job-boards.greenhouse.io/gitlab?for=discord` reads GitLab, so Discord is still
free to add. A stored address of a single job or of a filtered list also counts as its board. If
such a source finds too little, set the `base_url` from the answer with
`PATCH /source-configs/{id}`.

**Refused links.** `422` with type `link_invalid` for anything that is not a plain public web
link: another scheme than `http(s)`, a user name or password, a port, spaces or control
characters, a `.` or `..` part in the path (also percent-encoded), or more than 2048 characters.
No `422` of this endpoint repeats what was sent.

## Recognised systems

This table is checked against the code by `tests/unit/test_source_detection.py`. For every row the
test also gives the detected `base_url` to the adapter that a run would use, with a fake network,
and checks the request it sends and that it returns the job the link was for.

| System | `source_type` | Board address | Adapter finds jobs |
|---|---|---|---|
| Greenhouse | `greenhouse` | `https://job-boards.greenhouse.io/{company}` | yes |
| Lever | `lever` | `https://jobs.lever.co/{company}` | yes |
| Ashby | `ashby` | `https://jobs.ashbyhq.com/{company}` | yes |
| Workday | `workday` | `https://{company}.wd5.myworkdayjobs.com/en-US/{site}` | yes |
| Workable | `workable` | `https://apply.workable.com/{company}` | yes |
| SmartRecruiters | `smartrecruiters` | `https://jobs.smartrecruiters.com/{company}` | rarely |
| Recruitee | `recruitee` | `https://{company}.recruitee.com/` | yes |
| Teamtailor | `teamtailor` | `https://{company}.teamtailor.com/jobs` | yes |
| Personio | `personio` | `https://{company}.jobs.personio.de/` | yes |
| BambooHR | `bamboohr` | `https://{company}.bamboohr.com/careers` | yes |
| Jobvite | `jobvite` | `https://jobs.jobvite.com/{company}` | yes |
| iCIMS | `icims` | `https://careers-{company}.icims.com/jobs/search` | unconfirmed |
| Oracle Taleo | `oracle_taleo` | `https://{company}.taleo.net/careersection/{section}/jobsearch.ftl` | rarely |
| JazzHR | `jazzhr` | `https://{company}.applytojob.com/apply` | yes |
| Breezy HR | `breezyhr` | `https://{company}.breezy.hr/` | yes |
| Zoho Recruit | `zoho_recruit` | `https://{company}.zohorecruit.com/jobs/Careers` | rarely |
| Freshteam | `freshteam` | `https://{company}.freshteam.com/jobs` | yes |
| Rippling | `rippling` | `https://ats.rippling.com/{company}/jobs` | rarely |
| Pinpoint | `pinpoint` | `https://{company}.pinpointhq.com/` | rarely |
| Comeet | `comeet` | `https://www.comeet.com/jobs/{company}/{company id}` | rarely |
| Gem | `gem` | `https://jobs.gem.com/{company}` | rarely |
| Eightfold | `eightfold` | `https://{company}.eightfold.ai/careers` | rarely |
| JobScore | `jobscore` | `https://careers.jobscore.com/careers/{company}` | yes |
| softgarden | `softgarden` | `https://{company}.softgarden.io/` | yes |
| ApplicantPro | `applicantpro` | `https://{company}.applicantpro.com/jobs/` | rarely |
| CareerPlug | `careerplug` | `https://{company}.careerplug.com/jobs/` | yes |

Links to a single job, to its application form and with a language in the path work too.
SmartRecruiters is also recognised on `careers.smartrecruiters.com`, Personio on
`jobs.personio.com`, Comeet on `www.comeet.co`, and Greenhouse and Lever on their EU hosts.

**"Adapter finds jobs"** is about the adapter, not about the link. We ran the adapters on public
boards on 2026-12-31:

- `yes`: it returned jobs on at least one board of that system. JazzHR did so on one of four
  and Workable on one of three; the others may have had no openings. Ashby and Workable build their
  pages in the browser too, but their adapters then ask the vendor's
  [public list of jobs](../SUPPORTED_SOURCES.md#descriptions).
- `rarely`: on most boards it returned none. These adapters look for job links in the page's HTML,
  and on these boards the HTML held none, usually because the list is built in the browser.
  Gem (2 boards), Eightfold (3), Pinpoint (1), Comeet (2), Oracle Taleo
  (3), Zoho Recruit (4), ApplicantPro (4) and Rippling (2) returned no jobs at all. SmartRecruiters
  returned jobs on 2 of 5 boards.
- `unconfirmed`: no board could be read. iCIMS hosts did not resolve on our network, so only the
  adapter's code and tests back this address.

The answer carries a `warning` for `rarely` and `unconfirmed`. The adapters may improve; the first
run shows what is true for your board.

So look at the first run of a new source: `GET /jobs?source_config_id=ID`.

## Not recognised

For these source types the endpoint gives no answer. Create the source by hand; the
[list of adapters](../SUPPORTED_SOURCES.md) links their guides.

**Search sites and communities.** They list jobs of many companies, so a link names no company
board: `aijobs`, `angellist`, `arcdev`, `authenticjobs`, `builtin`, `careerbuilder`, `cryptojobs`,
`dice`, `dynamitejobs`, `eurotechjobs`, `flexjobs`, `fourdayweek`, `glassdoor`, `handshake`,
`himalayas`, `indeed`, `jobgether`, `jobspresso`, `jooble`, `justremote`, `levelsfyi`, `monster`,
`naukri`, `nodesk`, `nofluffjobs`, `otta`, `pangian`, `powertofly`, `pythonjobs`, `reed`,
`remoteco`, `remoteleaf`, `remoteok`, `remotive`, `seek`, `simplyhired`, `themuse`, `totaljobs`,
`welcometothejungle`, `wellfound`, `weworkremotely`, `workatastartup`, `workingnomads`,
`workintheopen`, `ziprecruiter`.

**The link is not enough.** `successfactors` names the company only in the query string, which this
endpoint does not keep. `jsonld` reads any site, so no address belongs to it.

**Not confirmed.** For these systems we could not confirm one board address that both the adapter
and real job links agree on, or companies mostly run them on their own domain: `adp`,
`applicantstack`, `applied`, `avature`, `beamery`, `brassring`, `bullhorn`, `catsone`, `ceipal`,
`clearcompany`, `cornerstone`, `crelate`, `dayforce`, `dover`, `eploy`, `factorial`, `fountain`,
`hibob`, `hireez`, `hireology`, `hirevue`, `homerun`, `jibe`, `jobadder`, `jobdiva`, `jobylon`,
`join`, `loxo`, `manatal`, `pageup`, `paradox`, `paycom`, `paylocity`, `pcrecruiter`, `phenom`,
`polymer`, `radancy`, `recruitcrm`, `recruiterflow`, `silkroad`, `talentlyft`, `trackerrms`,
`tribepad`, `ukg`, `vincere`, `yello`.

## The company uses its own domain

`https://careers.acme.com/jobs/42` does not say which system runs the site, and the endpoint does
not guess. Find the board behind it by hand:

1. Open one job and press *Apply*. The address bar often changes to the board, for example to
   `jobs.lever.co/acme/...`. Paste that link.
2. If it does not, view the page source and search for the hosts in the table above, such as
   `greenhouse.io`, `lever.co`, `ashbyhq.com` or `myworkdayjobs.com`. An embedded Greenhouse board
   shows up as `boards.greenhouse.io/embed/job_board/js?for=acme`; paste that. A `gh_jid=` in the
   job links is a sign of Greenhouse.
3. If nothing matches, search the page source of one job for `"JobPosting"`. If it is there, the
   `jsonld` adapter may be able to read the site: create the source by hand with
   `"source_type": "jsonld"` and the address of the page that lists the jobs.

## Privacy and safety

- The query string and the part after `#` are dropped. They are not returned, stored or logged,
  because they can hold tokens. The only value read from the query string is Greenhouse's `for`,
  the public name of an embedded board.
- The link is sent in the request body, so it does not appear in the server's access log.
- A host must equal a board host, or be one label below a known domain.
  `boards.greenhouse.io.evil.com`, `evilrecruitee.com`, IP addresses and hosts with letters from
  another alphabet are not recognised.
- A vendor's own services (`marketplace.bamboohr.com`) and pages that are no careers pages
  (`acme.bamboohr.com/login.php`) are not taken for a company board. A job id where the company
  should be, as in `jobs.lever.co/3681317a-.../apply`, is not taken for a company.
- Percent-encoding in the path is decoded once. A company name that hides a slash, another
  encoding or a control character is not used.
- The answer always uses `https`.

## Limits

- A recognised address is not proof that the board exists. The endpoint cannot know without a
  request; the first run shows it.
- Filters in the link, such as a department or a location, are dropped. The source reads the whole
  board.
- Company names longer than 80 characters are not used, nor are names with letters outside ASCII.
- Workday's other host, `myworkdaysite.com`, is not recognised because the adapter accepts only
  `myworkdayjobs.com`. Zoho Recruit is recognised on `zohorecruit.com` only, with the default portal
  name `Careers`; `/jobs/{name}` is read as a job link if the name holds a digit.
- The list of vendor services cannot be complete, so check `decided_by` before you create a
  source.
- Links that wrap another link, such as a click tracker in an e-mail, are not followed. Open them
  and paste the address you end up on.
- If two people add a source at the same time, the suggested name can be taken by then.
  `POST /source-configs` then answers `409`; ask again.
