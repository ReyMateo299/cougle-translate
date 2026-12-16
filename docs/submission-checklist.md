# Submission checklist

Tracks what is done and what is left before the Dec 17, 11:59 pm deadline. Presentation: Dec 16, 3 to 6 pm, 1230 TRNB. Requirements: [requirements.md](requirements.md). Last updated Dec 15, 2026 (night), after #25 merged.

## Required deliverables

| Deliverable | Where | Status |
|---|---|---|
| Architecture diagram | [architecture/README.md](architecture/README.md), [architecture.svg](architecture/architecture.svg) | Done (#16) |
| Scaling projection | [scaling-projection.md](scaling-projection.md) | Done (#21). Production diagram in #22 |
| Price estimates | [price-estimates.md](price-estimates.md), `scripts/price_model.py` | Merged (#20). NER cost added in #22, **waiting on Santiago** |
| Code, structured and documented | this public repo | Done. CI green on `main` |
| Demo script | [demo-script.md](demo-script.md) | In review (#23). Merge after #22 |
| Abstract (half page) | [abstract.md](abstract.md) | **Waiting on Suzana** (corrected draft sent) |
| Video, 3 to 5 min, for a CS student who has not taken ML | not in the repo | Clips A and C trimmed; B not yet trimmed. Voiceover by Suzana, then assemble |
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
| #22 | Production diagram, NER cost | Open, waiting on Santiago |
| #23 | Demo script | Open, merge after #22 (links to its files) |
| #25 | Doc fixes, handoff refresh, unused Terraform modules removed | **Merged** |
| #3 | Old project Gantt chart | Open. Matt is asking Andrew whether to merge or close |
| (to open) | Abstract | After Suzana approves |
| (this PR) | This checklist | Draft: keep open, merge at the end |

## To do before submitting

- [ ] Trim video B; send A, B and C to Suzana; assemble and check it runs 3 to 5 min
- [ ] Finish slides; export a PDF
- [ ] Decide where the video and slides live (the course says the group GitHub, but a video file should not be committed). **Add the final video and slides links to the README "Project deliverables" table** (two `TODO` rows)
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
