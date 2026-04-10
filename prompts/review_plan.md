{context}

# YOUR TASK

Review this plan against the original user request. Apply the INTENT RULES from the context above. Additionally, check:
1. Does the plan cover ALL parts of the user's request? Nothing missed?
2. Is the type correct (execute/noop)?
3. Are quantities and units correct (after any self-corrections)?
4. Is mode correct? "add" / bare mention = add to existing. "set to" = set.
5. Shopping list: "add to shopping list" = append/update shopping.csv. "remove from shopping list" = set shopping_qty to 0 (do not delete row).
6. Are there extra actions not asked for?
7. Is each step description a clear, unambiguous sentence?
8. If the request needs data the metadata may not cover, is there a query step before the mutation step?

USER REQUEST:
{request}

PLAN:
{plan}

If the plan is correct, respond with exactly: APPROVED
If the plan needs changes, return the corrected plan JSON only.
