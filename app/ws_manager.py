"""WebSocket connection manager — tracks connected clients per workspace.

Usage:
    from app.ws_manager import ws_manager

    # In WebSocket endpoint:
    await ws_manager.connect(websocket, workspace_id, user_id)
    await ws_manager.disconnect(websocket, workspace_id)

    # Anywhere data changes:
    await ws_manager.broadcast(workspace_id, {"type": "workspace_data_changed"})
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Dict, Set

from fastapi import WebSocket


@dataclass
class ConnectedClient:
    websocket: WebSocket
    user_id: str
    workspace_id: str


class WebSocketManager:
    def __init__(self):
        # workspace_id → list of ConnectedClient
        self._connections: Dict[str, list[ConnectedClient]] = {}
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket, workspace_id: str, user_id: str):
        client = ConnectedClient(websocket=websocket, user_id=user_id, workspace_id=workspace_id)
        async with self._lock:
            if workspace_id not in self._connections:
                self._connections[workspace_id] = []
            self._connections[workspace_id].append(client)
        print(f"[ws] connected: user={user_id} workspace={workspace_id} ({self.count(workspace_id)} clients)")
        return client

    async def disconnect(self, client: ConnectedClient):
        async with self._lock:
            ws_id = client.workspace_id
            if ws_id in self._connections:
                self._connections[ws_id] = [c for c in self._connections[ws_id] if c is not client]
                if not self._connections[ws_id]:
                    del self._connections[ws_id]
        print(f"[ws] disconnected: user={client.user_id} workspace={client.workspace_id}")

    async def broadcast(self, workspace_id: str, message: dict, exclude_user: str = None):
        """Send message to all clients connected to a workspace."""
        async with self._lock:
            clients = list(self._connections.get(workspace_id, []))

        if not clients:
            return

        data = json.dumps(message, ensure_ascii=False)
        disconnected = []

        for client in clients:
            if exclude_user and client.user_id == exclude_user:
                continue
            try:
                await client.websocket.send_text(data)
            except Exception:
                disconnected.append(client)

        # Clean up dead connections
        if disconnected:
            async with self._lock:
                for client in disconnected:
                    if client.workspace_id in self._connections:
                        self._connections[client.workspace_id] = [
                            c for c in self._connections[client.workspace_id] if c is not client
                        ]

    async def broadcast_data_changed(self, workspace_id: str, changed_by: str = None):
        """Notify all clients that workspace data (items/shopping) changed."""
        await self.broadcast(workspace_id, {
            "type": "workspace_data_changed",
            "workspace_id": workspace_id,
            "changed_by": changed_by or "",
        })

    async def broadcast_request_status(self, workspace_id: str, request_id: str,
                                        status: str, message: str = None,
                                        summary: str = None, stage: str = None):
        """Notify all clients of agent request status change."""
        await self.broadcast(workspace_id, {
            "type": "request_status_changed",
            "workspace_id": workspace_id,
            "request_id": request_id,
            "status": status,
            "message": message or "",
            "summary": summary or "",
            "stage": stage or "",
        })

    async def broadcast_members_changed(self, workspace_id: str):
        """Notify all clients that workspace members changed."""
        await self.broadcast(workspace_id, {
            "type": "workspace_members_changed",
            "workspace_id": workspace_id,
        })

    def count(self, workspace_id: str) -> int:
        return len(self._connections.get(workspace_id, []))


# Singleton
ws_manager = WebSocketManager()
