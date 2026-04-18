# Push Notifications

Butler sends real-time push notifications to shared-workspace members whenever
another user modifies inventory, joins/leaves the workspace, or changes
membership. This doc covers how the system is wired and what needs to be
configured on both the server (APNs) and the Xcode project.

## Architecture at a glance

```
        ┌────────────┐    events         ┌─────────────────────┐
        │  api.py    │─── notify_event ─▶│  notifications.py   │
        │            │                   │  (event registry)   │
        │  (routes)  │                   └─────────┬───────────┘
        └────────────┘                             │
                                                   │  fan-out
                              ┌────────────────────┼──────────────────┐
                              ▼                                       ▼
                    ┌─────────────────┐                     ┌───────────────────┐
                    │  ws_manager     │                     │   apns.py         │
                    │  WebSocket push │                     │  HTTP/2 + JWT     │
                    └─────────────────┘                     └───────────────────┘
                              │                                       │
                              ▼                                       ▼
                   connected clients                           iOS devices
                   (foreground sync)                           (background banners)
```

- **WebSocket** is the primary channel for foreground clients. It delivers
  events instantly while the app is open.
- **APNs** is the fallback for when the app is backgrounded, suspended, or not
  running — and doubles as an "attention" signal when the user is looking at
  another workspace.

Adding a new event type is a one-line change in `notifications.py`'s `EVENTS`
dict (see the module docstring). You do not need to touch individual API
endpoints beyond calling `notify_event(workspace_id, "<event>", ...)`.

## Server-side setup (APNs)

See `SERVER_SETUP.md` § 6 for the checklist. Short version:

1. Create an APNs auth key (`.p8`) in the Apple Developer portal.
2. Upload it to the server and point `APNS_KEY_PATH` at it.
3. Set `APNS_KEY_ID`, `APNS_TEAM_ID`, `APNS_BUNDLE_ID`.
4. `pip install PyJWT "httpx[http2]"` inside the server venv.
5. Restart uvicorn.

When the env vars are missing, `apns.is_configured()` returns False and
`notify_event` silently skips the push fan-out — the WebSocket path remains
active, so the server still works for foreground clients during development.

## Xcode setup (iOS client)

1. **Enable the Push Notifications capability**
   - Open `Butler_.xcodeproj`
   - Select the `Butler_` target → **Signing & Capabilities** → **+ Capability** → **Push Notifications**
   - This adds `aps-environment = development` (sim/dev) / `production` (App Store) to the entitlements.

2. **Enable Background Modes → Remote notifications** (optional but recommended)
   - Select the `Butler_` target → **Signing & Capabilities** → **+ Capability** → **Background Modes**
   - Check **Remote notifications**. This allows silent-push extensions if we
     later decide to trigger background sync via APNs.

3. **Verify the App ID in Apple Developer portal has Push Notifications enabled**
   - Identifiers → `org.greybay.butler` → Push Notifications checkbox must be on.

4. No additional code changes are needed — `PushNotificationManager.swift`
   and the `@UIApplicationDelegateAdaptor(ButlerAppDelegate.self)` in
   `ButlerApp.swift` handle registration, token upload, and foreground delivery
   automatically.

## Testing

- **Local (no APNs key yet):** set no APNS env vars. Test the WebSocket path
  by opening the app on two accounts in the same workspace — data updates
  should fan out live. Push banners won't fire.
- **Sandbox (Xcode direct install):** set `APNS_USE_SANDBOX=1` on the server.
  Install the app to a physical device via Xcode. The first launch will
  prompt for notification permission; after accepting, the device token is
  uploaded to `/user/device-token`. Edit inventory from a second account and
  you should see a banner on the first device within ~1 second.
- **TestFlight / App Store:** leave `APNS_USE_SANDBOX` unset. Production APNs
  gateway is the default.

## Debugging

Server logs prefix APNs events with `[apns]` and dispatch events with `[notify]`:

- `[apns] key file not found: …` — `APNS_KEY_PATH` is wrong.
- `[apns] JWT generation failed: …` — the `.p8` couldn't be loaded as an
  ES256 key (file corrupted / wrong format).
- `[apns] 410 BadDeviceToken …` — device re-installed the app or the user
  disabled notifications. The server auto-removes the stale token.
- `[notify] unknown event type: …` — a caller passed an event name that isn't
  in the `EVENTS` registry. Add it or fix the caller.

On the client, look for `[push]` lines in the Xcode console:

- `[push] permission denied` — user declined the system prompt; no tokens
  will be registered. They can re-enable in Settings → Butler → Notifications.
- `[push] token registered with server` — happy path.
- `[push] APNs registration failed: …` — usually means the Push capability
  isn't enabled in Xcode or the provisioning profile doesn't include it.
