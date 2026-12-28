export type QueueFilters = {
  status: "OPEN" | "RESOLVED";
  reason_code: string;
  origin: string;
  created_from: string;
  created_to: string;
  search: string;
  sort: "created_at" | "age";
  offset: number;
  limit: number;
};

export const defaultQueueFilters: QueueFilters = {
  status: "OPEN",
  reason_code: "",
  origin: "",
  created_from: "",
  created_to: "",
  search: "",
  sort: "created_at",
  offset: 0,
  limit: 50,
};

export function parseQueueFilters(search: string): QueueFilters {
  const params = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);
  const status = params.get("status");
  const sort = params.get("sort");
  const offset = Number(params.get("offset") ?? 0);
  const limit = Number(params.get("limit") ?? 50);
  return {
    status: status === "RESOLVED" ? "RESOLVED" : "OPEN",
    reason_code: params.get("reason_code") ?? "",
    origin: params.get("origin") ?? "",
    created_from: params.get("created_from") ?? "",
    created_to: params.get("created_to") ?? "",
    search: params.get("search") ?? "",
    sort: sort === "age" ? "age" : "created_at",
    offset: Number.isFinite(offset) && offset >= 0 ? offset : 0,
    limit: Number.isFinite(limit) && limit >= 1 && limit <= 100 ? limit : 50,
  };
}

export function serializeQueueFilters(filters: QueueFilters): string {
  const params = new URLSearchParams();
  if (filters.status !== defaultQueueFilters.status) params.set("status", filters.status);
  if (filters.reason_code) params.set("reason_code", filters.reason_code);
  if (filters.origin) params.set("origin", filters.origin);
  if (filters.created_from) params.set("created_from", filters.created_from);
  if (filters.created_to) params.set("created_to", filters.created_to);
  if (filters.search) params.set("search", filters.search);
  if (filters.sort !== defaultQueueFilters.sort) params.set("sort", filters.sort);
  if (filters.offset) params.set("offset", String(filters.offset));
  if (filters.limit !== defaultQueueFilters.limit) params.set("limit", String(filters.limit));
  return params.toString();
}
