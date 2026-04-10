# Butler — Product Roadmap

> **Not** an inventory manager. **A system that remembers what you have and makes sure you're always prepared.**
>
> Users don't want to log items or manage lists. They want to **not forget, not run out, not overbuy, and be prepared.**

---

## Phase 1 — Must Win: Frictionless Input + Smart Inventory + Auto Shopping

### 🔥 Zero-Effort Logging (if input is painful, the product dies)

#### P0: Fix voice flow — show transcription before executing
After recording, show transcribed text with Confirm/Edit/Cancel. Currently dismisses immediately — user can't catch mishearing. This is the #1 trust-killer.

#### P0: Fix hardcoded Chinese strings
Folder rename ("重命名分类"), shopping "bought" request, remove-from-folder button. All must use localization keys. Breaks app for non-Chinese users.

#### P0: Fix shopping "bought" workflow
"Mark done" then "Add checked to inventory" is confusing two-step. Simplify: one-tap "bought" → adds to inventory + removes from shopping. Localize the agent request text.

#### P1: Photo → auto-detect items
Camera captures grocery bags, fridge contents, receipts, packages → vision API identifies items → auto-populates inventory. This is the biggest friction-killer. Start with receipt parsing (structured text), expand to object detection.

#### P1: Receipt parsing → auto-add
Photograph a grocery receipt → OCR extracts items + quantities + prices → bulk-add to inventory. Use OpenAI vision or dedicated receipt OCR.

#### P1: Voice — mixed language support
Remove single-language hint to Whisper. Users mix Chinese + English ("我买了milk"). Let Whisper auto-detect.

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

#### P2: Shopping — notes field
"Get the organic kind", "V60 size". Currently only name + qty + unit.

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

#### Future: Sub-accounts (workspaces)
Each user creates sub-accounts ("Kitchen", "Bathroom", "Office"). Switching shows that workspace's inventory, shopping, history, settings. Each has its own data directory on server.

#### Future: Sharing via QR code
Owner generates QR code for a workspace. Others scan to join as editors. "+" button in top bar → dropdown "Add account" → opens camera. Requires: QR generation, camera scanner, role-based permissions (owner/editor).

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
#### P1: First-launch tutorial
3-screen walkthrough: (1) "Talk to manage" with mic demo, (2) "Drag to create folders", (3) "Shopping list auto-syncs". Show once.

### Settings & Trust
#### P2: Customizable reminder time (currently fixed 9:30 AM)
#### P2: Server URL configuration (currently hardcoded IP)
#### P2: App version & about page
#### P2: Account deletion button (calls DELETE /auth/account)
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
#### P1: Email verification (6-digit code, 10-min expiry, SMTP/SendGrid)
#### P1: Password reset via email
#### P2: Token expiry (30 days, refresh flow)
#### P2: Rate limiting (5 login attempts/min/IP)
#### P1: HTTPS (nginx + Let's Encrypt — required before public release)

### Future Platform
#### Push notifications (APNs, replace polling)
#### OAuth (Google + Apple Sign-In)
#### Real-time collaboration (WebSocket)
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
