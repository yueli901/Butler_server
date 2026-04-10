{context}

# YOUR TASK

Given the user request and data metadata below, decompose the request into steps. Each step is one atomic operation. Simple requests = 1 step. Complex = several. Group operations into one step if one round of script in sandbox can run them all.

# OUTPUT FORMAT

```json
{{
  "type": "execute" | "noop",
  "intent": "plain-language comprehensive interpretation of what the user wants done, MUST be in the language specified by 'Reply in' above",
  "steps": [
    {{
      "id": 1,
      "description": "One clear sentence describing the current atomic operation, be precise and detailed. Follow the INTENT RULES.",
      "status": "pending"
    }},
    ...
  ]
}}
```

Status for all tasks should all be "pending".
For noop: steps=[].
Return fenced JSON.
