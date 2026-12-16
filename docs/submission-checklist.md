# Submission checklist

Tracks what is done and what is left before the Dec 17, 11:59 pm deadline. Presentation: Dec 16, 3 to 6 pm, 1230 TRNB. Requirements: [requirements.md](requirements.md). Last updated Dec 16, 2026 (afternoon), after #26 to #31 merged; #32 open.

## Required deliverables

| Deliverable | Where | Status |
|---|---|---|
| Architecture diagram | [architecture/README.md](architecture/README.md), [architecture.drawio.svg](architecture/architecture.drawio.svg) | Done (#16; redrawn with official AWS icons in #29) |
| Scaling projection | [scaling-projection.md](scaling-projection.md) | Done (#21, #22 adds the production diagram) |
| Price estimates | [price-estimates.md](price-estimates.md), `scripts/price_model.py` | Done (#20; NER cost added in #22, approved by Santiago) |
| Code, structured and documented | this public repo | Done. CI green on `main` |
| Demo script | [demo-script.md](demo-script.md) | Done (#23; matched to the live demo slide in #31) |
| Abstract (half page) | [abstract.md](abstract.md) | **Waiting on Suzana** (corrected draft sent) |
| Video, 3 to 5 min, for a CS student who has not taken ML | Google Drive (link goes in the README table) | Edited (4:26), voiced, on Drive; linked in the README (#27) |
| Prompt pipeline demo video (about 1:45, no narration) | Google Drive, linked in the README (#27) | Done. Goes in the slides |
| Presentation (slides) | Google Slides, linked in the README (#27) | In progress |
| Grader guide (extra) | [grader-guide.md](grader-guide.md): each requirement mapped to its files | Done (#28) |
| Evaluation on 20 synthetic notes (extra) | `data/processed/evaluation_gemini_20/` | Done (#30, Suzana). Marked synthetic in #32 |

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
| #3 | Old project Gantt chart | **Closed** (Andrew agreed; the one needed doc change went into #26) |
| #26 | Decision-service open items, unauthenticated APIs documented | **Merged** |
| #27 | Video and slides links in the README | **Merged** |
| #28 | Grader guide | **Merged** |
| #29 | Architecture diagram redrawn in draw.io with AWS icons; old `architecture.svg` removed | **Merged** |
| #30 | Evaluation on 20 synthetic notes (Suzana) | **Merged** |
| #31 | Demo script matched to the live demo slide | **Merged** |
| #32 | README saying the evaluation data is synthetic | Open |
| (to open) | Abstract | After Suzana approves |
| (this PR) | This checklist | Draft: keep open, merge at the end |

## To do before submitting

- [x] Trim A, B and C; assemble both videos; voiceover for the full video
- [ ] Finish slides; export a PDF
- [x] Videos live on Google Drive, not in the repo (#27 adds the demo video link)
- [x] Both video links in the README (#27)
- [x] Slides link in the README (#27)
- [ ] Put the prompt pipeline video in the slides
- [x] README: replaced "Jev" and "leaning Amazon Translate"; added a "Project deliverables" table (#25)
- [x] Architecture "Known limitations": end-to-end bullet corrected (#25)
- [x] `cdk/cdk.out.*` added to `.gitignore` (#25)
- [x] [handoff.md](handoff.md) refreshed (#25)
- [x] Decision-service issues: unauthenticated APIs added to the known limitations and the decision-service doc corrected (#26); Andrew agreed to leave the revision loop as is; PR #3 closed
- [x] Architecture diagram redrawn with official AWS icons (#29)
- [ ] Mark the Gemini evaluation data as synthetic (#32)
- [ ] Dry run of the live demo with the GPU up: the 62 and 52 sentences and the clean sentence have not been run on v4 (#31)
- [x] Unused `iam`, `vpc`, `sagemaker` Terraform modules removed (#25)
- [ ] Optional: narrow the Glue managed policy; add a LICENSE

## Cost and cleanup (after the presentation)

- [ ] Destroy the GPU endpoint; `bash scripts/decider-down.sh` says nothing is billing
- [ ] Set `decision_model_expected = false` and apply (one alarm change)
- [ ] Rotate the reviewer passcode in SSM; delete Santiago's temporary-password file
- [ ] Keep the raw screen recording that shows the passcode (about 1:30 in the C clip) out of any shared folder
- [ ] Decide whether to destroy the Terraform dev stack after grading (everything else costs cents)
