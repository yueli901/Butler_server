# Butler — Product Roadmap & TODO

## P0 — Critical (blocks daily use)

### Fix: Hardcoded Chinese strings in code
Several views have hardcoded Chinese instead of localization keys: folder rename alert ("重命名分类"), remove-from-folder button, shopping "bought" request text. Must use localized keys for all user-facing strings.

### Fix: Shopping list "bought" workflow
"Mark as done" then "Add checked to inventory" is a confusing two-step process. The merge button sends a Chinese-only agent request regardless of app language. Simplify to: tap "bought" → directly adds to inventory + removes from shopping, with proper localization.

### Fix: Offline sync is incomplete
OfflineSyncManager marks dirty but doesn't actually queue mutations. If user edits offline and connection returns, changes may not sync. Implement proper mutation queue with retry.

### Fix: Sync errors are silent
Failed pulls/pushes print to console only. User has no idea if their data synced. Add a brief toast/banner for sync success/failure.

### Agent: Show transcribed text before dismissing
After voice recording, show the transcribed text briefly so user can verify what was heard. Currently the sheet dismisses immediately — user can't catch mishearing.

---

## P1 — High (major UX improvement)

### Onboarding: First-launch tutorial
New users see an empty screen with no guidance. Add a 3-screen onboarding: (1) "Talk to manage inventory" with mic demo, (2) "Drag items to create folders", (3) "Shopping list syncs with inventory". Show only once.

### Agent: Plan preview before execution
After transcription, show the agent's plan ("I'll add 5 eggs and remove milk from shopping list") with Confirm/Cancel buttons. Currently the agent runs blindly — users can't catch misinterpretations before data changes.

### Inventory: Low-stock & expiry badges on tiles
Item tiles show only name + quantity. Add visual badges: red dot for expired, orange for near-expiry, yellow for low-stock. This info exists in the data (tags) but isn't surfaced on the main view.

### Inventory: Quick quantity edit
Tap-and-hold or swipe on a tile to +/- quantity without navigating to the full detail view. Most common action shouldn't require 3 taps.

### History: Retry failed requests
Add a "Retry" button on failed request cards. Currently users must re-record the same voice request manually.

### History: Show what changed (visual diff)
Diff text is shown as raw monospaced text. Render a proper before/after comparison: "Eggs: 3 → 7" with color coding (green for increase, red for decrease).

### Voice: Show error with retry button
When transcription or upload fails, show a clear error + "Try Again" button instead of just error text. Current flow: error appears, user must dismiss sheet and start over.

### Voice: Support mixed-language input
Remove single-language hint to Whisper. Let Whisper auto-detect language. Users frequently mix Chinese + English ("我买了milk和bread").

### Periodic consumption function
Add recurring daily/weekly consumption rules per item (e.g., "coffee beans: -13g/day"). Server applies consumption at snapshot time or on-demand. Frontend shows projected depletion date.

---

## P2 — Medium (polish & delight)

### Inventory: Drag-to-folder discovery hint
First time a user has 2+ ungrouped items, show a subtle tooltip: "Drag one item onto another to create a folder". Dismiss after first successful drag.

### Inventory: Item count per folder
Show "(5 items)" next to folder name when collapsed, so user knows what's inside without expanding.

### Shopping: Inline quantity edit
Let user tap quantity on a shopping item to edit it directly, without deleting and re-adding.

### Shopping: Notes field
Add a notes field to shopping items ("get the organic kind", "V60 size"). Currently only name + qty + unit.

### Settings: Customizable reminder time
Currently fixed at 9:30 AM. Add a time picker.

### Settings: Server URL configuration
Currently hardcoded to an IP address. Add a text field in settings to change API endpoint. Essential for self-hosting.

### Settings: App version & about page
Show version number, build date, link to GitHub repos, privacy policy placeholder.

### Settings: Account deletion
Add "Delete Account" button that calls `DELETE /auth/account` and logs out. Currently no way to delete an account from the app.

### Sync: Visual sync status
Show a small sync icon in header that animates during sync. After sync, briefly show "✓ Synced" or "✗ Sync failed".

### Sync: Debounce concurrent requests
Multiple rapid tab switches or pull-to-refresh can fire concurrent sync requests. Add debouncing.

### Agent: Smarter noop responses
When agent returns noop for off-topic requests, show a friendly message in the user's language instead of the raw plan intent.

### Error: Structured error messages
Replace raw API errors ("Whisper API 429", "bad server response") with human-readable messages ("Server is busy, try again in a moment", "Can't reach server, check your connection").

---

## P3 — Low (nice to have)

### Accessibility: VoiceOver labels
Add accessibilityLabel and accessibilityHint to all interactive elements: item tiles, folder tiles, delete buttons, mic button, status dots, connection indicator.

### Accessibility: Color-blind safe status
History status dots use color only. Add text labels or shapes (✓ for completed, ✗ for failed, ◦ for queued, ◉ for running).

### Localization: Complete all strings
Audit Localizable.xcstrings for missing translations. Some VoiceRecorder errors are English-only. Agent mode descriptions not localized.

### Performance: Pagination for large inventories
Currently all items load at once. Add lazy loading / pagination for 500+ items.

### Performance: Differential sync
Currently pulls entire workspace on every sync. Add ETag or last-modified header to only fetch changed data.

### History: Date grouping
Group history entries by date ("Today", "Yesterday", "April 8") instead of flat list.

### History: Filter by status
Add filter chips: All / Completed / Failed / Running.

### Data: Export inventory
Add "Export as CSV" button in settings that downloads current items.csv.

### Data: Barcode scanning
Camera-based barcode scanning to quickly add items. Map barcode to product name via Open Food Facts API.

### Agent: Clarification loop
When agent plan is ambiguous ("restock" without specifying what), return a question to the user instead of failing silently. Requires UI for back-and-forth conversation.

### Agent: Context-aware suggestions
When inventory is low on items, proactively suggest adding them to shopping list. "You're running low on eggs (3 left, threshold 6). Add to shopping list?"

---

## Future — Major Features

### Auth: Email verification
Send 6-digit code on registration. Verify before account activates. Prevents email squatting. Implementation: SMTP/SendGrid, `POST /auth/verify`, code expiry (10 min).

### Auth: Password reset
`POST /auth/forgot-password` → sends reset code. `POST /auth/reset-password` → accepts code + new password.

### Auth: Token expiry
Add 30-day expiry to tokens. On expiry, app shows login screen. Optional refresh token flow.

### Auth: Rate limiting
5 login attempts per minute per IP. Prevents brute-force attacks.

### Security: HTTPS
Deploy behind nginx + Let's Encrypt. Required before any public release.

### Multi-user: Sub-accounts (workspaces)
Each user can create sub-accounts (e.g., "Kitchen", "Bathroom", "Office"). Switching sub-account shows that workspace's inventory, shopping, history, and settings. Default sub-account created on signup. Each sub-account has its own data directory on server.

### Multi-user: Sharing via QR code
Owner of a sub-account can generate QR code. Other users scan it to join as editors. Add a "+" button in top bar with dropdown: "Add account" opens camera to scan QR. Requires: QR generation, camera scanner, role-based permissions (owner/editor) on server.

### Push notifications
Replace 2-second polling with APNs push when agent task completes. Requires: APNs certificate, server-side push integration, device token registration.

### Real-time collaboration
Multi-device live sync via WebSocket. See changes from other household members in real-time.

### Data: Item images
Attach photos to items (barcode scan, product photo). Requires: image upload endpoint, storage (S3/local), thumbnail generation.

### OAuth: Google & Apple Sign-In
Add social login on top of email+password. Extend user_store.py with OAuth provider fields.
