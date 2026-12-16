import { useEffect, useRef, useState } from "react";
import { translate } from "@/i18n";

type Entity = {
  entity_id: string;
  state: string;
  friendly_name?: string;
};

type EntityPage = {
  entities: Entity[];
  total: number;
};

function isEntity(value: unknown): value is Entity {
  return (
    isRecord(value) &&
    typeof value.entity_id === "string" &&
    typeof value.state === "string" &&
    (value.friendly_name === undefined || typeof value.friendly_name === "string")
  );
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function parsePage(value: unknown, offset: number): EntityPage {
  if (!isRecord(value) || !Array.isArray(value.entities)) {
    throw new Error(translate("plugins_view.home_panel.invalid_response"));
  }
  const entities = value.entities.map((entity: unknown) => {
    if (!isEntity(entity)) {
      throw new Error(translate("plugins_view.home_panel.invalid_response"));
    }
    return entity;
  });
  if (
    value.success !== true ||
    !Number.isInteger(value.total) ||
    !Number.isInteger(value.returned) ||
    typeof value.total !== "number" ||
    typeof value.returned !== "number" ||
    value.total < entities.length ||
    value.returned !== entities.length ||
    value.returned !== Math.min(60, Math.max(0, value.total - offset))
  ) {
    throw new Error(translate("plugins_view.home_panel.invalid_response"));
  }
  return { entities, total: value.total };
}

export function HomeAssistantPanel({ connected }: { connected: boolean }) {
  const [domain, setDomain] = useState("");
  const [page, setPage] = useState<EntityPage | null>(null);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const request = useRef<AbortController | null>(null);

  useEffect(() => () => request.current?.abort(), []);

  const load = async (pageOffset = 0) => {
    const filter = domain.trim().toLowerCase();
    if (filter && !/^[a-z0-9_]{1,64}$/.test(filter)) {
      setPage(null);
      setError(translate("plugins_view.home_panel.invalid_domain"));
      return;
    }
    request.current?.abort();
    const active = new AbortController();
    request.current = active;
    setLoading(true);
    setPage(null);
    setError("");
    try {
      const params = new URLSearchParams({ offset: String(pageOffset) });
      if (filter) params.set("domain_filter", filter);
      const response = await fetch(
        `/api/marketplace/plugins/home_assistant/entities?${params}`,
        { credentials: "same-origin", cache: "no-store", signal: active.signal },
      );
      const value: unknown = await response.json();
      if (!response.ok) {
        const detail = isRecord(value) && typeof value.detail === "string"
          ? value.detail
          : `HTTP ${response.status}`;
        throw new Error(detail);
      }
      setPage(parsePage(value, pageOffset));
      setOffset(pageOffset);
    } catch (exc) {
      if (!active.signal.aborted) {
        setError(exc instanceof Error ? exc.message : translate("plugins_view.home_panel.load_error"));
      }
    } finally {
      if (!active.signal.aborted) setLoading(false);
    }
  };

  const t = (key: string) => translate(`plugins_view.home_panel.${key}`);

  return (
    <section aria-label={t("title")} className="flex flex-col gap-4 rounded-xl border border-border p-4">
      <div>
        <h2 className="text-base font-semibold">{t("title")}</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          {connected ? t("read_only_note") : t("not_connected")}
        </p>
      </div>
      <label className="flex max-w-sm flex-col gap-1 text-sm">
        <span>{t("domain")}</span>
        <input
          className="rounded-md border border-border bg-background px-3 py-2"
          value={domain}
          onChange={(event) => {
            setDomain(event.target.value);
            setPage(null);
            setError("");
          }}
          disabled={!connected || loading}
          maxLength={64}
          placeholder="light"
        />
      </label>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          className="rounded-md border border-border px-3 py-2 text-sm disabled:opacity-50"
          disabled={!connected || loading}
          onClick={() => void load()}
        >
          {loading ? t("loading") : t("load")}
        </button>
      </div>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      {page && (
        <>
          <p role="status" className="text-sm text-muted-foreground">
            {t("count").replace("{shown}", String(page.entities.length)).replace("{total}", String(page.total))}
          </p>
          {page.entities.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t("empty")}</p>
          ) : (
            <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {page.entities.map((entity) => (
                <li key={entity.entity_id} className="flex min-w-0 flex-col rounded-lg border border-border p-3">
                  <strong className="truncate text-sm">
                    {entity.friendly_name ?? entity.entity_id}
                  </strong>
                  <span className="truncate text-xs text-muted-foreground">{entity.entity_id}</span>
                  <span className="mt-2 text-sm">{entity.state}</span>
                </li>
              ))}
            </ul>
          )}
          <div className="flex gap-2">
            <button
              type="button"
              className="rounded-md border border-border px-3 py-2 text-sm disabled:opacity-50"
              disabled={loading || offset === 0}
              onClick={() => void load(Math.max(0, offset - 60))}
            >
              {t("previous")}
            </button>
            <button
              type="button"
              className="rounded-md border border-border px-3 py-2 text-sm disabled:opacity-50"
              disabled={loading || offset + page.entities.length >= page.total || page.entities.length === 0}
              onClick={() => void load(offset + 60)}
            >
              {t("next")}
            </button>
          </div>
        </>
      )}
    </section>
  );
}
