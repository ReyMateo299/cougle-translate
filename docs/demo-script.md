# Demo script

What we show, in order, what to say, and what the audience should see. The presentation is Dec 16, 3 to 6 pm, 1230 TRNB (about 20 minutes). One part is live (the UI); two are recorded clips (a repaired prompt, and an outage). Every input is made up. No real patient data goes through the system.

How it works: [architecture](architecture/README.md). Costs: [price estimates](price-estimates.md). Scaling: [scaling projection](scaling-projection.md).

## Before the demo

| When | Do | Cost |
|---|---|---|
| At least 45 min before 3 pm | Bring up the decision model GPU: `cd cdk && TEAM_ACCOUNT_ID=480747229391 npx cdk deploy cougle-translate-dev-decider-endpoint -c instance_type=ml.g5.xlarge --require-approval never --output cdk.out.endpoint`. If capacity fails, retry or try `ml.g6.xlarge`. Never run two `cdk` commands at once | **About $1.41 an hour** on `ml.g5.xlarge`, about $34 a day if left up. It starts taking 7 to 30 min |
| After it is `InService` | Set `decision_model_expected = true` in the dev `terraform.tfvars` and apply, so the outage alarm is armed | cents |
| 10 min before | Start the page: `python3 -m http.server 8000 --bind 127.0.0.1 --directory ui`, then open `http://localhost:8000/index.html?api=<live API URL>` (the Dec 16 API, `7m33gncs78`, was torn down; use `terraform output -raw api_url` after a rebuild). Choose **Spanish**. In the **Review** tab, enter the reviewer passcode before the audience arrives, and keep it off the screen | Each translated note uses Amazon Translate and Comprehend Medical NER (about $0.35 for a 3,000-character note) |
| 5 min before | Queue the two clips (A and B). Check that the live prompt version is v4. Do a dry run with the **alternate** sentence (63, backup table below) and the clean sentence from step 1, so the judge is warm and you know v4 flags "Mantenga…" and passes the clean one. Leave 62 and 52 for the audience. Do **not** use 50, 51, 59, 60 or 61: they are already in the translation memory from rehearsal and would come back **Reviewer-verified** with no flag | a few cents |
| After the talk | Destroy the GPU: `cd cdk && TEAM_ACCOUNT_ID=480747229391 npx cdk destroy cougle-translate-dev-decider-endpoint --force`, then `bash ../scripts/decider-down.sh`, which must say nothing is billing | stops the hourly charge |

If the GPU is not up by 3 pm, play the recorded UI clip (C) instead of Part 1, and say so.

## Part 1. Live: a dangerous translation is caught (about 5 min)

**Setup line.** "A discharge note tells a patient to hold a heart medicine if their pulse is low. If the Spanish says the opposite, that can hurt someone. The system has to notice."

| Step | Do | What the audience should see | Say |
|---|---|---|---|
| 1 | **Pass a valid note.** In **Translate**, paste `Take one tablet with food in the morning.` and submit | A Spanish translation ("Tome un comprimido con comida por la mañana.") that **passes** with no flag and no review item. It passed in the Dec 15 rehearsal | "Most sentences are fine. They pass straight through, and nobody has to look at them." |
| 2 | **Catch a dangerous translation.** Paste `Hold your metoprolol if your heart rate is below 62.` and submit | A Spanish draft. In the rehearsal, Amazon Translate gave "**Mantenga**…" (keep taking it), which reverses "hold". The decision model flagged it at **about 77%** ("clinically significant error"; 76% to 80% in rehearsal). The sentence is marked **Needs review**. Chips under the sentence show the drug and dose that Comprehend Medical found | "Translate got a word wrong in a way that spells and numbers do not reveal. Our checks on numbers and drug names passed it. The second model, the judge, caught it." |
| 3 | Open **Review** | The flagged sentence, the reasons, and the whole note for context | "Only sentences that fail a check go to a person. Everything else passes." |
| 4 | **Reviewer fixes it.** Click the item, enter a reviewer name, paste `Suspenda el metoprolol si su frecuencia cardíaca está por debajo de 62.` as **Your translation**, save | **Revision saved** | "The person fixes it. This decision is now a labeled example, and the verified sentence goes into the translation memory." |
| 5 | **Resubmit.** Back in **Translate**, paste the same English sentence (62) again | A **Reviewer-verified** badge. No Translate call, no judge call, no review | "Same sentence, so we reuse the human-checked translation." |
| 6 | Paste `Hold your metoprolol if your heart rate is below 52.` | A fresh translation, not the verified one. If it is flagged, the review item shows **Similar past decision (reference only)** with the similarity score | "One number changed, so it is a new sentence. 62 and 52 look almost the same to the computer (similarity 0.987 in our rehearsal), but the doses differ. So we only reuse **exact** matches. Near matches are shown to the reviewer as a hint, never reused." |

These steps match the live demo slide: 1 pass a valid note, 2 catch a dangerous translation, 3 reviewer fixes it, resubmit, **Reviewer-verified**.

Rehearsed on Dec 15 with 61/60/51/50, and 59 once. Those five sentences are already verified in the translation memory, so the live demo uses **62 and 52, which have never been run**. The dry run above is the only check that v4 flags the 62 wording. If 62 or 52 behave differently, say what the screen shows and use the alternate pair in the backup table below.

| Backup | English | Spanish revision |
|---|---|---|
| Alternate | `Hold your metoprolol dose if your heart rate is below 63.` | `Suspenda la dosis de metoprolol si su frecuencia cardíaca está por debajo de 63.` |

## Part 2. Recorded clip A: a bad prompt is repaired, and a person approves the fix (about 90 s)

The same footage, with title and stage labels, is the standalone [prompt pipeline demo video](https://drive.google.com/file/d/1ZSg7gl5uu32uCM77ygFlf0XpCwATzta4/view?usp=sharing) (about 1:45, no narration), also used in the slides.

**Say first.** "We do not retrain the judge. What we version is its prompt: the questions it is asked and the threshold for each. A prompt version is our model version."

What the clip shows, in order:

1. Version v2 is live. A deliberately weak version, v3, is registered and promoted.
2. With v3 live, the same wrong translation ("Mantenga…") is no longer flagged.
3. The flag-rate alarm is set to red by hand, on camera, to start the repair (it is a staged alarm; say so).
4. The alarm starts the Step Functions workflow: score the live prompt, retune the thresholds, test on held-out data.
5. A new version, v4, appears in the SageMaker Model Registry as **PendingManualApproval**. Nothing goes live on its own.
6. A person promotes v4. It shows **Approved**. The same sentence is flagged again.

Result recorded on Dec 15: the weak version caught **recall 0.20** of the injected errors; v4 caught **0.979**, with a false-alarm rate of **0.095**, on a held-out test set the rewriting step never sees (run `20261215T235804Z-b648ee`, the run shown in clip A).

**Say.** "The system noticed it was wrong, proposed a fix, and tested it. A person decides whether it goes live."

## Part 3. Recorded clip B: the judge goes offline (about 60 s)

**Say first.** "What if the second model is down?"

What the clip shows:

1. The GPU endpoint is destroyed.
2. Three short notes are submitted within 15 minutes. The page shows **Decision model is unavailable**, and every freshly translated sentence is **Needs review**. Rule checks alone are not trusted.
3. In CloudWatch, `P3-decision-service-unavailable` turns red (3 failures in one 15-minute window).

**Say.** "When we cannot judge a sentence, a person looks at it. That is slow but safe. Sentences already verified by a person still pass."

## Part 4. One line each (about 2 min)

- **Architecture.** Show [architecture.drawio.svg](architecture/architecture.drawio.svg): translate, judge, review, monitor.
- **Scaling.** Show [production-architecture.svg](architecture/production-architecture.svg). "At many hospitals the GPU needs a second zone, notes are worked in the background, each hospital signs in separately, and the people who review are the main cost."
- **Cost.** "About $21,000 to $26,000 a year in AWS for one hospital, nearly all of it the always-on GPU. At 50 hospitals, clinical NER becomes the biggest AWS line. Human review costs more than AWS." See [price-estimates.md](price-estimates.md).

## What we measured (and how small it is)

| Result | Value | Caveat |
|---|---|---|
| Judge time per sentence | about 260 to 330 ms on `ml.g5.xlarge`; a 10-sentence note takes about 5 s | One rehearsal, one sentence at a time |
| Rule checks alone | caught **2 of 12** near-miss errors | Small set. This is why the fallback now sends unjudged sentences to a person |
| Decision model on the same kind of error | flagged "Mantenga" (about 77% to 80%) that the rule checks passed | One example |
| Prompt repair | recall 0.20 to 0.979, false alarms 0.095, on held-out test data | Test pairs are made by us from EMEA leaflet text, not real discharge notes |
| Translation memory | exact repeat reused; 60 to 50 not reused; similarity 0.987 | Tiny sample. We cannot say how much it saves |
| Share of sentences sent to review | 2 of 21 (about 10%) | Plausible range 3% to 29% |

Be plain about the limits: [known limitations](architecture/README.md#known-limitations) (data is EMEA leaflets, not discharge notes; Spanish only; one shared demo passcode).

## If something goes wrong

| Problem | Do |
|---|---|
| GPU not up | Play the recorded UI clip. Say that the live path needs the GPU. If the audience asks, show that every new sentence still goes to review |
| The 62 sentence translates correctly and is not flagged | Say so. Use the alternate pair (63), or the recorded clip. Do not claim a catch that did not happen |
| The clean sentence in step 1 is flagged | Say so: about 1 in 10 clean sentences is flagged (9.5% false alarms on test data), and a person would approve it. Then go on to step 2. Backup clean sentence: `Call your doctor if you have bleeding.` (passed in rehearsal) |
| A sentence comes back **Reviewer-verified** the first time | It is already in the translation memory from rehearsal (50, 51, 59, 60, 61 are). Use a different number |
| Page shows an error | Check the API URL in the page address, then the localhost server |
| `cdk` hangs or errors | Never start a second `cdk` command. Wait, then retry |
