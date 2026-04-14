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

#### P1: Photo → auto-detect items
Camera captures grocery bags, fridge contents, receipts, packages → vision API identifies items → auto-populates inventory. This is the biggest friction-killer. Start with receipt parsing (structured text), expand to object detection.

#### P1: Receipt parsing → auto-add
Photograph a grocery receipt → OCR extracts items + quantities + prices → bulk-add to inventory. Use OpenAI vision or dedicated receipt OCR.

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

#### P0: Token in WebSocket URL query string
Token passed as `?token=xxx` — logged in server/proxy access logs. Move to first-message auth after handshake.
`WebSocketManager.swift:41`, `api.py:1284`

#### P0: Brute-forceable verification codes
6-digit code (900K possibilities), no failed-attempt lockout. Uses `random.randint` (predictable PRNG) instead of `secrets`. Add 3-5 attempt limit, switch to `secrets.randbelow`.
`user_store.py:70, 258-280`

#### P0: No file locking on user/workspace JSON stores
Concurrent requests can corrupt `users.json` / `workspaces.json` (read-modify-write without locking). Add `fcntl.flock` or migrate to SQLite.
`user_store.py:34-47`, `workspace_store.py:28-67`

#### P1: CORS allows all origins
`allow_origins=["*"]` — any website can make authenticated API requests. Restrict to app domains.
`api.py:61`

#### P1: Path traversal in workspace_id / request_id
Used directly in filesystem paths without sanitization. Reject values containing `/`, `..`, `\`.
`api.py:927-928, 1018-1023`

#### P1: Token validation is O(N) with disk write on every request
`validate_token` scans all users + writes sliding expiry back to disk on every authenticated call. Migrate to token→user index or SQLite.
`user_store.py:393-409`

#### P1: Agent errors expose full traceback to client
`traceback.format_exc()[:500]` stored in response message. Sanitize before returning.
`api.py:421`

#### P1: `sys.exit(1)` in server library code
`load_workspace` kills the entire process on missing workspace. Should raise exception.
`main.py:118`

#### P2: In-memory rate limiting lost on restart
`_rate_limits` dict cleared on server restart.
`api.py:82-84`

#### P2: Email invite codes never expire
`expires_at = None` for email invites — permanent access if leaked.
`workspace_store.py:330`

#### P2: Delete account leaves ghost members in shared workspaces
`delete_user` does not remove user from workspace member lists.
`user_store.py:414-425`

### Data Integrity

#### P1: WorkspaceLock not in try/finally — can deadlock
`ws_lock.__enter__()` / `__exit__()` without try/finally. Exception = permanent deadlock on that workspace.
`main.py:246-247, 292, 524`

#### P1: CSV uses "name" as primary key — rename = data loss
No UUID-based row identity. Duplicate names silently overwrite. Rename creates orphan + new entry.
`diff_checker.py:18-19`, `api.py:1091-1092`

#### P1: Undo unconditionally deletes added rows even if modified since
Reverse diff removes "added" rows by name without checking if they were subsequently modified by another operation.
`snapshot_manager.py:324-326`

#### P2: Before-state for sync diff captured outside workspace lock
Race condition: another sync can modify CSV between before-state capture and lock acquisition.
`api.py:1084-1085`

#### P2: `_requests` dict grows unbounded (memory leak)
Never pruned. Grows with every request over the lifetime of the server process.
`api.py:63-64`

### Networking

#### P1: No server-side WebSocket heartbeat timeout
Dead client connections accumulate indefinitely. Server should enforce a ping timeout.
`api.py:1283-1341`

#### P2: No audio file size limit on voice endpoint
Only minimum check (1000 bytes). No maximum — potential memory/cost abuse.
`api.py:736`

#### P2: Sync response conflicts not surfaced to user
Server returns `{"status": "conflicts"}` but client ignores it entirely.
`ButlerAPIClient.swift:448`, `MutationLogger.swift:44-45`

### iOS

#### P2: Closures capture SwiftUI View struct by value
`setupWebSocket` captures `[self]` but RootTabView is a struct — captured properties may be stale.
`RootTabView.swift:446-465`

#### P2: No HTTP status checking on several API calls
`listWorkspaces`, `getWorkspaceData`, `getMembers` don't check response status. Error bodies cause confusing decode failures.
`ButlerAPIClient.swift:211-250`

#### P3: AVAudioSession not deactivated after recording
`.duckOthers` reduces other app volume but is never restored.
`VoiceRecorder.swift:149`

#### P3: No accessibility labels on custom tab bar
VoiceOver users cannot navigate the custom tab bar or mic button.
`RootTabView.swift:803-884`

### Server Architecture

#### P1: `@app.on_event("startup")` deprecated in modern FastAPI
Should use lifespan handlers. Untracked async tasks have no clean shutdown.
`api.py:1343`

#### P1: History endpoint scans all request dirs on disk (O(N))
No index or database — reads `request.json` + `result.json` per entry. Degrades with history size.
`api.py:828-874`

#### P2: DateFormatter created inside loops (iOS performance)
Expensive to construct. Should be created once outside the loop.
`WorkspaceSyncManager.swift:46-54`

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
