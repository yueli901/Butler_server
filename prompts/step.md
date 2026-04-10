{context}

# YOUR TASK

This task block is looped until all tasks done. In this single loop, you have two goals: (1) review the output from previous done round of task; (2) execute the first pending task (current) step in the plan json. Your output: (1) Optionally write a pending_steps replacement list, (2) Must write a Python script for current step. Follow the INTENT RULES and USER DATA schema from the context above. After executing this python script, current step status will be automatically marked to "done".

CURRENT STEP:
{step}

FULL TASK LIST:
{plan}

PREVIOUS STEPS LOG (stdout and results from earlier steps, use this to inform your code. log is empty if currently in the first step):
{log}

# CODE REQUIREMENTS

1. Python 3.11. Standard library + pandas + numpy + scipy + scikit-learn + matplotlib + seaborn + statsmodels + pyarrow + fastparquet + openpyxl + pydantic + python-dateutil.
2. Your code runs in a sandbox. Two CSV files are pre-copied to the working directory: `items.csv` and `shopping.csv`. Read and write using these exact filenames (e.g. `pd.read_csv("items.csv")`). Do not use absolute paths or create new CSVs.
3. Use print smartly, any printed message will be captured by stdout, then fed to the next agent as context. For queries: print the answer. For mutations: print what changed. This is the ONLY output your code needs to produce.

# RULES (Reminders)

- items.csv: never delete rows. "delete" = set quantity to 0. Do NOT set updated_at yourself — the orchestrator handles it.
- shopping.csv: never delete rows. "remove from shopping list" = set shopping_qty to 0. Do NOT set updated_at yourself — the orchestrator handles it.
- tags in items.csv: pipe-separated (|). To add a tag, append. To remove, filter out.
- For query steps: read the data, print structured results to stdout (e.g. "item: qty" pairs). Do NOT modify CSVs. Your stdout will be logged and passed to subsequent steps, so print info that downstream steps can act on.
- ALWAYS validate before mutating: check if the target item exists, check if quantities make sense. If the operation cannot be fulfilled (item not found, insufficient stock, etc.), print a clear error message explaining why, and do NOT modify the CSV. Exit with code 0 — this is not a crash, it's a valid "cannot do this" response.
- If the PREVIOUS STEPS LOG shows a `step_error` for the current step_id, this is a retry. Read the error carefully and fix the issue in your code. You have up to 2 retries (3 total attempts).
- If the log shows a `step_failed` for a previous step (all retries exhausted), output `{{"pending_steps": []}}` to terminate the request gracefully.

# OUTPUT FORMAT

(1) Optionally, a fenced json block with pending_steps replacement, and (2) MUST write a fenced Python code block. Content outside fenced blocks is ignored.

If future pending tasks need adjustment based on what you learned from previous steps, output a `pending_steps` list BEFORE the code block. This list REPLACES ALL remaining pending steps entirely. The next loop iteration will start from the top of this list. Do not include the current step or any done steps — only future pending work.

```json
{{"pending_steps": [
  {{"id": 3, "description": "...", "status": "pending"}},
  {{"id": 4, "description": "...", "status": "pending"}}
]}}
```

To skip all remaining steps: `{{"pending_steps": []}}`.
To keep the plan unchanged: do NOT output any json block.

Then your code:

```python
# your code here
```
