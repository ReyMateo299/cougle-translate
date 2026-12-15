# Data

Source: [EMEA from OPUS](https://opus.nlpl.eu/datasets/EMEA), **v3**, English-Spanish ([TMX download](https://object.pouta.csc.fi/OPUS-EMEA/v3/tmx/en-es.tmx.gz), 23 MB gzipped, md5 `c662e4bf9f2a2b01c482aa7bab6989ec`). European Medicines Agency documents (product information and patient leaflets). Public; no patient data.

## Test set: `test/patient_instructions_100.tsv` (committed)

100 hand-checked pairs chosen to resemble patient-facing instructions. **Never use them for prompt writing or put them in the vector store.**

| Column | Meaning |
|---|---|
| `id` | `pi-001` to `pi-100` |
| `emea_clean_row` | Row of the pair in the cleaned corpus (`clean/english.txt`, 0-based) |
| `type` | `instruction` (90) or `information` (10) |
| `en`, `es` | The English source and its reference Spanish translation |

- Chosen from 200 random regex-matched candidates (seed 479). Rejected: 41 fragments, 28 duplicates, 17 not patient-facing, 13 misaligned, 1 not needed.
- Median 16.5 English words (3 to 67). 42 contain a negation, 22 a number: the raw material for injected errors.
- All 100 are correct translations. Broken copies (changed dose, dropped "not", swapped drug name) still need to be made to test the decision model.

## Cleaned corpus: `clean/` (committed)

173,866 pairs (`clean/english.txt` and `clean/spanish.txt`, line-aligned, 42 MB), from 366,769 raw pairs, made by `cleaner.py`. **It still contains the 100 test pairs** (at their `emea_clean_row`); remove them, and their near-duplicates, before using it for prompt examples or the vector store. The pipeline will copy it to the S3 data bucket.

To regenerate (standard library only, Python 3.9+):

```bash
python data/ingest_emea.py --output_path data/raw/en-es.tmx.gz
python data/cleaner.py --input_path data/raw/en-es.tmx.gz --output_prefix data/clean/
```

Both scripts also run as AWS Glue Python shell jobs with `s3://` paths; see [In AWS](#in-aws-glue-workflow) below. `cleaner.py` also writes `stats.json` with the pair count after each step. Checksums (`md5`) of the committed files, reproduced exactly by the scripts above on Dec 14, 2026:

- `clean/english.txt`: `d6f7a4a87fbe63e4d9249cefbbbc7888`
- `clean/spanish.txt`: `9815a71cfd7fa01ef89a97a32b6f9f70`

The cleaner drops cropped sentences, page numbers, watermarks and footers, off-domain text (veterinary, administrative), duplicates, non-text, unbalanced brackets, very short or long pairs, and pairs whose lengths don't match.

## Labeled examples: `labeled/` (committed)

Snapshot of the labeled set used in the first live session (2026-12-15) to score decision-model
prompt versions. Built by `python -m evaluation.labeled.build_labeled_set` (Amazon Translate on, no
LLM-made rows: Claude was not yet available in the team account). One JSON object per line:

| Field | Meaning |
|---|---|
| `id` | `<origin>-<row>` for a correct pair, plus `-<error_type>`/`-llm-` suffixes for broken copies |
| `origin` | `emea`, `rx` (prescription dataset), `notes` (patient notes), `test100` (held-out test pairs, test split only) |
| `source`, `translation`, `target_lang` | English source, Spanish translation (correct or broken), `es` |
| `has_error`, `error_type` | `false`/`null` for a correct pair; otherwise `dose_number`, `negation_action`, `omission` or `drug_name` |
| `injected_by` | `rule` (inject.py) or `llm` |
| `split` | `dev` (tune and rewrite) or `test` (acceptance only; never shown to the LLM) |

| Split | Rows | Correct | dose_number | negation_action | omission | drug_name |
|---|---|---|---|---|---|---|
| `dev.jsonl` | 716 | 277 | 133 | 152 | 122 | 32 |
| `test.jsonl` | 496 | 210 | 72 | 116 | 77 | 21 |

Every copy of a sentence is in the same split. Known label noise: a few rule-made `negation_action`
rows are timing changes (morning to night), and some short omissions drop non-clinical text. The
service reads its copy from `s3://<BucketName>/labeled/`; rebuild and upload with `--bucket`.

## Known limitations

- **Near-duplicates.** EMEA repeats the same leaflet sentences across hundreds of drugs, so near-copies of most test sentences are in the corpus. Before using the corpus for the vector store or prompt examples, remove near-duplicates of the test set, not only exact matches, or scores will be inflated.
- **Some veterinary text remains.** The off-domain filter is keyword-based (it misses "dogs" and "animal").
- **About 5% of pairs are harmful**, mostly misaligned, estimated by hand review before the final filters.
- **Leaflets are not discharge instructions.** The test set is in the leaflet style; treat results as in-domain, not as proof the system works on real discharge notes.

## In AWS: Glue workflow

Terraform (`infrastructure/modules/glue`) uploads both scripts to `artifacts/glue/` and creates a Glue workflow that runs them in order:

1. **`cougle-translate-dev-ingest-emea`** downloads EMEA v3 from OPUS, checks its MD5 and writes `raw/emea/en-es.tmx.gz`.
2. **`cougle-translate-dev-clean-emea`** runs once ingest succeeds, and writes `english.txt`, `spanish.txt` and `stats.json` to `processed/emea/`.

```bash
aws glue start-workflow-run --name cougle-translate-dev-emea-data-prep
aws glue get-workflow-runs --name cougle-translate-dev-emea-data-prep --max-results 1 \
  --query 'Runs[0].[Status,Statistics]'
```

**Cost:** Glue Python shell is $0.44 per DPU-hour, billed per second with a 1-minute minimum. Ingest uses 1/16 DPU and clean uses 1 DPU, so a full run costs about $0.01. Nothing is billed between runs.

To check a run, compare the output with the committed files: `aws s3 cp s3://<data bucket>/processed/emea/english.txt - | md5` should print `d6f7a4a87fbe63e4d9249cefbbbc7888`.
