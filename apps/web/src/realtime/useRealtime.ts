import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

const NO_RETRY_CODES = new Set([4401, 4403]); // auth failures: reconnecting won't help

function wsUrl(): string {
  const scheme = window.location.protocol === "https:" ? "wss" : "ws";
  return `${scheme}://${window.location.host}/api/v1/ws`;
}

/** Subscribes to tenant events and keeps React Query caches fresh. Returns connection state. */
export function useRealtime(token: string | null): boolean {
  const queryClient = useQueryClient();
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    if (!token) return;
    let socket: WebSocket | null = null;
    let stopped = false;
    let attempt = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const connect = () => {
      socket = new WebSocket(wsUrl());
      socket.onopen = () => socket?.send(JSON.stringify({ type: "auth", token }));
      socket.onmessage = (event: MessageEvent<string>) => {
        const msg = JSON.parse(event.data) as { type: string; data?: { id?: string } };
        if (msg.type === "ready") {
          attempt = 0;
          setConnected(true);
        } else if (msg.type === "workflow.updated") {
          void queryClient.invalidateQueries({ queryKey: ["workflows"] });
          if (msg.data?.id) void queryClient.invalidateQueries({ queryKey: ["workflow", msg.data.id] });
        }
      };
      socket.onclose = (event: CloseEvent) => {
        setConnected(false);
        if (stopped || NO_RETRY_CODES.has(event.code)) return;
        timer = setTimeout(connect, Math.min(30_000, 1_000 * 2 ** attempt++));
      };
    };

    connect();
    return () => {
      stopped = true;
      clearTimeout(timer);
      socket?.close();
    };
  }, [token, queryClient]);

  return connected;
}
