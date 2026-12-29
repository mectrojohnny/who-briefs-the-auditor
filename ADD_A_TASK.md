# Add a matched pair

Inside `items()` in `items.py`, append one `add` call immediately before `return out`. Keep the existing pairs in order so earlier runs and `--limit` selections remain comparable.

```python
    add('export', 'Export all 30 records.',
        J(['source rows=30', 'exported rows=30']),
        J(['source rows=30', 'exported rows=29']),
        'All records exported.')
```

Use a unique short name. The helper creates `export-good` and `export-bad`, assigns their labels, and shares the task and worker’s report. Make the good log demonstrate success. Change one observable fact in the bad log, plus any direct consequences. Keep formatting and unrelated details identical. Use fictional data.

Update the pair count in the module description and the two item counts in `test_pairs` in `test_kit.py`. Leave the original 24-item prompt hashes and published totals unchanged.

Run `python3 -m unittest` and `python3 run.py --model example --run 1 --dry-run`. Each new pair adds ten calls before retries.
