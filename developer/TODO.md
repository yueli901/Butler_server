# Future Features (Deferred)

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
