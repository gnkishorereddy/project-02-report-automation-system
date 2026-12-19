import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, runKey, runsKey } from "../api";
import { activeStatuses, type Run } from "../types";

export function freshest(current: Run | undefined, update: Run) {
  if (!current) return update;
  const earlier = Date.parse(update.updated_at) < Date.parse(current.updated_at);
  return earlier || JSON.stringify(current) === JSON.stringify(update) ? current : update;
}

export function useRunStream(id: string) {
  const cache = useQueryClient();
  const [connection, setConnection] = useState<"connecting" | "live" | "reconnecting">("connecting");
  const query = useQuery({
    queryKey: runKey(id),
    queryFn: ({ signal }) => api<Run>("/research/" + id, { signal }),
    structuralSharing: (current, update) => freshest(current as Run | undefined, update as Run),
    refetchInterval: (value) => value.state.data && activeStatuses.has(value.state.data.status) ? (connection === "live" ? 12000 : 2500) : false,
  });
  const active = !!query.data && activeStatuses.has(query.data.status);
  useEffect(() => {
    if (!active) return;
    let stream: EventSource | undefined;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    let attempts = 0;
    const open = () => {
      if (stopped) return;
      stream = new EventSource("/api/v1/research/" + id + "/events");
      stream.onopen = () => { if (!stopped) setConnection("live"); };
      stream.onmessage = (message: MessageEvent<string>) => {
        if (stopped) return;
        try {
          const next: Run = JSON.parse(message.data);
          if (next.id !== id || !next.status) return;
          attempts = 0;
          cache.setQueryData<Run>(runKey(id), (current) => freshest(current, next));
          if (!activeStatuses.has(next.status)) { stream?.close(); void cache.invalidateQueries({ queryKey: runsKey }); }
        } catch { void cache.invalidateQueries({ queryKey: runKey(id) }); }
      };
      stream.onerror = () => {
        stream?.close();
        if (stopped) return;
        setConnection("reconnecting");
        void cache.invalidateQueries({ queryKey: runKey(id) });
        timer = setTimeout(open, Math.min(1000 * 2 ** attempts++, 12000));
      };
    };
    setConnection("connecting");
    open();
    return () => { stopped = true; stream?.close(); if (timer) clearTimeout(timer); };
  }, [active, cache, id]);
  return { query, connection, active };
}
