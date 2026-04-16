# Butler — Product Roadmap

> **Not** an inventory manager. **A system that remembers what you have and makes sure you're always prepared.**
>
> Users don't want to log items or manage lists. They want to **not forget, not run out, not overbuy, and be prepared.**

---

## Phase 1 — Must Win: Frictionless Input + Smart Inventory + Auto Shopping

### 🔥 Zero-Effort Logging (if input is painful, the product dies)

#### P1: Integrate with Apple watch

#### P2: Fix voice flow — show transcription before executing
After recording, show transcribed text with Confirm/Edit/Cancel. Currently dismisses immediately — user can't catch mishearing. This is the #1 trust-killer.

#### P1: Language flexibiity
Allow Front End to switch between languages

#### P0: Fix shopping "bought" workflow
"Mark done" then "Add checked to inventory" is confusing two-step. Simplify: one-tap "bought" → adds to inventory + removes from shopping. Localize the agent request text.

#### P0: Camera → receipt → bulk-add items
Photograph a grocery receipt → vision API extracts items + quantities + prices → bulk-add to inventory. Flow: camera button on inventory page → take photo or select from gallery → send to OpenAI vision API → parse structured item list → preview items with edit/confirm → bulk-add to inventory CSV via agent request.

**Acronym dictionary** — receipts use abbreviations ("ORG BAN" = "Organic Bananas", "WHL MLK" = "Whole Milk"). Two tiers:
1. **Private dictionary** — user builds their own mappings by correcting agent's guesses. Stored per-workspace in `data/workspaces/{id}/acronyms.json`. Fed to the receipt parsing prompt as context.
2. **Public dictionary** — aggregated from all users' private dictionaries (anonymized). Generated periodically as a server-side batch job. Used as fallback when user's private dictionary doesn't have a match. Stored at `data/public_acronyms.json`.

When parsing a receipt, the prompt receives: receipt image + user's private acronym dict + public dict → outputs structured items list.

#### P1: Photo → auto-detect items (non-receipt)
Camera captures grocery bags, fridge contents, packages → vision API identifies items → auto-populates inventory. Expansion path after receipt parsing is solid.

#### P1: Voice — retry on failure
Show clear error + "Try Again" button when transcription fails. Currently: error text appears, user must dismiss and start over.

#### P2: Repeat detection
"You buy oat milk every week. Add again?" — detect purchase patterns from history, prompt user proactively.

---

### 🧩 Smart Inventory (beyond a list)

#### P0: Fix offline sync
OfflineSyncManager marks dirty but doesn't queue mutations. Implement proper mutation queue with retry on reconnect.

#### P0: Fix silent sync errors
Add toast/banner for sync success/failure. Users currently have no idea if data synced.

#### P1: Low-stock & expiry badges on tiles
Red dot for expired, orange for near-expiry, yellow for low-stock. Data exists in tags — surface it visually on the main grid.

#### P1: Quick quantity edit
Tap-hold or swipe on tile → +/- stepper appears. Most common action shouldn't need 3 taps to reach detail view.

#### P1: Consumption tracking (implicit)
Track how fast items deplete based on quantity changes over time. Estimate consumption rate. Show "runs out in ~X days" on item detail.

#### P1: Periodic consumption rules
User sets "coffee beans: -13g/day". Server applies at daily snapshot. Frontend shows projected depletion date + auto low-stock warnings.
Keep `DailyInventoryReminderScheduler` code path for now (do not remove). TODO for implementation phase: add explicit periodic-consumption column(s) to shared workspace schema/CSV, sync it end-to-end, and run daily subtraction from that source of truth.

#### P1: Expiry intelligence — "eat this first"
Sort/highlight by urgency: items expiring soonest shown first or badged. Not just dates — actionable priority.

#### P1: Duplicate awareness
When adding an item, check if similar name exists. "You already have 3 bottles of soy sauce — add anyway?" Prevents accidental duplicates.

#### P2: Location awareness
Items tagged by physical location (fridge, freezer, cabinet, bathroom, storage). Already in schema — surface as filter tabs or folder grouping option.

#### P2: "Do I have X?" / "Where is X?" / "When did I last buy X?"
Voice queries answered by agent. Already supported by query steps — make it more discoverable. Show as suggested prompts on empty state.

#### P2: Drag-to-folder discovery hint
First time user has 2+ ungrouped items, show tooltip: "Drag one item onto another to create a folder."

#### P2: Item count per folder
Show "(5 items)" next to collapsed folder name.

---

### 🛒 Autonomous Shopping Assistant

#### P1: Auto low-stock detection → auto shopping list
Server batch job: scan items where `0 < qty <= threshold`, auto-add to shopping.csv if not already there. Runs daily alongside snapshots.

#### P1: Predictive restock — "you'll run out in 2 days"
Based on consumption tracking: calculate days until depletion. When < 3 days, auto-add to shopping with notification.

#### P2: Recurring items
Mark items as "buy weekly" or "buy monthly". System auto-adds to shopping list on schedule.

#### P2: Shopping — inline quantity edit
Tap quantity on shopping item to edit directly.

#### P3: Location-aware reminder
"You're near Tesco — want to buy eggs?" Requires background location + geofencing. High value but high privacy sensitivity.

---

## Phase 2 — Magic: Prediction + Bundles + Collaboration

### 🎒 Bundles / Kits (extremely powerful, underrated)

#### P2: Kit templates
Create reusable kits: "Travel kit", "Gym bag", "Baby bag", "Cleaning supplies". Each kit lists required items. One tap → check what's missing from inventory → auto-add missing to shopping.

#### P2: Packing list generator
"3-day trip" → system generates packing list from kit template, cross-references what you own, highlights what to buy/pack.

#### P3: Community kit templates
Pre-built kits shared between users: "Newborn essentials", "Camping checklist", "First apartment".

### 👥 Collaboration (very high ROI for adoption)

#### Future: Shared shopping list (real-time)
Multiple household members see same list. Real-time updates via WebSocket. "milk bought" notifications.

#### Future: Change notifications
Push when household member modifies shared inventory. "Partner bought eggs" / "Toothpaste marked as finished".

#### Future: Responsibility assignment
Assign items or shopping tasks to specific members. "You're responsible for buying cleaning supplies this week."

### 🤖 Agent Intelligence (not overkill — just enough to feel smart)

#### P1: Agent plan preview
After transcription, show plan with Confirm/Cancel. "I'll add 5 eggs and remove milk from shopping list — OK?"

#### P1: History — retry failed requests
"Retry" button on failed cards. Currently must re-record manually.

#### P1: History — visual diff
Render "Eggs: 3 → 7" with color coding instead of raw monospaced diff text.

#### P2: Smarter noop responses
Friendly message in user's language for off-topic requests instead of raw plan intent.

#### P2: Structured error messages
"Server is busy, try again" instead of "Whisper API 429".

#### P2: Habit detection
"You usually buy this brand" / "You bought this unusually early" — surface as subtle notes, not alerts.

#### P3: Anomaly detection
Flag unusual patterns: "You added 50 eggs — did you mean 5?"

#### P3: Clarification loop
When plan is ambiguous ("restock"), ask "Restock what?" instead of failing silently. Requires back-and-forth UI.

#### P3: Context-aware suggestions
"Running low on eggs (3 left, threshold 6). Add to shopping list?" Proactive, not reactive.

---

## Phase 3 — Delight: Context + Time + Recall

### ⏱️ Time & Context Awareness

#### P3: Morning/evening routine triggers
"Good morning — eggs expire today, coffee beans running low."

#### P3: Event-based triggers
"Trip tomorrow → check packing list." Calendar integration or manual event entry.

#### P3: Geo triggers
Near supermarket → "Want to check your shopping list?" Background location + geofencing.

### 🧠 Memory & Recall Layer

#### P2: "Do I have X?" quick query
Prominent search or voice shortcut. Already works via agent — make it one-tap.

#### P2: "When did I last buy X?"
History search by item name. Show purchase timeline.

#### P3: "How much do I spend on X per month?"
Requires price tracking (from receipts or manual entry). Expansion path, not core.

---

## Infrastructure & Polish

### Onboarding
#### P3: First-launch tutorial
3-screen walkthrough: (1) "Talk to manage" with mic demo, (2) "Drag to create folders", (3) "Shopping list auto-syncs". Show once.

### Settings & Trust
#### P2: Sync status indicator (animated icon during sync, "✓ Synced" toast)
#### P2: Sync debouncing (prevent concurrent requests on rapid tab switches)

### Accessibility
#### P3: VoiceOver labels on all interactive elements
#### P3: Color-blind safe status indicators (shapes + text, not just color dots)
#### P3: Dynamic Type support audit

### Localization
#### P2: Complete all string translations (VoiceRecorder errors, agent mode descriptions)
#### P3: RTL layout support (Arabic, Hebrew — future markets)

### Performance
#### P3: Pagination for 500+ items
#### P3: Differential sync (ETag / last-modified, not full workspace pull)
#### P3: Background sync (app refresh in background)

### Data
#### P2: Export inventory as CSV/JSON
#### P2: Barcode scanning → Open Food Facts API → auto-add
#### P3: Item images (photo upload, thumbnail generation)

### Auth & Security

#### ~~P0: Token in WebSocket URL query string~~ ✅ DONE
Token now sent as first message after handshake. Server accepts both (legacy query param + first-message auth). Client no longer puts token in URL.

#### ~~P0: Brute-forceable verification codes~~ ✅ DONE
Switched to `secrets.randbelow`. Added escalating lockout: 3 failures → 10min lock, 6 → 30min, 9 → 60min (like iPhone unlock). Code invalidated after lockout. Lockout cleared on success.

#### P0: No file locking on user/workspace JSON stores → SQLite migration
Concurrent requests can corrupt `users.json` / `workspaces.json`. SQLite migration needed. CSV for inventory data stays — SQLite is only for user/workspace/session metadata. Agent prompts read CSV metadata, not user/workspace JSON, so unaffected.

#### ~~P1: CORS allows all origins~~ ✅ DONE
Restricted to `greybay.org` domains.

#### ~~P1: Path traversal in workspace_id / request_id~~ ✅ DONE
Added `_validate_id()` — rejects values containing `/`, `..`, `\`.

#### P1: Token validation is O(N) with disk write on every request → SQLite migration
Part of SQLite migration — token index will make this O(1).

#### ~~P1: Agent errors expose full traceback to client~~ ✅ DONE
Error message sanitized to generic "Request failed. Please try again." Traceback printed to server log only.

#### ~~P1: `sys.exit(1)` in server library code~~ ✅ DONE
Replaced with `raise FileNotFoundError`.

#### P2: In-memory rate limiting lost on restart → SQLite migration
Part of SQLite migration — rate limits will persist.

#### ~~P2: Email invite codes never expire~~ ✅ DONE
Email invites now expire after 24 hours.

#### ~~P2: Delete account leaves ghost members in shared workspaces~~ ✅ DONE
`delete_user` now removes user from all shared workspace member lists.

### Data Integrity

#### ~~P1: WorkspaceLock not in try/finally — can deadlock~~ ✅ DONE
Refactored to try/finally with `_run_locked` inner function. Lock always released.

#### P1: CSV uses "name" as primary key — Won't Fix
Correct for inventory use case: one row per item. Duplicate names are a user error. Agent also works this way. Renaming is an agent behavior concern, not a schema issue.

#### ~~P1: Undo unconditionally deletes added rows even if modified since~~ ✅ DONE
Now checks if row was modified since original add. Unmodified → hard-delete. Modified → soft-delete (qty=0).

#### ~~P2: Before-state for sync diff captured outside workspace lock~~ ✅ DONE
Moved before-state capture inside WorkspaceLock.

#### ~~P2: `_requests` dict grows unbounded (memory leak)~~ ✅ DONE
Auto-prune after each agent task: completed entries older than 1 hour removed.

### Networking

#### ~~P1: No server-side WebSocket heartbeat timeout~~ ✅ DONE
60-second `asyncio.wait_for` timeout on receive. Dead connections cleaned up.

#### ~~P2: No audio file size limit on voice endpoint~~ ✅ DONE
Added 10MB server-side max. Client has 60s cap, but server now also enforces.

#### P2: Sync response conflicts not surfaced to user
Still pending — requires iOS UI for conflict notification.

### iOS

#### P2: Closures capture SwiftUI View struct by value
Known SwiftUI limitation. Low-risk since callbacks are reset on each `setupWebSocket` call.

#### ~~P2: No HTTP status checking on several API calls~~ ✅ DONE
Added status checks to `createWorkspace`, `listWorkspaces`, `getMembers`.

#### P3: AVAudioSession not deactivated after recording
Low priority — only affects background audio volume.

#### P3: No accessibility labels on custom tab bar
Pending — requires UI accessibility audit.

### Server Architecture

#### P1: `@app.on_event("startup")` deprecated in modern FastAPI
Pending — migrate to lifespan handlers.

#### P1: History endpoint scans all request dirs on disk (O(N)) → SQLite migration
Part of SQLite migration — request history will be indexed.

#### ~~P2: DateFormatter created inside loops (iOS performance)~~ ✅ DONE
Moved outside loop — created once, reused for all rows.

### Future Platform
#### Push notifications (APNs, replace polling)
#### OAuth (Google + Apple Sign-In)
#### Medicine tracking expansion
#### Pet supplies tracking expansion
#### Personal care tracking expansion

---

## The Killer Loop

```
User buys → auto logged (photo/voice/receipt)
     ↓
System tracks usage (implicit consumption)
     ↓
System predicts shortage ("runs out in 2 days")
     ↓
Auto-adds to shopping list
     ↓
User buys again (location reminder at store)
     ↓
Loop continues — user never manually manages inventory
```

**If this loop works → product sticks.**

---

## What NOT to Do
- ❌ Don't go "all-in-one life app" too early
- ❌ Don't rely on manual logging as primary input
- ❌ Don't overcomplicate AI — just enough to feel smart, not creepy
- ❌ Don't break schema consistency (CSV structure is the contract)
- ❌ Don't add expenses/diet tracking until auto-capture exists
