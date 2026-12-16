# Submission checklist

Tracks what is done and what is left before the Dec 17, 11:59 pm deadline. Presentation: Dec 16, 3 to 6 pm, 1230 TRNB. Requirements: [requirements.md](requirements.md). Last updated Dec 16, 2026 (morning), after #22, #23 and #25 merged; #26 and #27 open.

## Required deliverables

| Deliverable | Where | Status |
|---|---|---|
| Architecture diagram | [architecture/README.md](architecture/README.md), [architecture.svg](architecture/architecture.svg) | Done (#16) |
| Scaling projection | [scaling-projection.md](scaling-projection.md) | Done (#21, #22 adds the production diagram) |
| Price estimates | [price-estimates.md](price-estimates.md), `scripts/price_model.py` | Done (#20; NER cost added in #22, approved by Santiago) |
| Code, structured and documented | this public repo | Done. CI green on `main` |
| Demo script | [demo-script.md](demo-script.md) | Done (#23) |
| Abstract (half page) | [abstract.md](abstract.md) | **Waiting on Suzana** (corrected draft sent) |
| Video, 3 to 5 min, for a CS student who has not taken ML | Google Drive (link goes in the README table) | Edited (4:26) and voiced. **Full share link still to add to the README** |
| Prompt pipeline demo video (about 1:45, no narration) | Google Drive, linked in the README (#27) | Done. Goes in the slides |
| Presentation (slides) | not in the repo | In progress |

## System requirements

| Requirement | Evidence | Status |
|---|---|---|
| Data ingest through monitoring | OPUS EMEA, Glue, live API, CloudWatch | Built and run |
| Pipeline (prep, "training", evaluation, deployment) | Glue workflow; revision loop (Step Functions) | Built. Prompt versions instead of retraining (Dr. T confirmed) |
| Model Registry | SageMaker Model Registry, one package per prompt version | Built, shown in clip A |
| Vector Store | S3 Vectors translation memory | Built, shown in live demo |
| Model monitoring | CloudWatch by prompt version, 9 alarms, 2 dashboards | Built, shown in clip B |
| API Gateway | live API and decision API | Built |
| Unique service or approach | second model judges the first; LLM-rewritten prompt versions; human review labels; NER checks | Built |
| UI demo | `ui/index.html` | Built |
| Multiple AWS accounts | not required (Dr. T, Dec 15) | n/a |

## Pull requests

| PR | What | State |
|---|---|---|
| #22 | Production diagram, NER cost | **Merged** |
| #23 | Demo script | **Merged** |
| #25 | Doc fixes, handoff refresh, unused Terraform modules removed | **Merged** |
| #3 | Old project Gantt chart | Open. Matt is asking Andrew whether to merge or close |
| #26 | Decision-service open items, unauthenticated APIs documented | Open |
| #27 | Video links in the README and demo script | Draft: waiting for the full video link |
| (to open) | Abstract | After Suzana approves |
| (this PR) | This checklist | Draft: keep open, merge at the end |

## To do before submitting

- [x] Trim A, B and C; assemble both videos; voiceover for the full video
- [ ] Finish slides; export a PDF
- [x] Videos live on Google Drive, not in the repo (#27 adds the demo video link)
- [ ] Add the full video link and the slides link to the README "Project deliverables" table (two `TODO` rows)
- [ ] Put the prompt pipeline video in the slides
- [x] README: replaced "Jev" and "leaning Amazon Translate"; added a "Project deliverables" table (#25)
- [x] Architecture "Known limitations": end-to-end bullet corrected (#25)
- [x] `cdk/cdk.out.*` added to `.gitignore` (#25)
- [x] [handoff.md](handoff.md) refreshed (#25)
- [ ] Add the three open decision-service issues to the known limitations (`/judge` and `/decide` are unauthenticated; the revision loop does not read `labeled/human/`; the decision-service doc still says `/translate` calls `/judge` in one place), and send them to Andrew
- [x] Unused `iam`, `vpc`, `sagemaker` Terraform modules removed (#25)
- [ ] Optional: narrow the Glue managed policy; add a LICENSE

## Cost and cleanup (after the presentation)

- [ ] Destroy the GPU endpoint; `bash scripts/decider-down.sh` says nothing is billing
- [ ] Set `decision_model_expected = false` and apply (one alarm change)
- [ ] Rotate the reviewer passcode in SSM; delete Santiago's temporary-password file
- [ ] Keep the raw screen recording that shows the passcode (about 1:30 in the C clip) out of any shared folder
- [ ] Decide whether to destroy the Terraform dev stack after grading (everything else costs cents)
