# Future Features (Deferred)

## Auth Security Hardening (Priority)

### Email Verification
On registration, send a 6-digit code to the email. User must enter the code before the account activates. This prevents email squatting (someone registering your email before you do). Implementation: server generates code, stores with expiry (10 min), sends via SMTP or third-party (SendGrid/Mailgun), new endpoint `POST /auth/verify` accepts code.

### Password Reset
`POST /auth/forgot-password` sends reset code to email. `POST /auth/reset-password` accepts code + new password. Same email sending infrastructure as verification.

### Token Expiry
Currently tokens never expire. Add `expires_at` to user record. Set expiry to 30 days. On API call, check `token.expires_at > now`. On expiry, app shows login screen. Refresh token flow optional.

### Rate Limiting
Limit login attempts: 5 per minute per IP. Prevents brute-force password attacks. Use in-memory counter or Redis.

### HTTPS
All traffic currently over HTTP. Deploy behind nginx with Let's Encrypt SSL. Required before production.

## Push Notifications
Replace polling with server-sent push notifications when agent tasks complete. Currently polling at 2-second intervals works fine at current scale.

## Real-time Collaboration
Multi-device real-time sync for shared households. Currently single-device-at-a-time with pull-on-launch. Would need WebSocket or SSE for live updates.

## Data Export
Allow users to export their inventory data as CSV/JSON. Snapshot files already exist on server — could expose a download endpoint.

## Item Images
Attach photos to inventory items (e.g., scan barcodes, photograph products). Adds significant storage and UI complexity.

## OAuth Sign-in (Phase 2)
Add Google and Apple Sign-in on top of existing email+password auth. Server user_store.py would need OAuth provider fields.

## Multi-user Roles & Invites
Account owner vs member roles. Invite mechanism for shared households. Requires permission model on server.

We now do a major function addition. each user can create sub account (like location) they can rename it. when this account is switched, everything in the pages content display that account's record, including inventory, shopping, history, AND INCLUDING Setting.

each single small account when created default to the current user as owner. Can invite others via sharing the QR code of current small account, invited users are editors....add a + button that shows a drop down "Add (an?) account" can open camera in the top bar on the top right, scan the QR code. 