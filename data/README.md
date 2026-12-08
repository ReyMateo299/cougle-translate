# Data

Source: [EMEA from OPUS](https://opus.nlpl.eu/datasets/EMEA), English-Spanish. European Medicines Agency documents (product information and patient leaflets). Public; no patient data.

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

To regenerate: download the TMX from OPUS into `raw/`, then run `python cleaner.py` from this folder. Checksums (`md5`) of the committed files:

- `clean/english.txt`: `d6f7a4a87fbe63e4d9249cefbbbc7888`
- `clean/spanish.txt`: `9815a71cfd7fa01ef89a97a32b6f9f70`

The cleaner drops cropped sentences, page numbers, watermarks and footers, off-domain text (veterinary, administrative), duplicates, non-text, unbalanced brackets, very short or long pairs, and pairs whose lengths don't match.

## Known limitations

- **Near-duplicates.** EMEA repeats the same leaflet sentences across hundreds of drugs, so near-copies of most test sentences are in the corpus. Before using the corpus for the vector store or prompt examples, remove near-duplicates of the test set, not only exact matches, or scores will be inflated.
- **Some veterinary text remains.** The off-domain filter is keyword-based (it misses "dogs" and "animal").
- **About 5% of pairs are harmful**, mostly misaligned, estimated by hand review before the final filters.
- **Leaflets are not discharge instructions.** The test set is in the leaflet style; treat results as in-domain, not as proof the system works on real discharge notes.
