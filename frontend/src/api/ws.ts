/**
 * Live updates over the TransitIQ WebSocket (/api/v1/ws).
 *
 * Protocol (docs/frontend_integration/README.md §6): connect → connection.ack; optional
 * {"type":"auth","token"} as the first message; {"type":"subscribe","channels":[...]}.
 * Delivery is best effort: after every reconnect the caller re-fetches REST state, which stays
 * the source of truth. The token is sent as a message, never in the URL.
 */

import { useEffect, useRef, useSyncExternalStore } from "react";
import { API_BASE, getToken } from "./client";

export type Channel = "traffic" | "alerts" | "network_health" | "closures" | "incidents" | "simulation";
export type WsStatus = "connecting" | "open" | "reconnecting" | "offline";

export interface WsEnvelope<P = unknown> {
  event_id?: string;
  type: string;
  channel?: Channel;
  emitted_at?: string;
  payload: P;
  test?: boolean;
}

type Handler = (msg: WsEnvelope) => void;

class LiveConnection {
  private ws: WebSocket | null = null;
  private status: WsStatus = "offline";
  private statusListeners = new Set<() => void>();
  private handlers = new Map<string, Set<Handler>>();
  private channelRefs = new Map<Channel, number>();
  private reconnectListeners = new Set<() => void>();
  private attempt = 0;
  private timer: number | null = null;
  private heartbeat: number | null = null;
  private lastMessageAt = 0;
  private started = false;

  getStatus = (): WsStatus => this.status;
  getLastMessageAt = (): number => this.lastMessageAt;

  subscribeStatus = (fn: () => void): (() => void) => {
    this.statusListeners.add(fn);
    return () => this.statusListeners.delete(fn);
  };

  private setStatus(s: WsStatus) {
    if (this.status !== s) {
      this.status = s;
      this.statusListeners.forEach((fn) => fn());
    }
  }

  start() {
    if (this.started) return;
    this.started = true;
    this.connect();
  }

  /** Reconnect now, e.g. after signing in or out, so the socket carries the new role. */
  restart() {
    this.ws?.close(1000, "session changed");
  }

  private connect() {
    if (typeof WebSocket === "undefined") return;
    this.setStatus(this.attempt === 0 ? "connecting" : "reconnecting");
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${window.location.host}${API_BASE}/ws`);
    this.ws = ws;

    ws.onopen = () => {
      const token = getToken();
      if (token) ws.send(JSON.stringify({ type: "auth", token }));
      const channels = [...this.channelRefs.keys()];
      if (channels.length) ws.send(JSON.stringify({ type: "subscribe", channels }));
    };
    ws.onmessage = (ev) => {
      this.lastMessageAt = Date.now();
      let msg: WsEnvelope;
      try {
        msg = JSON.parse(ev.data as string);
      } catch {
        return;
      }
      if (msg.type === "connection.ack") {
        const wasReconnect = this.attempt > 0;
        this.attempt = 0;
        this.setStatus("open");
        this.startHeartbeat();
        if (wasReconnect) this.reconnectListeners.forEach((fn) => fn());
      }
      this.handlers.get(msg.type)?.forEach((fn) => fn(msg));
      this.handlers.get("*")?.forEach((fn) => fn(msg));
    };
    ws.onclose = () => {
      this.stopHeartbeat();
      this.ws = null;
      this.attempt += 1;
      this.setStatus(this.attempt > 3 ? "offline" : "reconnecting");
      const delay = Math.min(30_000, 1000 * 2 ** Math.min(this.attempt, 5)) * (0.75 + Math.random() * 0.5);
      this.timer = window.setTimeout(() => this.connect(), delay);
    };
    ws.onerror = () => ws.close();
  }

  private startHeartbeat() {
    this.stopHeartbeat();
    this.heartbeat = window.setInterval(() => {
      if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify({ type: "ping" }));
    }, 25_000);
  }

  private stopHeartbeat() {
    if (this.heartbeat !== null) window.clearInterval(this.heartbeat);
    this.heartbeat = null;
  }

  useChannel(channel: Channel): () => void {
    const n = this.channelRefs.get(channel) ?? 0;
    this.channelRefs.set(channel, n + 1);
    if (n === 0 && this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ type: "subscribe", channels: [channel] }));
    }
    return () => {
      const left = (this.channelRefs.get(channel) ?? 1) - 1;
      if (left <= 0) {
        this.channelRefs.delete(channel);
        if (this.ws?.readyState === WebSocket.OPEN) {
          this.ws.send(JSON.stringify({ type: "unsubscribe", channels: [channel] }));
        }
      } else this.channelRefs.set(channel, left);
    };
  }

  on(type: string, fn: Handler): () => void {
    if (!this.handlers.has(type)) this.handlers.set(type, new Set());
    this.handlers.get(type)!.add(fn);
    return () => this.handlers.get(type)?.delete(fn);
  }

  onReconnect(fn: () => void): () => void {
    this.reconnectListeners.add(fn);
    return () => this.reconnectListeners.delete(fn);
  }

  stop() {
    if (this.timer !== null) window.clearTimeout(this.timer);
    this.stopHeartbeat();
    this.started = false;
    this.ws?.close(1000, "page closed");
  }
}

export const live = new LiveConnection();

export function useWsStatus(): WsStatus {
  return useSyncExternalStore(live.subscribeStatus, live.getStatus, () => "offline" as WsStatus);
}

/** Subscribe to one channel and receive events of the given types while mounted. */
export function useLiveEvents<P = unknown>(
  channel: Channel,
  types: string[],
  handler: (msg: WsEnvelope<P>) => void,
  onReconnect?: () => void,
) {
  const key = types.join(",");
  const handlerRef = useRef(handler);
  const reconnectRef = useRef(onReconnect);
  useEffect(() => {
    handlerRef.current = handler;
    reconnectRef.current = onReconnect;
  });
  useEffect(() => {
    live.start();
    const release = live.useChannel(channel);
    const offs = key.split(",").map((t) => live.on(t, (m) => handlerRef.current(m as WsEnvelope<P>)));
    const offR = live.onReconnect(() => reconnectRef.current?.());
    return () => {
      release();
      offs.forEach((off) => off());
      offR();
    };
  }, [channel, key]);
}
