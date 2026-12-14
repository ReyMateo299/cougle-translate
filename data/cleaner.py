"""Clean the OPUS EMEA English-Spanish corpus.

Runs as an AWS Glue Python shell job (Python 3.9) or locally:

    python data/cleaner.py --input_path raw/en-es.tmx.gz --output_prefix out/
    # in Glue: --input_path s3://.../raw/emea/en-es.tmx.gz --output_prefix s3://.../processed/emea/

Reads a TMX file (optionally gzipped, local or S3) and writes english.txt and
spanish.txt (line-aligned) plus stats.json (pair counts after each step).

The filter functions come from Matt King's CS 479 final project, reused with both
instructors' approval and unchanged. The TMX parser replaced translate-toolkit with
the standard library so the job needs no extra packages; the output is identical
(checksums in data/README.md). What each step removes and why: data/README.md.
"""

import argparse
import gzip
import html
import json
import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET

XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"


def parse_tmx(path, src_lang="en", tgt_lang="es"):
    """Return (source, target) text pairs, one per <tu>, in file order."""
    opener = gzip.open if path.endswith(".gz") else open
    pairs = []
    with opener(path, "rb") as f:
        for _, elem in ET.iterparse(f, events=("end",)):
            if elem.tag != "tu":
                continue
            segs = {}
            for tuv in elem.iter("tuv"):
                seg = tuv.find("seg")
                segs[tuv.get(XML_LANG, tuv.get("lang"))] = "".join(seg.itertext()) if seg is not None else ""
            pairs.append((segs.get(src_lang, ""), segs.get(tgt_lang, "")))
            elem.clear()
    return pairs


def repair_newlines(s):
    pattern = r"[\r\n\u2028\u2029]" # Includes line separator and paragraph separator
    replacement = " "
    return re.sub(pattern, replacement, s).strip()


def remove_empty(pairs):
    cleaned = []
    for (en, tx) in pairs:
        if en.strip() and tx.strip():
            cleaned.append((en, tx))
    
    return cleaned


def normalize_escaped_chars(pairs):
    
    # Fix malformed HTML and XML escape chars
    for i, (en, tx) in enumerate(pairs):
        en = re.sub(r"&([0-9]{2,5};)", r"&#\1", en)
        tx = re.sub(r"&([0-9]{2,5};)", r"&#\1", tx)
        pairs[i] = (en, tx)
    
    # Turn HTML and XML escape chars to unicode
    for _ in range(2): # Twice to catch double-escaped characters
        for i, (en, tx) in enumerate(pairs):
            en = html.unescape(en)
            tx = html.unescape(tx)
            pairs[i] = (en, tx)
    
    for i, (en, tx) in enumerate(pairs):
        en = re.sub(r"&39;|&\\#39;", "'", en)
        en = re.sub(r"&c\.?", "etc.", en)
        en = re.sub(r"(?<![a-zA-Z])&([a-zA-Z])", r"& \1", en) # Put a space after an amp
        tx = re.sub(r"&39;|&\\#39;", "'", tx)
        tx = re.sub(r"&c\.?", "etc.", tx)
        tx = re.sub(r"(?<![a-zA-Z])&([a-zA-Z])", r"& \1", tx) # Put a space after an amp
        pairs[i] = (en, tx)


def ctrl_chars_whitespace(s):
    
    return re.sub(r"\s+", " ", s).strip()


def quote_marks(s):
    # Normalize non-straight double quotes to "
    s = re.sub(r"[“”„‟«»『』″]", '"', s)
    # Normalize non-straight single quotes '
    s = re.sub(r"[‘’‚‛‹›「」`´′]", "'", s)
    return s


def remove_tags(s):
    return re.sub(r"</?[A-Za-z][^<>]*>", "", s)


def fix_micro_sign(s):
    return re.sub("\u03bc ?([A-Za-z])", "\u00b5\\1", s)


def fix_whitespace_after_apostrophe_and_slash(pairs):
    cleaned = []
    for (en, tx) in pairs:
        # Remove space after apostrophes (e.g. "Don' t" -> "Don't")
        en = re.sub(r"(?<=\w')\s+(?=(?:s|t|ll|re|ve|d|m)\b)", "", en, flags=re.IGNORECASE)
        tx = re.sub(r"(?<=\w')\s+(?=(?:s|t|ll|re|ve|d|m)\b)", "", tx, flags=re.IGNORECASE)

        # Remove space after slashes (e.g. "mg/ ml" -> "mg/ml")
        en = re.sub(r"(?<=\w/)\s+(?=\w)", "", en)
        tx = re.sub(r"(?<=\w/)\s+(?=\w)", "", tx)

        cleaned.append((en, tx))
    
    return cleaned


def strip_page_numbers(pairs):
    cleaned = []
    for (en, tx) in pairs:
        en_num = re.search(r"^(\d+) ", en)
        tx_num = re.search(r"^(\d+) ", tx)
        if en_num and tx_num and en_num.group(1) != tx_num.group(1):
            en = re.sub(r"^(\d+) ", "", en)
            tx = re.sub(r"^(\d+) ", "", tx)
        elif en_num and not tx_num:
            en = re.sub(r"^(\d+) ", "", en)
        elif tx_num and not en_num:
            tx = re.sub(r"^(\d+) ", "", tx)

        cleaned.append((en, tx))
    
    return cleaned


def strip_list_markers(pairs):
    cleaned = []
    for (en, tx) in pairs:
        en = re.sub(r"^([-•–−]\s*)+", "", en)
        tx = re.sub(r"^([-•–−]\s*)+", "", tx)
        cleaned.append((en, tx))
    
    return cleaned


def drop_lowercase_mismatch(pairs):
    cleaned = []
    for (en, tx) in pairs:
        lower_en = re.match(r"[a-zñáéíóúü]", en)
        lower_tx = re.match(r"[a-zñáéíóúü]", tx)
        if bool(lower_en) == bool(lower_tx):
            cleaned.append((en, tx))

    return cleaned


def drop_function_word_endings(pairs):
    cleaned = []
    for (en, tx) in pairs:
        r_expression = r"\b(a|and|or|the|to|of|with|y|o|la|el|de|con|en)$"
        if re.search(r_expression, en, flags=re.IGNORECASE) or re.search(r_expression, tx, flags=re.IGNORECASE):
            continue
        cleaned.append((en, tx))

    return cleaned


def drop_page_numbers(pairs):
    cleaned = []
    for (en, tx) in pairs:
        r_expression = r"(?<=[A-Za-záéíóúüñ]) (\d{1,2})\.$"
        label_words = r"\b(grade|table|section|chapter|day|days|week|weeks|month|months|year|years|step|figure|to|at|and|or|was|of|than|annex|cycle|level|class|type|stage|phase|version)\s\d{1,2}\.$"
        en_search = re.search(r_expression, en, re.IGNORECASE)
        tx_search = re.search(r_expression, tx, re.IGNORECASE)
        if en_search and tx_search:
            if en_search.group(1) == tx_search.group(1) and not bool(re.search(label_words, en, re.IGNORECASE)):
                continue
        cleaned.append((en, tx))

    return cleaned


def drop_emea_watermarks(pairs):
    cleaned = []
    for (en, tx) in pairs:
        r_expression = r"\bdic Me\b|\bMe$|[.:)]\s[a-z]{1,3}$"
        if re.search(r_expression, en) or re.search(r_expression, tx):
            continue
        cleaned.append((en, tx))

    return cleaned


def drop_emea_footer_pairs(pairs):
    cleaned = []

    r_expressions = [
        r"\u00A9\s?EMEA",
        r"Reproduction is authorised",
        r"Reproduction and/or distribution",
        r"mail@emea",
        r"\(44-20\) 74 18",
        r"Westferry|Canary Wharf"
    ]

    for (en, tx) in pairs:
        contains = False
        for r_exp in r_expressions:
            if re.search(r_exp, en) or re.search(r_exp, tx):
                contains = True

        if not contains:
            cleaned.append((en, tx))

    return cleaned


def drop_off_domain(pairs):
    out_of_domain_words = r"\b(CVMP|veterinary|food-producing|for animal treatment only|Management Board|Executive Director|annual report|work programme|budget|Head of Unit|Head of Sector|Tel|Tél|Tlf)\b"
    animal_words = r"\b(cattle|calves|pigs?|piglets?|sows|swine|horses?|foals|sheep|lambs?|goats?|broilers|cats?|kittens|puppies)\b"
    cleaned = []

    for (en, tx) in pairs:
        if re.search(out_of_domain_words, en, re.IGNORECASE) or re.search(out_of_domain_words, tx, re.IGNORECASE):
            pass
        elif re.search(animal_words, en, re.IGNORECASE) or re.search(animal_words, tx, re.IGNORECASE):
            pass
        else:
            cleaned.append((en, tx))

    return cleaned

def remove_source_eq_target(pairs):
    cleaned = []
    for (en, tx) in pairs:
        if re.sub(r"\s", "", en) == re.sub(r"\s", "", tx):
            pass
        else:
            cleaned.append((en, tx))
    
    return cleaned


def remove_one_side_dupes(pairs):
    cleaned = []
    seen_en = set()
    seen_tx = set()
    for (en, tx) in pairs:
        if en not in seen_en and tx not in seen_tx:
            cleaned.append((en, tx))
            seen_en.add(en)
            seen_tx.add(tx)
    
    return cleaned


def drop_non_text(pairs):
    cleaned = []
    ratio = .5

    # Drop pair if alpha count is less than half
    # or if there are no spaces (probably a url or filepath in that case)
    for (en, tx) in pairs:
        en_alpha_count = sum(1 for char in en if char.isalpha())
        tx_alpha_count = sum(1 for char in tx if char.isalpha())
        if ((en_alpha_count / max(len(en), 1)) > ratio and (tx_alpha_count / max(len(tx), 1)) > ratio 
            and re.search(r"\s", en) is not None and re.search(r"\s", tx) is not None):
            cleaned.append((en, tx))
    
    return cleaned


def drop_unbalanced_brackets(pairs):
    cleaned = []
    for (en, tx) in pairs:
        if has_balanced_brackets(en) and has_balanced_brackets(tx):
            cleaned.append((en, tx))

    return cleaned


def has_balanced_brackets(s):
    stack = []
    pairs = {   ')': '(',
                ']': '[',
                '}': '{'
                }
    
    for char in s:
        if char in "([{":
            stack.append(char)
        elif char in ")]}":
            if not stack or stack[-1] != pairs[char]:
                return False
            stack.pop()
            
    return len(stack) == 0


def drop_long(pairs):
    cleaned = []
    for (en, tx) in pairs:
        if len(en.split()) < 100 and len(tx.split()) < 100:
            cleaned.append((en, tx))

    return cleaned


def drop_short(pairs):
    cleaned = []
    for (en, tx) in pairs:
        if len(en.split()) > 2 and len(tx.split()) > 2:
            cleaned.append((en, tx))

    return cleaned


def drop_non_matching_pair_lens(pairs):
    cleaned = []
    ratio = .65

    for (en, tx) in pairs:
        len_en = len(en.split())
        len_tx = len(tx.split())
        if (len_en/len_tx > ratio and len_tx/len_en > ratio):
            cleaned.append((en, tx))
    
    return cleaned


def clean(pairs):
    """Run every cleaning step in order. Returns (clean pairs, counts after each step)."""
    stats = {"raw_pairs": len(pairs)}

    def log(key, items):
        stats[key] = len(items)
        print(f"[INFO] {key}: {len(items)}")

    repaired = [(repair_newlines(en), repair_newlines(tx)) for en, tx in pairs] # 1
    repaired = remove_empty(repaired) # 2
    log("after_remove_empty", repaired)
    normalize_escaped_chars(repaired) # 3

    repaired = [(quote_marks(en), quote_marks(tx)) for en, tx in repaired] # 5
    repaired = [(remove_tags(en), remove_tags(tx)) for en, tx in repaired] # 6
    repaired = [(fix_micro_sign(en), fix_micro_sign(tx)) for en, tx in repaired]
    repaired = [(ctrl_chars_whitespace(en), ctrl_chars_whitespace(tx)) for en, tx in repaired] # 4

    repaired = fix_whitespace_after_apostrophe_and_slash(repaired)

    repaired = strip_page_numbers(repaired)
    repaired = strip_list_markers(repaired)
    repaired = drop_lowercase_mismatch(repaired)
    log("after_drop_lowercase_mismatch", repaired)
    repaired = drop_function_word_endings(repaired)
    log("after_drop_function_word_endings", repaired)
    repaired = drop_page_numbers(repaired)
    log("after_drop_page_numbers", repaired)
    repaired = drop_emea_watermarks(repaired)
    log("after_drop_emea_watermarks", repaired)
    repaired = drop_emea_footer_pairs(repaired)
    log("after_drop_emea_footer_pairs", repaired)
    repaired = drop_off_domain(repaired)
    log("after_drop_off_domain", repaired)

    repaired = list(dict.fromkeys(repaired)) # 7 - Remove duplicate entries
    log("after_remove_duplicates", repaired)

    repaired = drop_non_text(repaired) # 8, 12
    log("after_drop_non_text", repaired)
    repaired = remove_source_eq_target(repaired) # 10
    log("after_remove_source_eq_target", repaired)
    repaired = drop_unbalanced_brackets(repaired) # 11
    log("after_drop_unbalanced_brackets", repaired)
    repaired = drop_long(repaired) # 13
    log("after_drop_long", repaired)
    repaired = drop_short(repaired) # 14
    log("after_drop_short", repaired)
    repaired = drop_non_matching_pair_lens(repaired) # 16
    log("after_drop_length_ratio", repaired)
    repaired = remove_one_side_dupes(repaired)
    log("after_remove_one_side_dupes", repaired)

    return repaired, stats


def write_outputs(pairs, stats, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "english.txt"), "w", encoding="utf-8") as fe, \
         open(os.path.join(out_dir, "spanish.txt"), "w", encoding="utf-8") as ft:
        for en, tx in pairs:
            fe.write(en + "\n")
            ft.write(tx + "\n")
    with open(os.path.join(out_dir, "stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=2)


def split_s3(uri):
    bucket, _, key = uri[len("s3://"):].partition("/")
    return bucket, key


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--input_path", required=True, help="TMX file, local or s3://, .tmx or .tmx.gz")
    parser.add_argument("--output_prefix", required=True, help="Output folder, local or s3://")
    # Glue adds its own arguments (--scriptLocation, --job-bookmark-option, ...): ignore them.
    args, _ = parser.parse_known_args(argv)

    with tempfile.TemporaryDirectory() as tmp:
        input_path = args.input_path
        if input_path.startswith("s3://"):
            import boto3
            bucket, key = split_s3(input_path)
            input_path = os.path.join(tmp, os.path.basename(key))
            boto3.client("s3").download_file(bucket, key, input_path)

        pairs = parse_tmx(input_path)
        print(f"[INFO] Parsed {len(pairs)} translation units from {args.input_path}")
        cleaned, stats = clean(pairs)
        stats["input_path"] = args.input_path

        if args.output_prefix.startswith("s3://"):
            out_dir = os.path.join(tmp, "out")
            write_outputs(cleaned, stats, out_dir)
            import boto3
            bucket, prefix = split_s3(args.output_prefix.rstrip("/") + "/")
            s3 = boto3.client("s3")
            for name in ("english.txt", "spanish.txt", "stats.json"):
                s3.upload_file(os.path.join(out_dir, name), bucket, prefix + name)
        else:
            write_outputs(cleaned, stats, args.output_prefix)

    print(f"[INFO] Wrote {len(cleaned)} pairs to {args.output_prefix}")


if __name__ == "__main__":
    main(sys.argv[1:])
